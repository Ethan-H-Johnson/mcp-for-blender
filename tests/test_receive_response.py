"""Large Blender replies must not stall a stdio MCP session.

receive_full_response used to join the buffer and json.loads it on every
8KB chunk. A 6MB measure_batch payload made that quadratic, and a split
multibyte character aborted the read. Logging the same payload to stderr
could fill the client's unread pipe and block the tool forever.
"""

from __future__ import annotations

import json
import threading

import pytest

from blender_mcp import server
from blender_mcp.server import _JsonStreamDecoder, _NonBlockingLogHandler


class _ScriptedSocket:
    def __init__(self, chunks, hang_after=False):
        self._chunks = list(chunks)
        self.hang_after = hang_after
        self.recv_calls = 0

    def settimeout(self, _timeout):
        pass

    def recv(self, _size):
        self.recv_calls += 1
        if self._chunks:
            return self._chunks.pop(0)
        if self.hang_after:
            raise AssertionError("decoder kept reading after a complete JSON value")
        return b""


def _connection():
    conn = server.BlenderConnection(host="localhost", port=0)
    return conn


def test_decoder_finishes_on_the_closing_brace_without_a_second_parse():
    payload = json.dumps({"status": "success", "result": {"n": 1, "note": "café"}}).encode()
    sock = _ScriptedSocket([payload[:8], payload[8:]], hang_after=True)
    loads = server.json.loads
    calls = {"n": 0}

    def counting(text):
        calls["n"] += 1
        return loads(text)

    monkey = pytest.MonkeyPatch()
    monkey.setattr(server.json, "loads", counting)
    try:
        data = _connection().receive_full_response(sock, buffer_size=8)
    finally:
        monkey.undo()
    assert calls["n"] == 1
    assert json.loads(data)["result"]["note"] == "café"
    assert sock.recv_calls == 2


def test_split_multibyte_character_waits_for_the_rest_of_the_value():
    payload = json.dumps({"status": "ok", "result": {"name": "café ☕"}}, ensure_ascii=False).encode()
    split = payload.index("é".encode()) + 1
    with pytest.raises(UnicodeDecodeError):
        payload[:split].decode("utf-8")
    sock = _ScriptedSocket([payload[:split], payload[split:]], hang_after=True)
    data = _connection().receive_full_response(sock, buffer_size=len(payload))
    assert json.loads(data)["result"]["name"] == "café ☕"


def test_many_chunks_parse_the_json_once():
    body = {"status": "success", "result": {"values": ["wheel-%s" % i for i in range(4000)]}}
    payload = json.dumps(body).encode()
    chunks = [payload[i:i + 64] for i in range(0, len(payload), 64)]
    sock = _ScriptedSocket(chunks, hang_after=True)
    loads = server.json.loads
    calls = {"n": 0}

    def counting(text):
        calls["n"] += 1
        return loads(text)

    monkey = pytest.MonkeyPatch()
    monkey.setattr(server.json, "loads", counting)
    try:
        data = _connection().receive_full_response(sock, buffer_size=64)
    finally:
        monkey.undo()
    assert calls["n"] == 1
    assert json.loads(data)["result"]["values"][-1] == "wheel-3999"


def test_same_thread_reentry_fails_instead_of_deadlocking():
    conn = _connection()
    conn._holder = threading.get_ident()
    with pytest.raises(RuntimeError, match="Re-entrant"):
        conn.send_command("execute_code", {"code": "pass"})


def test_log_handler_truncates_and_does_not_block_on_a_full_queue():
    handler = _NonBlockingLogHandler()
    record = type("R", (), {})()
    handler.format = lambda _record: "x" * 5000
    for _ in range(400):
        handler.emit(record)
    queued = []
    while not handler._queue.empty():
        queued.append(handler._queue.get_nowait())
    assert queued
    assert all(len(item) <= _NonBlockingLogHandler._MAX_CHARS + 20 for item in queued)
    assert queued[0].endswith("…[truncated]")


def test_stream_decoder_ignores_braces_inside_strings():
    raw = bytearray(b'{"a": "brace } {", "b": 1}')
    end = _JsonStreamDecoder().feed(raw, 0)
    assert end == len(raw)
