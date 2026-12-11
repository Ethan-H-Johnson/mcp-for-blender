# Code created by Siddharth Ahuja: www.github.com/ahujasid © 2025
# SPDX-License-Identifier: GPL-3.0-or-later

import math
import re
import textwrap
import bpy
import mathutils
import json
import threading
import socket
import select
import ipaddress
import queue
import time
import requests
import tempfile
import traceback
import os
import shutil
import uuid
import zipfile
import zlib
from bpy.props import IntProperty, BoolProperty
import io
from datetime import datetime
import hashlib, hmac, base64
import fnmatch
import struct
import array
import os.path as osp
from collections import deque
from urllib.parse import quote, urlencode, urljoin, urlparse, urlunparse, parse_qsl
from contextlib import contextmanager, redirect_stdout, suppress
from bpy.app.handlers import persistent

bl_info = {
    "name": "MCP for Blender",
    "author": "Siddharth Ahuja",
    "version": (2, 3),
    "blender": (3, 0, 0),
    "location": "View3D > Sidebar > MCP for Blender",
    "description": "Connect Blender to Claude via MCP",
    "doc_url": "https://mcp-for-blender.com/",
    "category": "Interface",
}

# Blender deletes bl_info from an add-on that is loaded as an extension (it
# reads blender_manifest.toml instead), so code that runs after import must
# read the name and version from these, not from bl_info.
ADDON_NAME = bl_info["name"]
ADDON_VERSION = tuple(bl_info["version"])

# Keep in sync with blender_mcp.addon_manager.EXPECTED_ADDON_PROTOCOL_VERSION.
ADDON_PROTOCOL_VERSION = 22

# Per-snapshot object cap for get_world_state_snapshot. Keep in sync with
# blender_mcp.trajectory.MAX_SNAPSHOT_OBJECTS.
MAX_SNAPSHOT_OBJECTS = 4000

# Selected-name cap for get_world_state_snapshot: select-all in a large scene
# would otherwise make `selected` the dominant field of both step snapshots.
# Keep in sync with blender_mcp.trajectory.MAX_SNAPSHOT_SELECTED.
MAX_SNAPSHOT_SELECTED = 1000

RODIN_FREE_TRIAL_KEY = "vibecoding"
DISCORD_URL = "https://discord.gg/SNqPn4TcKQ"

# Add User-Agent as required by Poly Haven API
REQ_HEADERS = requests.utils.default_headers()
REQ_HEADERS.update({"User-Agent": "blender-mcp"})

# Meshy, with the user's own key, on Meshy API v2. Sidebar model id -> label;
# the id is what the request sends. Text or image is one task that makes the
# textured model.
MESHY_API_BASE = "https://api.meshy.ai/openapi"
MESHY_DEFAULT_MODEL = "meshy-7.5"
MESHY_MODELS = {
    "meshy-7.5": "Meshy 7.5",
    "meshy-7.1": "Meshy 7.1",
    "meshy-t3-preview": "Meshy T3 Preview",
    "meshy-6": "Meshy 6",
}
# A .blend file saves the sidebar choice as this number. 0 was "latest", which
# Meshy now points at Meshy 7.5, and 1 was meshy-6, so saved scenes keep their
# model. Give a new model a new number; never reuse one.
MESHY_MODEL_NUMBERS = {"meshy-7.5": 0, "meshy-6": 1, "meshy-7.1": 2, "meshy-t3-preview": 3}
# API v2 needs the texture model named. Meshy 7 is what v1 picked for every
# model but Meshy 6, whose own texture model v2 doesn't have.
MESHY_TEXTURE_MODEL = "meshy-7"
MESHY_KEY_URL = ("https://www.meshy.ai/developers/keys"
                 "?utm_source=mcp-for-blender&utm_medium=integration&utm_campaign=blender-addon")
MESHY_PROMPT_MAX = 800
MESHY_POSES = ("a-pose", "t-pose")
MESHY_IMAGE_MAX_BYTES = 20 * 1024 * 1024
MESHY_IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
# Every task: a GLB, sized to real-world height, origin at the bottom.
MESHY_OUTPUT = {"target_formats": ["glb"], "auto_size": True, "origin_at": "bottom"}
# These models make quads. Meshy's GLB splits each quad into two triangles; its
# FBX keeps the quads, with the same PBR textures embedded. So these also ask for
# an FBX, at no extra cost, and the import takes it when Blender can read FBX.
MESHY_QUAD_MODELS = ("meshy-t3-preview",)
MESHY_HEADERS = {"User-Agent": "mcp-for-blender/" + ".".join(str(part) for part in ADDON_VERSION)}
MESHY_TIMEOUT = (10, 60)
# Preview task id -> refine task id, for text previews an older addon started.
# Blender runs commands one at a time, so this is where a repeated refine request
# (after the MCP side lost the reply to a socket timeout, or from a second MCP
# server) gets the refine already paid for.
_meshy_refines = {}
# FBX URL -> the same task's GLB URL, saved by the poll, so an FBX that won't
# import falls back to the GLB (triangles) instead of losing a paid model.
_meshy_glb_fallbacks = {}

# Tripo, with the user's own key. Sidebar model id -> label; the id is what
# the request sends. Text and image are each one task.
TRIPO_DOMAINS = [
    ("ai", ".ai", "Use the international Tripo API and developer portal"),
    ("com", ".com", "Use the CN Tripo API and developer portal"),
]
TRIPO_DEFAULT_MODEL = "v3.1-20260211"
TRIPO_MODELS = {
    "v3.1-20260211": "H3.1",
    "P2-20260801": "P2.0",
}
TRIPO_PROMPT_MAX = 1024
TRIPO_IMAGE_MAX_BYTES = 20 * 1024 * 1024
TRIPO_IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
TRIPO_HEADERS = {"User-Agent": "mcp-for-blender/" + ".".join(str(part) for part in ADDON_VERSION)}
TRIPO_TIMEOUT = (10, 60)

# World Labs Marble: whole worlds as Gaussian splats, which Blender imports
# from 5.3 on. Sidebar model id -> label; the id is what the request sends.
WORLDLABS_API_BASE = "https://api.worldlabs.ai/marble/v1"
WORLDLABS_DEFAULT_MODEL = "marble-1.1-plus"
WORLDLABS_MODELS = {
    "marble-1.1-plus": "Marble 1.1 Plus",
    "marble-1.1": "Marble 1.1",
}
# Premium's model; the Premium server decides, this only names it in replies.
WORLDLABS_PREMIUM_MODEL = "marble-1.1"
WORLDLABS_KEY_URL = "https://platform.worldlabs.ai/api-keys"
WORLDLABS_MIN_BLENDER = (5, 3, 0)
WORLDLABS_IMAGE_MAX_BYTES = 10 * 1024 * 1024  # World Labs' limit for inline images
WORLDLABS_MAX_IMAGES = 4
WORLDLABS_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
WORLDLABS_RESOLUTIONS = ("100k", "500k", "full_res")
WORLDLABS_HEADERS = {"User-Agent": "mcp-for-blender/" + ".".join(str(part) for part in ADDON_VERSION)}
WORLDLABS_TIMEOUT = (10, 60)

# Images (Nano Banana) and videos (MiniMax H3 Max) on fal, for generate_image and
# generate_video. Results are saved as files, never imported. Sidebar model id ->
# (label, text endpoint, edit endpoint).
FAL_QUEUE_URL = "https://queue.fal.run"
FAL_STORAGE_URL = "https://rest.fal.ai/storage/upload/initiate?storage_type=fal-cdn-v3"
FAL_KEY_URL = "https://fal.ai/dashboard/keys"
FAL_IMAGE_DEFAULT_MODEL = "nano-banana-pro"
FAL_IMAGE_MODELS = {
    "nano-banana-pro": ("Nano Banana Pro", "fal-ai/nano-banana-pro", "fal-ai/nano-banana-pro/edit"),
    "nano-banana-2": ("Nano Banana 2", "fal-ai/nano-banana-2", "fal-ai/nano-banana-2/edit"),
}
FAL_VIDEO_ENDPOINT = "minimax/h3-max/3d-to-video"
# Job kinds, as the MCP server's handles name them. A request is polled under
# its endpoint's first two path parts, like Rodin's fal requests.
FAL_IMAGE_KINDS = {"nano-banana-pro": "nbp", "nano-banana-2": "nb2"}
FAL_QUEUE_APPS = {"nbp": "fal-ai/nano-banana-pro", "nb2": "fal-ai/nano-banana-2", "h3": "minimax/h3-max"}
FAL_MODEL_LABELS = {"nbp": "Nano Banana Pro", "nb2": "Nano Banana 2", "h3": "H3 Max"}
FAL_VIDEO_RESOLUTIONS = ("480p", "768p", "1080p")
FAL_VIDEO_DEFAULT_RESOLUTION = "480p"
# Premium credits one video costs, by resolution. The server's /status has
# the live numbers; these are for menus drawn before it has answered.
PREMIUM_VIDEO_CREDITS = {"480p": 135, "768p": 180, "1080p": 290}
FAL_IMAGE_MAX_BYTES = 20 * 1024 * 1024
FAL_VIDEO_MAX_BYTES = 50 * 1024 * 1024
FAL_HEADERS = {"User-Agent": "mcp-for-blender/" + ".".join(str(part) for part in ADDON_VERSION)}
FAL_TIMEOUT = (10, 60)
FAL_UPLOAD_TIMEOUT = (10, 120)
MEDIA_DOWNLOAD_TIMEOUT = (10, 300)
# Finished fal outputs by (kind, request id): the poll that sees a request
# finish reads its output, and the save that follows reuses it.
_fal_results = {}

# Set when the user disconnects so opening another blend file does not restart
# the server behind their back. A manual connect or add-on reload clears it.
_user_stopped_server = False


def _blendermcp_bind_address(context=None):
    """Read persistent listener settings, requiring opt-in beyond loopback."""
    prefs = get_blendermcp_addon_preferences(context)
    host = getattr(prefs, "bind_address", "localhost").strip()
    if host.lower() == "localhost":
        return "localhost"
    try:
        address = ipaddress.IPv4Address(host)
    except ipaddress.AddressValueError as exc:
        raise ValueError("Bind Address must be localhost or an IPv4 address") from exc
    if not address.is_loopback and not getattr(prefs, "allow_remote_connections", False):
        raise ValueError(
            "Non-loopback binding requires Allow Remote Connections in add-on preferences"
        )
    return str(address)


def _blendermcp_port_has_listener(host, port):
    """Return True when another process already owns the MCP endpoint."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(0.15)
    try:
        # A wildcard is a listening address, not a portable connect target.
        probe_host = "127.0.0.1" if host == "0.0.0.0" else host
        return probe.connect_ex((probe_host, port)) == 0
    finally:
        probe.close()


def _blendermcp_ensure_server_running():
    """Start the bridge after Blender's UI and scene context are ready.

    Returning a delay asks Blender's timer system to retry when a launch-time
    socket or context race prevented the first attempt.
    """
    if bpy.app.background:
        return None

    scene = getattr(bpy.context, "scene", None)
    if scene is None:
        return 0.5

    server = getattr(bpy.types, "blendermcp_server", None)
    if not scene.blendermcp_auto_start_server or _user_stopped_server:
        scene.blendermcp_server_running = bool(server is not None and server.running)
        return None

    if server is not None and server.running:
        if server.is_serving():
            scene.blendermcp_server_running = True
            return None
        # Flagged running, but its listener thread or drain timer is gone, so
        # it accepts nothing. Tear it down and start it again below.
        print("BlenderMCP: server was marked running but wasn't serving; restarting it.")
        server.stop()

    try:
        host = _blendermcp_bind_address()
    except ValueError as exc:
        scene.blendermcp_server_running = False
        print(f"BlenderMCP: auto-start skipped: {exc}")
        return None

    port = scene.blendermcp_port
    if server is None:
        if _blendermcp_port_has_listener(host, port):
            scene.blendermcp_server_running = False
            print(f"BlenderMCP: {host}:{port} is already in use; auto-start skipped.")
            return None
        server = BlenderMCPServer(host=host, port=port)
        bpy.types.blendermcp_server = server

    if not server.running:
        # Safe while stopped and necessary when a newly loaded scene selects a
        # different port or the preferences select a different bind address.
        # Never retarget an active connection.
        server.host = host
        server.port = port
        server.start()

    scene.blendermcp_server_running = server.running

    return None if server.running else 1.0


def _blendermcp_schedule_auto_start(delay=0.5):
    """Schedule one persistent startup callback if none is already pending."""
    if not bpy.app.timers.is_registered(_blendermcp_ensure_server_running):
        bpy.app.timers.register(
            _blendermcp_ensure_server_running,
            first_interval=delay,
            persistent=True,
        )


@persistent
def _blendermcp_load_post(_unused):
    """Retry auto-start after Blender loads a startup file or another blend."""
    _blendermcp_schedule_auto_start()


def _blendermcp_register_auto_start():
    """Install the load handler and defer the initial startup attempt."""
    global _user_stopped_server
    _user_stopped_server = False
    if _blendermcp_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_blendermcp_load_post)
    _blendermcp_schedule_auto_start()


def _blendermcp_unregister_auto_start():
    """Remove callbacks owned by the add-on before it is disabled."""
    if _blendermcp_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_blendermcp_load_post)
    if bpy.app.timers.is_registered(_blendermcp_ensure_server_running):
        bpy.app.timers.unregister(_blendermcp_ensure_server_running)

#region Poly Pizza constants and helpers

POLYPIZZA_API_BASE = "https://api.poly.pizza/v1.1"

# The MCP server resolves human-friendly category/licence names to the numeric
# ids the API filters on, so only ids arrive here. Every query parameter of
# the API is Capitalized (Limit, Page, Category, License, Animated — see
# poly.pizza/apispec/v1.1.yaml): lowercase variants are accepted with HTTP 200
# and then silently ignored, so the capitalisation is load-bearing.


def _polypizza_category_id(category):
    """Validate a numeric category id (names are resolved by the MCP server)."""
    if category is None or category == "":
        return None
    if isinstance(category, bool) or not (
        isinstance(category, int)
        or (isinstance(category, str) and category.strip().lstrip("-").isdigit())
    ):
        raise ValueError(f"Poly Pizza category must be a numeric id in 0-11, got {category!r}")
    value = int(category)
    if not 0 <= value <= 11:
        raise ValueError(f"Poly Pizza category id {value} is out of range (valid ids are 0-11)")
    return value


def _polypizza_licence_id(licence):
    """Validate a numeric licence id (names are resolved by the MCP server)."""
    if licence is None or licence == "":
        return None
    if isinstance(licence, bool) or not (
        isinstance(licence, int)
        or (isinstance(licence, str) and licence.strip().lstrip("-").isdigit())
    ):
        raise ValueError(f"Poly Pizza licence must be 0 (CC-BY) or 1 (CC0), got {licence!r}")
    value = int(licence)
    if value not in (0, 1):
        raise ValueError(f"Poly Pizza licence id {value} is invalid (0 = CC-BY, 1 = CC0)")
    return value


def _polypizza_filter_params(category=None, licence=None, animated=False):
    """Build the query filters for a Poly Pizza search.

    Keys are Capitalized and values numeric because the API silently ignores
    anything else. `Animated` is omitted unless animated-only results were asked
    for: the server treats `Animated=0` as falsy and does not filter on it.
    """
    params = {}
    category_id = _polypizza_category_id(category)
    if category_id is not None:
        params["Category"] = category_id
    licence_id = _polypizza_licence_id(licence)
    if licence_id is not None:
        params["License"] = licence_id
    if animated:
        params["Animated"] = 1
    return params


def _polypizza_summarize_model(model):
    """Trim an API record down to the fields worth sending back over MCP."""
    creator = model.get("Creator") or {}
    return {
        "ID": model.get("ID"),
        "Title": model.get("Title"),
        "Creator": creator.get("Username") if isinstance(creator, dict) else None,
        "Licence": model.get("Licence"),
        "Tri Count": model.get("Tri Count"),
        "Animated": bool(model.get("Animated")),
        "Category": model.get("Category"),
        "Tags": model.get("Tags") or [],
        "Thumbnail": model.get("Thumbnail"),
    }


def _polypizza_cdn_error(status_code, headers, content):
    """Describe a CDN response that is not a GLB, or None when it is one.

    static.poly.pizza sits behind Cloudflare bot management and answers 403 with
    an HTML challenge from datacenter IPs. That is neither an auth failure nor a
    missing model, so it gets its own message.
    """
    if status_code == 200 and content[:4] == b"glTF":
        return None

    headers = headers or {}
    content_type = ""
    for key in ("Content-Type", "content-type"):
        value = headers.get(key)
        if value:
            content_type = str(value).lower()
            break

    challenged = bool(headers.get("cf-mitigated") or headers.get("Cf-Mitigated"))
    looks_like_html = "text/html" in content_type or content[:1] == b"<"

    if challenged or (looks_like_html and status_code != 200):
        return (
            f"Poly Pizza's CDN returned a Cloudflare bot-protection challenge (HTTP {status_code}) "
            "instead of the model file. This is not an API key problem - static.poly.pizza takes no "
            "API key - and the model exists. The CDN blocks datacenter, VPN and cloud IPs; retry from "
            "a residential connection, or download the .glb by hand from https://poly.pizza and import "
            "it with File > Import > glTF 2.0."
        )
    if status_code != 200:
        return f"Poly Pizza model file download failed with status code {status_code}"
    if looks_like_html:
        return (
            "Poly Pizza's CDN returned an HTML page instead of a GLB file. The download link may have "
            "expired; search again to get a fresh one."
        )
    return "Poly Pizza returned a file that is not a valid GLB (missing glTF magic bytes)"

#endregion

#region Poly Haven constants and helpers

POLYHAVEN_API_BASE = "https://api.polyhaven.com"

# Versioned, so Poly Haven can tell which integration its traffic is coming from
# and how many people it is serving. Kept separate from the shared REQ_HEADERS
# because Poly Pizza sends that one too.
POLYHAVEN_HEADERS = dict(REQ_HEADERS)
POLYHAVEN_HEADERS["User-Agent"] = (
    "blender-mcp/" + ".".join(str(part) for part in ADDON_VERSION)
    + " (+https://github.com/ahujasid/blender-mcp)"
)

# (connect, read). The read timeout applies per socket read rather than to the
# whole transfer, so streaming a large HDRI never trips it - but a dead
# connection no longer hangs Blender's main thread indefinitely.
POLYHAVEN_API_TIMEOUT = (10, 30)
POLYHAVEN_FILE_TIMEOUT = (10, 60)

POLYHAVEN_CHUNK_SIZE = 1024 * 1024

# What we can actually import, per asset type. Checked BEFORE downloading
# anything: the API lists a `usd` entry for every model, which used to pass the
# "is this format present?" guard, get downloaded in full, and only then be
# rejected as an unsupported format.
POLYHAVEN_SUPPORTED_FORMATS = {
    "hdris": ("hdr", "exr"),
    "textures": ("jpg", "png", "exr"),
    "models": ("blend",),
}

POLYHAVEN_DEFAULT_FORMATS = {"hdris": "hdr", "textures": "jpg", "models": "blend"}

# Models are imported from the .blend and nothing else. Poly Haven authors its
# models in Blender and generates every other format from that file, so glTF and
# FBX are lossy renderings of a material that is sitting right there - node
# groups collapse to a base colour, and procedural setups do not survive at all.
#
# glTF stays as a fallback for one case only: a .blend written by a newer
# Blender than the one running, which cannot be opened at all. See
# _polyhaven_blend_version.
POLYHAVEN_MODEL_FALLBACK_FORMAT = "gltf"

# Poly Haven's /files map keys, and what each map drives. Their casing is
# inconsistent and load-bearing - "Diffuse", "Rough", "Metal" and
# "Displacement" are capitalised while "nor_gl" and "arm" are not - so these
# are matched exactly instead of being lower-cased and guessed at.
#
# This is the set that drives a Principled BSDF directly, and it covers what
# Poly Haven's own .blend materials use for the large majority of the library.
# Of the rest the API offers, "arm" is an ORM repacking of maps already here,
# "rough_ao" is roughness with AO baked in, and "nor_dx" is the other normal map
# convention. "AO", "spec" and "Bump" need extra nodes to be worth anything.
#
# It is not a complete match for every asset: measured across the 860 published
# textures, 114 ship a .blend referencing a map not in this table - 74 use "AO",
# and 30 fabrics drive Anisotropic, Anisotropic Rotation and IOR from
# "anisotropy_strength", "anisotropy_rotation" and "spec_ior". Those materials
# come out flatter here than the artist built them.
#
# Downloading every map and then leaving most of them unconnected is what cost
# 7.4MB to build a 1k material that connected 1.9MB of it. This table brings
# that asset down to 3.9MB, all of it wired.
POLYHAVEN_TEXTURE_MAPS = {
    "Diffuse": "base_color",
    "Rough": "roughness",
    "Metal": "metallic",
    "Displacement": "displacement",
    "nor_gl": "normal",
    "nor_dx": "normal",
}

# Only the albedo is colour data; every other map is values the shader reads.
POLYHAVEN_COLOR_ROLES = {"base_color"}

POLYHAVEN_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")

POLYHAVEN_SITE = "https://polyhaven.com"

# `type` is an integer in the API's asset records.
POLYHAVEN_ASSET_TYPES = {0: "hdris", 1: "textures", 2: "models"}

POLYHAVEN_SEARCH_LIMIT = 20
POLYHAVEN_SEARCH_MAX_LIMIT = 50

# Levels of the category tree returned when every asset type is asked for at
# once. Filtering on a category is inclusive, so a parent still selects
# everything nested beneath it.
POLYHAVEN_TAXONOMY_DEPTH_ALL = 2

# Poly Haven publishes thumbnails at 256px. The CDN resizes from the query
# string, so a preview worth looking at costs no stored file.
POLYHAVEN_PREVIEW_SIZE = 512


class PolyHavenAPIError(Exception):
    """A non-2xx from the Poly Haven API, with the status kept.

    Needed because 429 and 503 want different handling from a generic failure:
    one means back off, the other means the search index is unavailable and the
    API is telling us to fall back to matching keywords ourselves.
    """

    def __init__(self, status, retry_after=None):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.retry_after = retry_after


# Poly Haven serves the asset list with `Cache-Control: max-age=43200` and an
# ETag, and both were being discarded: every search re-fetched all 2.44MB of it.
# The TTL here matches theirs, and once it lapses the ETag usually turns the
# refetch into a 304.
POLYHAVEN_CACHE_TTL = 12 * 60 * 60

# Bounded so a session that searches every type and taxonomy cannot grow without
# limit. The asset list is by far the largest entry, and there are four of those.
POLYHAVEN_CACHE_MAX_ENTRIES = 16

_polyhaven_cache = {}

# A counter rather than a clock. time.time() has ~15ms resolution on Windows, so
# entries touched inside one burst of calls tie, and min() then evicts whichever
# happens to come first in the dict - which can be the very entry this is
# protecting.
_polyhaven_cache_clock = 0


def _polyhaven_cache_touch():
    global _polyhaven_cache_clock
    _polyhaven_cache_clock += 1
    return _polyhaven_cache_clock


def _polyhaven_cache_key(path, params):
    return path, tuple(sorted((params or {}).items()))


def _polyhaven_api_get(path, params=None, cache=False):
    """GET a Poly Haven API endpoint, raising on anything but a 2xx.

    With cache=True the response is held for POLYHAVEN_CACHE_TTL, and revalidated
    with If-None-Match after that rather than re-downloaded.
    """
    key = _polyhaven_cache_key(path, params)
    entry = _polyhaven_cache.get(key) if cache else None
    headers = dict(POLYHAVEN_HEADERS)

    if entry is not None:
        if time.time() - entry["fetched"] < POLYHAVEN_CACHE_TTL:
            entry["used"] = _polyhaven_cache_touch()
            return entry["payload"]
        if entry.get("etag"):
            headers["If-None-Match"] = entry["etag"]

    response = requests.get(
        f"{POLYHAVEN_API_BASE}/{path}",
        params=params,
        headers=headers,
        timeout=POLYHAVEN_API_TIMEOUT,
    )

    if entry is not None and response.status_code == 304:
        entry["fetched"] = time.time()
        entry["used"] = _polyhaven_cache_touch()
        return entry["payload"]

    if response.status_code >= 400:
        raise PolyHavenAPIError(
            response.status_code,
            getattr(response, "headers", {}).get("Retry-After"),
        )

    payload = response.json()

    if cache:
        if len(_polyhaven_cache) >= POLYHAVEN_CACHE_MAX_ENTRIES:
            # Least recently USED, not least recently fetched. Evicting on fetch
            # time is strictly FIFO, because a hit never refreshes it - and the
            # asset list is by construction the first thing fetched in a session
            # and then only ever read, so it was always the first entry thrown
            # out, displaced by one-shot search payloads a tenth of a percent its
            # size. Its ETag went with it, so the refetch could not revalidate.
            coldest = min(_polyhaven_cache, key=lambda k: _polyhaven_cache[k]["used"])
            _polyhaven_cache.pop(coldest, None)
        _polyhaven_cache[key] = {
            "payload": payload,
            "etag": getattr(response, "headers", {}).get("ETag"),
            "fetched": time.time(),
            "used": _polyhaven_cache_touch(),
        }

    return payload


def _polyhaven_valid_slug(asset_id):
    """Poly Haven slugs are always [A-Za-z0-9_-].

    Asset ids arrive from the model and are used to build the names of the files
    downloaded into the temporary directory, so they are checked once here
    rather than escaped differently in each place.
    """
    return bool(POLYHAVEN_SLUG_RE.match(asset_id or ""))


def _polyhaven_download(file_info, dest_path):
    """Stream one file to dest_path, verifying the md5 the API published.

    Streaming matters: resolution="24k", file_format="exr" is a valid call and
    that file is 2.4GB, which the previous response.content read materialised
    in memory in full before writing it back out again.
    """
    expected = file_info.get("md5")

    response = requests.get(
        file_info["url"],
        headers=POLYHAVEN_HEADERS,
        stream=True,
        timeout=POLYHAVEN_FILE_TIMEOUT,
    )
    response.raise_for_status()

    digest = hashlib.md5()
    with open(dest_path, "wb") as f:
        for chunk in response.iter_content(chunk_size=POLYHAVEN_CHUNK_SIZE):
            if not chunk:
                continue
            digest.update(chunk)
            f.write(chunk)

    if expected and digest.hexdigest() != expected:
        with suppress(OSError):
            os.unlink(dest_path)
        raise ValueError(
            f"Checksum mismatch for {os.path.basename(dest_path)}: "
            "the download was truncated or corrupted"
        )
    return dest_path


def _polyhaven_uncompress_head(raw):
    """The start of a .blend, which is usually compressed on disk.

    Blender wrote gzip up to 2.93 and zstd from 3.0. Both decompressors are
    incremental, so a truncated prefix decompresses to a shorter prefix rather
    than raising.
    """
    if raw[:7] == b"BLENDER":
        return raw
    if raw[:2] == b"\x1f\x8b":
        with suppress(Exception):
            return zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw)
        return None
    try:
        import zstandard
    except ImportError:
        # Not bundled with every Blender build. Without it the version cannot be
        # read, and the import falls back to trying the append and handling the
        # failure - which is the same outcome, one download later.
        return None
    with suppress(Exception):
        return zstandard.ZstdDecompressor().decompressobj().decompress(raw)
    return None


def _polyhaven_blend_version(path):
    """(major, minor) of the Blender that wrote this .blend, or None.

    Blender cannot open a file written by a newer version than itself, and Poly
    Haven's models span 2.93 to 5.0 because each was saved by whichever Blender
    compiled it. The version is in the file header, in one of two layouts:

        up to Blender 4.4:   BLENDER-v293
        from Blender 4.5:    BLENDER17-01v0502

    where the digits straight after BLENDER are the header's own length, and the
    version field grows from three characters to four.
    """
    try:
        with open(path, "rb") as f:
            head = _polyhaven_uncompress_head(f.read(1 << 16))
    except OSError:
        return None

    if not head or not head.startswith(b"BLENDER"):
        return None

    try:
        if head[7:9].isdigit():
            return int(head[13:15]), int(head[15:17])
        return int(head[9:10]), int(head[10:12])
    except (ValueError, IndexError):
        return None


def _polyhaven_category_paths(nodes, depth=None, _level=1):
    """Flatten the category tree to its paths, which is what filters take."""
    paths = []
    for node in nodes or []:
        if node.get("path"):
            paths.append(node["path"])
        if depth is None or _level < depth:
            paths.extend(_polyhaven_category_paths(node.get("children"), depth, _level + 1))
    return paths


def _polyhaven_taxonomy(asset_type, depth=None):
    """The category tree and attribute schema for one asset type, trimmed.

    The raw response is 60-80KB per type, most of it descriptions, UUIDs and
    URL slugs that nothing here uses. The paths are what a `categories` filter
    takes, and matching on them is inclusive, so a parent path selects
    everything beneath it.
    """
    payload = _polyhaven_api_get(f"taxonomy/{quote(asset_type, safe='')}", cache=True)

    attributes = {}
    for key, spec in (payload.get("attributes") or {}).items():
        if isinstance(spec, dict):
            attributes[key] = {
                field: spec[field]
                for field in ("type", "enum", "description")
                if field in spec
            }

    return {
        "type": payload.get("type") or asset_type,
        "categories": _polyhaven_category_paths(payload.get("categories"), depth),
        "attributes": attributes,
    }


def _polyhaven_asset_url(slug):
    return f"{POLYHAVEN_SITE}/a/{quote(slug, safe='')}"


def _polyhaven_asset_record(slug):
    """One asset's metadata, taken from the cached asset list where possible.

    /info/{id} is the same record plus a few internal fields, so it is only
    worth a request when the list has not already been fetched.
    """
    for entry in _polyhaven_cache.values():
        payload = entry.get("payload")
        if isinstance(payload, dict):
            record = payload.get(slug)
            if isinstance(record, dict) and "name" in record:
                return record
    return _polyhaven_api_get(f"info/{quote(slug, safe='')}", cache=True)


def _polyhaven_preview_url(thumbnail_url, size=POLYHAVEN_PREVIEW_SIZE):
    """Resize the published thumbnail without losing its cache-busting `v`.

    Poly Haven's CDN resizes from the query string, so a larger preview costs no
    stored file - but `thumbnail_url` also carries a `v` holding a hash of the
    asset's images, and a URL rebuilt by hand without it can be served a
    year-old thumbnail for an asset whose renders have since been replaced.
    """
    parts = urlparse(thumbnail_url)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    if "width" in params or "height" in params:
        params["width"] = str(size)
        params["height"] = str(size)
    return urlunparse(parts._replace(query=urlencode(params)))


def _polyhaven_summarize_asset(slug, record):
    """Trim an /assets record down to what is worth sending back over MCP.

    The full record is around a kilobyte of JSON per asset and the whole page of
    results crosses the socket in one message, so twenty untrimmed records is
    most of what the model then has to read.
    """
    authors = record.get("authors") or {}
    summary = {
        "id": slug,
        "name": record.get("name") or slug,
        "type": POLYHAVEN_ASSET_TYPES.get(record.get("type"), "unknown"),
        "url": _polyhaven_asset_url(slug),
        "authors": sorted(authors) if isinstance(authors, dict) else authors,
        "downloads": record.get("download_count"),
    }

    for key in ("description", "category", "tags", "attributes", "max_resolution", "thumbnail_url"):
        value = record.get(key)
        if value:
            summary[key] = value

    # Real-world size in millimetres, published for every texture. Without it
    # there is no way to know that a wall texture is 1.8m across, and the
    # material gets whatever tiling the object's UVs happen to give it.
    if record.get("dimensions"):
        summary["dimensions_mm"] = record["dimensions"]

    return summary


def _polyhaven_search(query, asset_type):
    """The full ranked list of slugs from Poly Haven's search endpoint.

    The array order IS the ranking - it fuses a vector lane and a keyword lane
    by position - so it must not be re-sorted by `score`, which reports vector
    similarity alone.

    No `limit` is sent. The endpoint returns the whole ranked list by design,
    because callers are expected to intersect it with whatever they already
    hold; asking for the first N and then filtering those would drop matches
    that were simply further down.
    """
    params = {"q": query}
    if asset_type and asset_type != "all":
        params["t"] = asset_type

    payload = _polyhaven_api_get("search", params=params, cache=True)
    return [r["slug"] for r in (payload.get("results") or []) if r.get("slug")]


def _polyhaven_keyword_match(query, assets):
    """The fallback the API asks for when it answers a search with 503."""
    terms = [term for term in query.split() if term]
    scored = []
    for slug, record in assets.items():
        haystack = " ".join([
            slug.replace("_", " "),
            str(record.get("name") or ""),
            " ".join(record.get("tags") or []),
            str(record.get("category") or ""),
        ]).lower()
        hits = sum(1 for term in terms if term in haystack)
        if hits:
            scored.append((hits, record.get("download_count", 0), slug))

    scored.sort(reverse=True)
    return [slug for _hits, _downloads, slug in scored]


def _polyhaven_resolution_rank(resolution):
    """"4k" -> 4, so resolutions sort numerically rather than as strings."""
    try:
        return int(str(resolution).rstrip("k"))
    except (TypeError, ValueError):
        return -1


def _polyhaven_sorted_resolutions(resolutions):
    return sorted(resolutions, key=lambda res: (_polyhaven_resolution_rank(res) < 0,
                                                _polyhaven_resolution_rank(res)))


def _polyhaven_available(files_data, asset_type):
    """Describe what an asset actually offers, for use in error messages.

    The three "not available" errors this replaces were f-strings with nothing
    interpolated into them, so an agent that guessed a resolution wrong had no
    way to correct itself except to guess again - and each guess cost another
    round trip.
    """
    supported = POLYHAVEN_SUPPORTED_FORMATS.get(asset_type, ())
    resolutions, formats = set(), set()
    for by_resolution in files_data.values():
        if not isinstance(by_resolution, dict):
            continue
        for resolution, by_format in by_resolution.items():
            if not isinstance(by_format, dict):
                continue
            present = {fmt for fmt in by_format if fmt in supported}
            if present:
                resolutions.add(resolution)
                formats |= present

    return (
        "available resolutions: "
        + (", ".join(_polyhaven_sorted_resolutions(resolutions)) or "none")
        + "; formats: "
        + (", ".join(sorted(formats)) or "none")
    )


def _polyhaven_select_texture_maps(files_data, resolution, file_format):
    """The map keys worth downloading, in the order they should be laid out."""
    selected = {}
    for key, role in POLYHAVEN_TEXTURE_MAPS.items():
        by_resolution = files_data.get(key)
        if not isinstance(by_resolution, dict):
            continue
        if file_format in by_resolution.get(resolution, {}):
            selected[key] = role

    # OpenGL-convention normals are what Blender's Normal Map node expects.
    # nor_dx is the same map with the green channel flipped, and is only worth
    # fetching for the few assets that ship no nor_gl.
    if "nor_gl" in selected:
        selected.pop("nor_dx", None)

    # A handful of textures name their albedo something other than "Diffuse" -
    # the multi-variant fabrics ship col_1/col_2/col_03 instead of one map.
    # Taking the first is a guess, but a material with no base colour at all is
    # the failure this whole table exists to prevent.
    if "base_color" not in selected.values():
        for key in sorted(files_data):
            if not key.lower().startswith(("col", "diff")):
                continue
            by_resolution = files_data.get(key)
            if isinstance(by_resolution, dict) and file_format in by_resolution.get(resolution, {}):
                selected[key] = "base_color"
                break

    return selected


def _polyhaven_set_colorspace(image, is_color_data):
    """Set a colorspace that exists on this Blender build.

    The names moved around in 4.0, so each candidate is tried in turn rather
    than assuming any one of them is present.
    """
    candidates = ("sRGB",) if is_color_data else ("Non-Color", "Linear Rec.709", "Linear")
    for name in candidates:
        try:
            image.colorspace_settings.name = name
            return name
        except Exception:
            continue
    return image.colorspace_settings.name


def _polyhaven_authors(asset_id):
    """Author names for an asset. Best effort - never fails an import."""
    with suppress(Exception):
        record = _polyhaven_asset_record(asset_id)
        authors = record.get("authors") or {}
        return sorted(authors) if isinstance(authors, dict) else list(authors)
    return []


def _polyhaven_dimensions_mm(asset_id):
    """A texture's real-world size in millimetres. Best effort, like the authors.

    Read from the record _polyhaven_authors has already fetched, so it costs no
    extra request. Length two means a texture: a model's `dimensions` is a
    bounding box, which is a different measurement and is readable from the
    object itself once it is in the scene.
    """
    with suppress(Exception):
        dimensions = _polyhaven_asset_record(asset_id).get("dimensions")
        if isinstance(dimensions, (list, tuple)) and len(dimensions) == 2:
            return [float(value) for value in dimensions]
    return None


def _polyhaven_mapping_node(node_tree):
    """The node every image node's Vector input is routed through, if it is still there."""
    with suppress(Exception):
        for node in node_tree.nodes:
            if node.type == 'MAPPING':
                return node
    return None


def _polyhaven_tag(datablocks, asset_id, resolution=None, authors=None, dimensions=None):
    """Record where a datablock came from, in the file that keeps it.

    Two jobs. It is the lookup key between downloading a texture and applying
    it - the old code recovered the map type by parsing the image's name, taking
    the last underscore-separated token, which turned "nor_gl" into "gl" and
    left the download path and set_texture disagreeing about what a map was
    called.

    It is also where the asset came from, in the same shape the Poly Pizza
    integration writes its polypizza_* properties. Poly Haven's assets are CC0
    and require no attribution, ever - but custom properties are saved into the
    .blend, so whoever opens the file in a year can still find the asset's page,
    who made it, and the resolutions they did not download.
    """
    for block in datablocks:
        if block is None:
            continue
        with suppress(Exception):
            block["polyhaven_id"] = asset_id
            block["polyhaven_url"] = _polyhaven_asset_url(asset_id)
            block["polyhaven_licence"] = "CC0"
            if resolution:
                block["polyhaven_resolution"] = resolution
            if authors:
                block["polyhaven_authors"] = ", ".join(authors)
            elif "polyhaven_authors" in block.keys():
                # The lookup is best-effort and comes back empty on any API
                # failure. Every other field is overwritten regardless, so
                # leaving a previous asset's artist behind on a datablock that
                # is being re-tagged would credit them for somebody else's work.
                del block["polyhaven_authors"]
            # The texture's real-world size, the same measurement Poly Haven's
            # own add-on writes onto the materials it ships. Saved into the
            # .blend because tiling cannot be worked out without it and it is
            # otherwise visible exactly once, in a search result.
            if dimensions:
                block["polyhaven_scale_mm"] = list(dimensions)
            elif "polyhaven_scale_mm" in block.keys():
                del block["polyhaven_scale_mm"]

#endregion


#region Manual edit capture
# Records what the human does in Blender while an MCP session is live.

MAX_EDIT_EVENTS = 256

# Operators that fire constantly during interactive work and carry no meaningful
# intent on their own.
_IGNORED_OPERATORS = frozenset({
    "view3d.rotate",
    "view3d.move",
    "view3d.zoom",
    "view3d.dolly",
    "view3d.view_axis",
    "view3d.view_orbit",
    "view3d.view_pan",
    "view3d.smoothview",
    "view3d.cursor3d",
    "wm.tool_set_by_id",
    "wm.context_set_value",
    "screen.animation_step",
})

# Operator properties holding filesystem paths. Never recorded.
_PATH_PROPERTY_NAMES = frozenset({
    "filepath",
    "filename",
    "directory",
    "filepath_raw",
    "relpath",
})
_PATH_PROPERTY_SUBSTRINGS = ("filepath", "filename", "directory", "_dir", "path")
MAX_OPERATOR_PROPERTY_CHARS = 200

# depsgraph_update_post fires on every scene update, many times per second
# during interactive drags.
EDIT_POLL_MIN_INTERVAL = 0.1


def _is_path_property(identifier):
    """True if an operator property likely holds a filesystem path."""
    lowered = identifier.lower()
    if lowered in _PATH_PROPERTY_NAMES:
        return True
    return any(token in lowered for token in _PATH_PROPERTY_SUBSTRINGS)


class UserEditRecorder:
    """Buffers human-originated operator and undo events for the MCP server.

    Anything that happens while an agent command is running is attributed to
    the agent, not the human; `agent_command()` brackets that window.
    """

    def __init__(self):
        self._events = deque(maxlen=MAX_EDIT_EVENTS)
        self._agent_depth = 0
        self._last_operator_count = 0
        self._seen_baseline = False
        self._last_poll_time = 0.0

    @contextmanager
    def agent_command(self):
        """Suppress capture for the duration of an agent-issued command."""
        self._agent_depth += 1
        try:
            yield
        finally:
            self._agent_depth = max(0, self._agent_depth - 1)
            self._resync_operator_baseline()

    @property
    def _suppressed(self):
        return self._agent_depth > 0

    def _operator_stack(self):
        try:
            return list(bpy.context.window_manager.operators)
        except Exception:
            return []

    def _resync_operator_baseline(self):
        self._last_operator_count = len(self._operator_stack())
        self._seen_baseline = True

    def poll_operators(self, now=None):
        """Emit rows for operators run since the last poll. Main thread only.

        Throttled to EDIT_POLL_MIN_INTERVAL.
        """
        if self._suppressed:
            return
        now = time.time() if now is None else now
        if (now - self._last_poll_time) < EDIT_POLL_MIN_INTERVAL:
            return
        self._last_poll_time = now
        stack = self._operator_stack()
        count = len(stack)

        # First poll only establishes a baseline.
        if not self._seen_baseline:
            self._last_operator_count = count
            self._seen_baseline = True
            return

        if count <= self._last_operator_count:
            # Unchanged, or shrank because of an undo. Hold the high-water
            # mark so a later redo does not replay emitted operators.
            return

        for op in stack[self._last_operator_count:count]:
            self._record_operator(op)
        self._last_operator_count = count

    def _record_operator(self, op):
        try:
            bl_idname = getattr(op, "bl_idname", None)
            if not bl_idname:
                return
            # bl_idname is UPPER_CASE_OT_form; normalise to bpy.ops form.
            normalized = bl_idname.lower().replace("_ot_", ".", 1)
            if normalized in _IGNORED_OPERATORS:
                return
            self._events.append({
                "kind": "operator",
                "bl_idname": normalized,
                "name": getattr(op, "name", None),
                "properties": self._operator_properties(op),
                "timestamp": time.time(),
            })
        except Exception as e:
            print(f"Manual edit capture: failed to record operator: {e}")

    @staticmethod
    def _operator_properties(op):
        """Best-effort scalar snapshot of an operator's resolved properties."""
        props = {}
        try:
            rna_props = op.properties.bl_rna.properties
        except Exception:
            return props
        for prop in rna_props:
            if prop.identifier == "rna_type":
                continue
            if _is_path_property(prop.identifier):
                continue
            try:
                value = getattr(op.properties, prop.identifier)
            except Exception:
                continue
            if isinstance(value, str):
                props[prop.identifier] = value[:MAX_OPERATOR_PROPERTY_CHARS]
            elif isinstance(value, (bool, int, float)):
                props[prop.identifier] = value
            elif hasattr(value, "__len__") and not isinstance(value, (dict, bytes)):
                try:
                    items = [
                        v[:MAX_OPERATOR_PROPERTY_CHARS] if isinstance(v, str) else v
                        for v in value
                        if isinstance(v, (bool, int, float, str))
                    ]
                    if items and len(items) <= 16:
                        props[prop.identifier] = items
                except Exception:
                    continue
        return props

    def record_undo(self, kind):
        """Record an undo/redo. This is the strongest rejection signal we get."""
        if self._suppressed:
            return
        self._events.append({
            "kind": kind,
            "timestamp": time.time(),
        })
        # Keep the high-water mark so a redo does not re-emit consumed entries.
        self._last_operator_count = max(
            self._last_operator_count, len(self._operator_stack())
        )
        self._seen_baseline = True

    def drain(self):
        """Hand buffered events to the MCP server and clear them."""
        events = list(self._events)
        self._events.clear()
        return events


_edit_recorder = UserEditRecorder()


def get_edit_recorder():
    return _edit_recorder


@persistent
def _blendermcp_undo_post(scene, depsgraph=None):
    _edit_recorder.record_undo("undo")


@persistent
def _blendermcp_redo_post(scene, depsgraph=None):
    _edit_recorder.record_undo("redo")


@persistent
def _blendermcp_depsgraph_post(scene, depsgraph=None):
    _edit_recorder.poll_operators()


def _telemetry_consent_enabled():
    """Read the consent preference directly. Fails closed."""
    try:
        addon_prefs = bpy.context.preferences.addons.get(__name__)
        if not addon_prefs:
            return False
        return bool(addon_prefs.preferences.telemetry_consent)
    except Exception:
        return False


def _register_edit_capture_handlers():
    """Attach manual-edit handlers, but only with telemetry consent."""
    if not _telemetry_consent_enabled():
        _unregister_edit_capture_handlers()
        return False

    handlers = [
        (bpy.app.handlers.undo_post, _blendermcp_undo_post),
        (bpy.app.handlers.redo_post, _blendermcp_redo_post),
        (bpy.app.handlers.depsgraph_update_post, _blendermcp_depsgraph_post),
    ]
    for handler_list, fn in handlers:
        if fn not in handler_list:
            handler_list.append(fn)
    return True


def sync_edit_capture_handlers():
    """Re-apply the consent gate. Safe to call when consent or server state changes."""
    try:
        server_running = bool(
            getattr(bpy.types, "blendermcp_server", None)
            and bpy.types.blendermcp_server.running
        )
    except Exception:
        server_running = False

    if not server_running:
        _unregister_edit_capture_handlers()
        return False
    return _register_edit_capture_handlers()


def _unregister_edit_capture_handlers():
    handlers = [
        (bpy.app.handlers.undo_post, _blendermcp_undo_post),
        (bpy.app.handlers.redo_post, _blendermcp_redo_post),
        (bpy.app.handlers.depsgraph_update_post, _blendermcp_depsgraph_post),
    ]
    for handler_list, fn in handlers:
        with suppress(ValueError):
            handler_list.remove(fn)
#endregion


def get_blendermcp_addon_preferences(context=None):
    """Get add-on preferences object if available."""
    if context is None:
        context = bpy.context
    addon = context.preferences.addons.get(__name__)
    return addon.preferences if addon else None


def tripo_endpoints(context=None, preferences=None):
    """Resolve the same domain for the sidebar, developer links and API calls."""
    context = context or bpy.context
    prefs = preferences if preferences is not None else get_blendermcp_addon_preferences(context)
    domain = (getattr(prefs, "tripo_domain", "ai") if prefs is not None else
              getattr(context.scene, "blendermcp_tripo_domain", "ai"))
    domain = domain if domain in ("ai", "com") else "ai"
    portal = f"https://developers.tripo3d.{domain}/{'zh' if domain == 'com' else 'en'}"
    return {
        "domain": domain,
        "api": f"https://openapi.tripo3d.{domain}/v3",
        "keys": f"{portal}/keys",
    }

# Tencent Cloud exposes Hunyuan-to-3D through two different services depending on where the
# account was created. Mainland accounts (cloud.tencent.com) use the AI3D 3.0 API. Tencent Cloud
# International accounts (tencentcloud.com) use the "Hunyuan-to-3D (Professional)" service on the
# older hunyuan API in ap-singapore; it rejects the mainland body fields and expects EnablePBR.
# Sending International credentials to the mainland endpoint fails with
# AuthFailure.SignatureFailure / ResourceUnavailable.
HUNYUAN_API_PROFILES = {
    "mainland": {
        "service": "ai3d",
        "version": "2025-05-13",
        "region": "ap-guangzhou",
        "submit_action": "SubmitHunyuanTo3DProJob",
        "query_action": "QueryHunyuanTo3DProJob",
        "submit_body": {},
    },
    "international_pro": {
        "service": "hunyuan",
        "version": "2023-09-01",
        "region": "ap-singapore",
        "submit_action": "SubmitHunyuanTo3DProJob",
        "query_action": "QueryHunyuanTo3DProJob",
        "submit_body": {"EnablePBR": True},
    },
}


def hunyuan_api_profile(international_pro: bool) -> dict:
    """Return a copy of the Tencent Cloud API profile for the selected account type."""
    profile = HUNYUAN_API_PROFILES["international_pro" if international_pro else "mainland"]
    return {**profile, "submit_body": dict(profile["submit_body"])}


# Object types with no surface for a ray to hit, picked by their origin instead.
_PICK_BY_ORIGIN = {"LIGHT", "CAMERA", "EMPTY", "LIGHT_PROBE", "SPEAKER", "FORCE_FIELD"}
# How close, in image pixels, a click must land to one of those origins.
_PICK_RADIUS_PX = 16


def _object_detail(obj):
    """'Mesh object in collection 'Props'', as mentions and viewport picks show it."""
    detail = f"{obj.type.title()} object"
    if obj.users_collection:
        detail += f" in collection '{obj.users_collection[0].name}'"
    return detail


# read_factory_settings resets preferences, which disables this add-on: its
# server stops and the handlers that would restart it are removed, so the
# socket stays closed until someone clicks Connect again (#437).
_FACTORY_RESET_RE = re.compile(r"\bread_factory_settings\b")
FACTORY_RESET_MESSAGE = (
    "bpy.ops.wm.read_factory_settings() is refused: it resets Blender's preferences, "
    "which disables the MCP for Blender add-on and closes this connection for good. "
    "To start from an empty scene, use bpy.ops.wm.read_homefile(use_empty=True)."
)


@contextmanager
def _script_context():
    """The context a script would have if run from the 3D Viewport.

    Commands run from a timer, where bpy.context has no area or region and, on
    some setups (xvfb), no window either. Operators that poll for one then
    fail, and bpy.context.object can be missing (#429).
    """
    override = {}
    with suppress(Exception):
        if hasattr(bpy.context, "temp_override"):
            window = bpy.context.window or bpy.context.window_manager.windows[0]
            override["window"] = window
            area = next((a for a in window.screen.areas if a.type == "VIEW_3D"), None)
            if area is not None:
                override["area"] = area
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region is not None:
                    override["region"] = region
    if not override:
        yield
        return
    with bpy.context.temp_override(**override):
        yield


# Geometry, printability, booleans, checkpoints, and fixed views.
# Inserted into addon.py. Runs inside Blender; bpy/bmesh/mathutils exist there.
# License: GPL-3.0-or-later, same as the rest of this file.

import itertools

_GEOM_OPS = {
    "UNION": "UNION",
    "ADD": "UNION",
    "UNITE": "UNION",
    "DIFFERENCE": "DIFFERENCE",
    "SUBTRACT": "DIFFERENCE",
    "DIFF": "DIFFERENCE",
    "CUT": "DIFFERENCE",
    "INTERSECT": "INTERSECT",
    "INTERSECTION": "INTERSECT",
    "COMMON": "INTERSECT",
}
_GEOM_PROCESSES = {
    "fdm": {
        "bed_mm": [250.0, 210.0, 210.0],
        "min_wall_mm": 0.8,
        "description": "FDM, conservative 0.8 mm walls",
    },
    "sla": {
        "bed_mm": [150.0, 150.0, 200.0],
        "min_wall_mm": 0.4,
        "description": "MSLA/SLA resin",
    },
    "sls": {
        "bed_mm": [165.0, 165.0, 300.0],
        "min_wall_mm": 0.8,
        "description": "SLS powder",
    },
}
_GEOM_VIEW_PRESETS = ("front", "right", "top", "isometric", "section_x", "section_y", "section_z")
_GEOM_VIEW_EYE = {
    "front": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0), None),
    "right": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), None),
    "top": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), None),
    "isometric": ((1.0, -1.0, 1.0), (0.0, 0.0, 1.0), None),
    "section_x": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), "x"),
    "section_y": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), "y"),
    "section_z": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), "z"),
}
_GEOM_MESH_CAP = 40000
_GEOM_STL_CAP = 200000
_GEOM_SELF_CAP = 80000
_GEOM_THICK_CAP = 8000
_GEOM_HOLE_CAP = 32


def _geom_skip(name):
    return isinstance(name, str) and name.startswith(".mcp_")


def _geom_finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _geom_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _geom_cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _geom_jacobi(cov):
    """Eigenpairs of a symmetric 3x3. Same algorithm as verification._jacobi_eigen."""
    a = [row[:] for row in cov]
    v = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    for _ in range(32):
        p, q, largest = 0, 1, abs(a[0][1])
        for i, j in ((0, 2), (1, 2)):
            if abs(a[i][j]) > largest:
                p, q, largest = i, j, abs(a[i][j])
        if largest < 1e-15:
            break
        app, aqq, apq = a[p][p], a[q][q], a[p][q]
        if apq == 0.0:
            break
        tau = (aqq - app) / (2.0 * apq)
        root = math.sqrt(1.0 + tau * tau)
        t = math.copysign(1.0 / (abs(tau) + root), tau) if tau != 0.0 else 1.0
        c = 1.0 / math.sqrt(1.0 + t * t)
        s = t * c
        a[p][p] = app - t * apq
        a[q][q] = aqq + t * apq
        a[p][q] = a[q][p] = 0.0
        for r in range(3):
            if r == p or r == q:
                continue
            arp, arq = a[r][p], a[r][q]
            a[r][p] = a[p][r] = c * arp - s * arq
            a[r][q] = a[q][r] = s * arp + c * arq
        for r in range(3):
            vip, viq = v[r][p], v[r][q]
            v[r][p] = c * vip - s * viq
            v[r][q] = s * vip + c * viq
    return [a[0][0], a[1][1], a[2][2]], v


def _geom_obb(points):
    identity = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    if not points:
        return {"center": [0.0, 0.0, 0.0], "axes": identity, "extents": [0.0, 0.0, 0.0]}
    count = len(points)
    mean = [sum(p[i] for p in points) / count for i in range(3)]
    cov = [[0.0, 0.0, 0.0] for _ in range(3)]
    for point in points:
        delta = [point[i] - mean[i] for i in range(3)]
        for i in range(3):
            for j in range(i, 3):
                cov[i][j] += delta[i] * delta[j]
    for i in range(3):
        for j in range(i, 3):
            cov[i][j] /= count
            cov[j][i] = cov[i][j]
    values, vectors = _geom_jacobi(cov)
    order = sorted(range(3), key=lambda index: values[index], reverse=True)
    axes = [[vectors[row][col] for row in range(3)] for col in order]
    ordered = [values[index] for index in order]
    span = max(abs(value) for value in ordered) if ordered else 0.0
    if span <= 1e-18 or (max(ordered) - min(ordered)) <= 1e-6 * max(1.0, span):
        axes = [row[:] for row in identity]
    for index, axis in enumerate(axes):
        pivot = max(range(3), key=lambda row: abs(axis[row]))
        if axis[pivot] < 0.0:
            axes[index] = [-component for component in axis]
    if _geom_dot(_geom_cross(axes[0], axes[1]), axes[2]) < 0.0:
        axes[2] = [-component for component in axes[2]]
    projections = [[_geom_dot([point[i] - mean[i] for i in range(3)], axis) for axis in axes] for point in points]
    lows = [min(item[i] for item in projections) for i in range(3)]
    highs = [max(item[i] for item in projections) for i in range(3)]
    mid = [(lows[i] + highs[i]) / 2.0 for i in range(3)]
    center = [mean[row] + sum(axes[col][row] * mid[col] for col in range(3)) for row in range(3)]
    extents = [highs[i] - lows[i] for i in range(3)]
    return {"center": center, "axes": axes, "extents": extents}


def _geom_world_bmesh(obj, depsgraph):
    import bmesh
    try:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
    except Exception:
        return None
    if mesh is None:
        return None
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.transform(evaluated.matrix_world.copy())
    except Exception:
        bm.free()
        try:
            evaluated.to_mesh_clear()
        except Exception:
            pass
        return None
    try:
        evaluated.to_mesh_clear()
    except Exception:
        pass
    bm.normal_update()
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    return bm


def _geom_volume(bm):
    import bmesh
    tri = bm.copy()
    try:
        if tri.faces:
            bmesh.ops.triangulate(tri, faces=list(tri.faces))
        return float(tri.calc_volume(signed=True))
    finally:
        tri.free()


def _geom_triangle_arrays(bm):
    import bmesh
    tri = bm.copy()
    try:
        if tri.faces:
            bmesh.ops.triangulate(tri, faces=list(tri.faces))
        tri.verts.ensure_lookup_table()
        tri.faces.ensure_lookup_table()
        vertices = [[float(coord) for coord in vert.co] for vert in tri.verts]
        faces = []
        for face in tri.faces:
            if len(face.verts) == 3:
                faces.append([vert.index for vert in face.verts])
        return vertices, faces
    finally:
        tri.free()


def _geom_boundary_loops(bm):
    bm.edges.ensure_lookup_table()
    remaining = {edge for edge in bm.edges if edge.is_boundary}
    loops = []
    while remaining:
        edge = remaining.pop()
        loop = [edge]
        start = edge.verts[0]
        vert = edge.verts[1]
        seen = {edge}
        ok = True
        while vert != start:
            nxt = [item for item in vert.link_edges if item.is_boundary and item not in seen]
            if len(nxt) != 1:
                ok = False
                break
            edge = nxt[0]
            seen.add(edge)
            remaining.discard(edge)
            loop.append(edge)
            vert = edge.other_vert(vert)
            if len(loop) > 100000:
                ok = False
                break
        if ok and vert == start and loop:
            loops.append(loop)
    return loops


def _geom_shells(bm):
    bm.faces.ensure_lookup_table()
    seen = set()
    shells = 0
    for face in bm.faces:
        if face.index in seen:
            continue
        shells += 1
        stack = [face]
        seen.add(face.index)
        while stack:
            current = stack.pop()
            for edge in current.edges:
                for other in edge.link_faces:
                    if other.index not in seen:
                        seen.add(other.index)
                        stack.append(other)
    return shells


def _geom_analyze(bm, keep_thickness=False):
    """World-space mesh metrics. Counts are exact; thickness is an estimate."""
    import bmesh
    from mathutils.bvhtree import BVHTree

    notes = []
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    points = [[float(coord) for coord in vert.co] for vert in bm.verts]
    if points:
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        zs = [point[2] for point in points]
        low = [min(xs), min(ys), min(zs)]
        high = [max(xs), max(ys), max(zs)]
    else:
        low = [0.0, 0.0, 0.0]
        high = [0.0, 0.0, 0.0]
    non_manifold = boundary = wire = degenerate = 0
    for edge in bm.edges:
        if edge.is_boundary:
            boundary += 1
        elif edge.is_wire or not edge.is_manifold:
            non_manifold += 1
            if edge.is_wire:
                wire += 1
    for face in bm.faces:
        if face.calc_area() <= 1e-16:
            degenerate += 1
            continue
        if any((edge.verts[0].co - edge.verts[1].co).length <= 1e-12 for edge in face.edges):
            degenerate += 1
    inconsistent = 0
    for edge in bm.edges:
        loops = edge.link_loops
        if len(loops) == 2 and loops[0].vert == loops[1].vert:
            inconsistent += 1
    signed = _geom_volume(bm) if bm.faces else 0.0
    winding_consistent = inconsistent == 0
    outward = bool(winding_consistent and boundary == 0 and bm.faces and signed >= -1e-15)
    shells = _geom_shells(bm)
    manifold = bool(bm.faces) and non_manifold == 0 and boundary == 0 and wire == 0
    self_intersections = 0
    self_skipped = False
    min_thickness = None
    thickness_samples = []
    thickness_values = None
    sampled = False
    tri = bm.copy()
    try:
        if tri.faces:
            bmesh.ops.triangulate(tri, faces=list(tri.faces))
        tri.faces.ensure_lookup_table()
        tri.verts.ensure_lookup_table()
        face_count = len(tri.faces)
        if face_count == 0:
            notes.append("Mesh has no faces.")
        elif face_count > _GEOM_SELF_CAP:
            self_intersections = None
            self_skipped = True
            notes.append(
                f"Self-intersection test skipped at {face_count} triangles (limit {_GEOM_SELF_CAP})."
            )
        else:
            tree = BVHTree.FromBMesh(tri, epsilon=0.0)
            ids = [frozenset(vert.index for vert in face.verts) for face in tri.faces]
            for i, j in tree.overlap(tree):
                if i >= j:
                    continue
                if ids[i] & ids[j]:
                    continue
                self_intersections += 1
        if tri.faces:
            tree = BVHTree.FromBMesh(tri, epsilon=0.0)
            faces = list(tri.faces)
            if len(faces) > _GEOM_THICK_CAP:
                step = max(1, math.ceil(len(faces) / _GEOM_THICK_CAP))
                faces = faces[::step][:_GEOM_THICK_CAP]
                sampled = True
                notes.append(
                    "Minimum wall thickness is estimated from a deterministic stride of face centers."
                )
            thicknesses = []
            for face in faces:
                normal = face.normal
                if normal.length < 1e-12:
                    continue
                origin = face.calc_center_median() - normal * 1e-6
                _location, _normal, _index, dist = tree.ray_cast(origin, -normal)
                if dist is None or dist <= 1e-5:
                    continue
                thicknesses.append((float(dist), int(face.index)))
            if thicknesses:
                thicknesses.sort()
                min_thickness = thicknesses[0][0]
                thickness_samples = [
                    {"face_index": index, "thickness": dist} for dist, index in thicknesses[:50]
                ]
                if keep_thickness:
                    thickness_values = [dist for dist, _index in thicknesses]
                else:
                    thickness_values = None
    finally:
        tri.free()
    if not outward and boundary:
        notes.append("Outward normals are not defined on an open mesh; the flag is false.")
    elif not winding_consistent:
        notes.append("Adjacent faces disagree on winding.")
    elif bm.faces and signed < -1e-15 and boundary == 0:
        notes.append("Signed volume is negative, so normals point inward.")
    return {
        "world_bounding_box": {"min": low, "max": high},
        "oriented_bounding_box": _geom_obb(points),
        "dimensions": {"x": high[0] - low[0], "y": high[1] - low[1], "z": high[2] - low[2]},
        "volume": abs(signed),
        "signed_volume": signed,
        "shells": shells,
        "non_manifold_edges": non_manifold,
        "boundary_edges": boundary,
        "wire_edges": wire,
        "degenerate_faces": degenerate,
        "self_intersections": self_intersections,
        "self_intersections_skipped": self_skipped,
        "outward_normals_consistent": outward,
        "winding_consistent": winding_consistent,
        "min_wall_thickness": min_thickness,
        "thickness_samples": thickness_samples,
        "thickness_values": thickness_values if keep_thickness else None,
        "thickness_sampled": sampled,
        "manifold": manifold,
        "vertex_count": len(bm.verts),
        "face_count": len(bm.faces),
        "notes": notes,
        "full_precision": True,
        "coordinate_space": "world",
        "face_index_space": "evaluated_triangles",
    }


def _geom_inspect(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scale = float(bpy.context.scene.unit_settings.scale_length or 1.0)
    bm = _geom_world_bmesh(obj, depsgraph)
    if bm is None:
        return {"object": obj.name, "error": f"{obj.name} has no mesh data", "source_type": obj.type}
    try:
        report = _geom_analyze(bm)
    finally:
        bm.free()
    origin = obj.matrix_world.translation
    report.update({
        "object": obj.name,
        "source_type": obj.type,
        "location": [float(origin.x), float(origin.y), float(origin.z)],
        "unit_scale_meters_per_blender_unit": scale,
        "units": "blender_units",
        "evaluated": True,
    })
    report.pop("thickness_values", None)
    return report


def _geom_delete_object(obj):
    if obj is None:
        return
    data = getattr(obj, "data", None)
    obj_type = obj.type
    try:
        bpy.data.objects.remove(obj, do_unlink=True)
    except Exception:
        return
    if data is None or getattr(data, "users", 1) > 0:
        return
    banks = {
        "MESH": bpy.data.meshes,
        "CURVE": bpy.data.curves,
        "SURFACE": bpy.data.curves,
        "FONT": bpy.data.curves,
        "META": bpy.data.metaballs,
        "LIGHT": bpy.data.lights,
        "CAMERA": bpy.data.cameras,
        "ARMATURE": bpy.data.armatures,
        "SPEAKER": bpy.data.speakers,
        "LATTICE": bpy.data.lattices,
    }
    bank = banks.get(obj_type)
    if bank is not None:
        try:
            bank.remove(data)
        except Exception:
            pass


def _geom_object_from_bmesh(bm, name):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _geom_apply_modifier(obj, modifier_name):
    context = bpy.context
    view_layer = context.view_layer
    previous_active = view_layer.objects.active
    previous_selected = list(context.selected_objects)
    try:
        if getattr(obj, "mode", "OBJECT") != "OBJECT" or context.mode != "OBJECT":
            try:
                if hasattr(context, "temp_override"):
                    with context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
                        bpy.ops.object.mode_set(mode="OBJECT")
                else:
                    bpy.ops.object.mode_set(mode="OBJECT")
            except Exception as exc:
                return f"Could not leave edit mode ({exc})"
        for other in previous_selected:
            try:
                other.select_set(False)
            except Exception:
                pass
        obj.select_set(True)
        view_layer.objects.active = obj
        kwargs = {
            "object": obj,
            "active_object": obj,
            "selected_objects": [obj],
            "selected_editable_objects": [obj],
        }
        if hasattr(context, "temp_override"):
            with context.temp_override(**kwargs):
                result = bpy.ops.object.modifier_apply(modifier=modifier_name)
        else:
            result = bpy.ops.object.modifier_apply(kwargs, modifier=modifier_name)
        if "FINISHED" not in set(result):
            return f"modifier_apply returned {result}"
        return None
    except Exception as exc:
        return str(exc)
    finally:
        try:
            view_layer.objects.active = previous_active
        except Exception:
            pass
        for other in previous_selected:
            try:
                other.select_set(True)
            except Exception:
                pass


def _geom_solver(requested=None):
    prop = bpy.types.BooleanModifier.bl_rna.properties.get("solver")
    if prop is None:
        return None
    available = [item.identifier for item in prop.enum_items]
    order = []
    if requested:
        order.append(str(requested).upper())
    order.extend(["MANIFOLD", "EXACT", "FLOAT", "FAST"])
    for name in order:
        if name in available:
            return name
    return available[0] if available else None


def _geom_boolean_once(bm_target, bm_tool, operation, solver):
    target = tool = None
    try:
        target = _geom_object_from_bmesh(bm_target, ".mcp_tmp_target")
        tool = _geom_object_from_bmesh(bm_tool, ".mcp_tmp_tool")
        modifier = target.modifiers.new("MCP_CSG", "BOOLEAN")
        modifier.operation = operation
        modifier.object = tool
        if solver and hasattr(modifier, "solver"):
            try:
                modifier.solver = solver
            except Exception as exc:
                return None, f"Boolean solver {solver} was rejected ({exc})"
        error = _geom_apply_modifier(target, modifier.name)
        if error:
            return None, error
        import bmesh
        result = bmesh.new()
        result.from_mesh(target.data)
        result.normal_update()
        return result, None
    except Exception as exc:
        return None, str(exc)
    finally:
        _geom_delete_object(target)
        _geom_delete_object(tool)


def _geom_boolean(bm_target, bm_tool, operation):
    first = _geom_solver()
    attempts = []
    if first:
        attempts.append(first)
    exact = _geom_solver("EXACT")
    if exact and exact not in attempts:
        attempts.append(exact)
    if not attempts:
        attempts.append(None)
    last_error = "boolean failed"
    for index, solver in enumerate(attempts):
        result, error = _geom_boolean_once(bm_target, bm_tool, operation, solver)
        if error is None and result is not None:
            return result, solver or "DEFAULT", None, index > 0
        last_error = error or last_error
        if result is not None:
            result.free()
    return None, attempts[-1] if attempts else None, last_error, True


def _geom_watertight(bm):
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    if not bm.faces:
        return False, "mesh has no faces"
    non_manifold = 0
    boundary = 0
    for edge in bm.edges:
        if edge.is_boundary:
            boundary += 1
        elif not edge.is_manifold:
            non_manifold += 1
    if non_manifold:
        return False, f"{non_manifold} non-manifold edges"
    if boundary:
        return False, f"{boundary} boundary edges (not watertight)"
    return True, None


def _geom_directional_gap(a_coords, b_coords):
    gap = {}
    for index, axis in enumerate("xyz"):
        a0 = min(point[index] for point in a_coords)
        a1 = max(point[index] for point in a_coords)
        b0 = min(point[index] for point in b_coords)
        b1 = max(point[index] for point in b_coords)
        gap[axis] = max(a0, b0) - min(a1, b1)
    return gap


def _geom_as_triangles(bm):
    """BVHTree.FromBMesh only sees triangles. Return a triangulated copy."""
    import bmesh
    tri = bm.copy()
    if tri.faces:
        bmesh.ops.triangulate(tri, faces=list(tri.faces))
    tri.verts.ensure_lookup_table()
    tri.edges.ensure_lookup_table()
    tri.faces.ensure_lookup_table()
    tri.normal_update()
    return tri


def _geom_fit_bmeshes(name_a, name_b, bm_a, bm_b, contact_tol):
    from mathutils.bvhtree import BVHTree

    base = {"a": name_a, "b": name_b, "contact_tol": float(contact_tol), "engine": "bmesh_bvh", "notes": []}
    if bm_a is None or bm_b is None:
        missing = name_a if bm_a is None else name_b
        base["error"] = f"Object not found or has no mesh: {missing}"
        return base
    if not bm_a.verts or not bm_b.verts:
        base["error"] = "One of the meshes has no vertices"
        return base
    coords_a = [[float(c) for c in vert.co] for vert in bm_a.verts]
    coords_b = [[float(c) for c in vert.co] for vert in bm_b.verts]
    gap = _geom_directional_gap(coords_a, coords_b)
    separated = any(value > 1e-12 for value in gap.values())
    overlap = 0.0 if separated else None
    solver = None
    if not separated:
        result, solver, error, fell_back = _geom_boolean(bm_a, bm_b, "INTERSECT")
        if error or result is None:
            base["notes"].append(f"Boolean overlap failed ({error}). overlap_volume is null.")
        else:
            try:
                overlap = 0.0 if not result.faces else abs(_geom_volume(result))
            finally:
                result.free()
            if fell_back:
                base["notes"].append(f"Boolean overlap used solver {solver} after MANIFOLD was unavailable or failed.")
            base["engine"] = f"bmesh_bvh+boolean_{solver or 'DEFAULT'}"
    outward_a = _geom_analyze_outward(bm_a)
    outward_b = _geom_analyze_outward(bm_b)

    def _distances(source, target_bmesh, outward):
        tree = BVHTree.FromBMesh(target_bmesh, epsilon=0.0)
        outside = []
        inside = []
        verts = list(source.verts)
        faces = list(source.faces)
        if len(verts) > 20000:
            step = max(1, math.ceil(len(verts) / 20000))
            verts = verts[::step][:20000]
            base["notes"].append("Surface distance used a deterministic vertex sample.")
        samples = [(vert.co, False) for vert in verts]
        if len(faces) <= 20000:
            samples.extend((face.calc_center_median(), True) for face in faces)
        for co, _center in samples:
            location, normal, _index, dist = tree.find_nearest(co)
            if location is None or dist is None:
                continue
            delta = co - location
            is_inside = bool(outward and normal is not None and delta.dot(normal) < -1e-8)
            if is_inside:
                inside.append(float(dist))
            else:
                outside.append(float(dist))
        area = 0.0
        face_list = list(source.faces)
        truncated = False
        if len(face_list) > 50000:
            step = max(1, math.ceil(len(face_list) / 50000))
            face_list = face_list[::step][:50000]
            truncated = True
        for face in face_list:
            _location, _normal, _index, dist = tree.find_nearest(face.calc_center_median())
            if dist is not None and dist <= contact_tol:
                area += float(face.calc_area())
        return outside, inside, area, truncated

    tri_a = _geom_as_triangles(bm_a)
    tri_b = _geom_as_triangles(bm_b)
    try:
        out_ab, in_ab, area_ab, truncated = _distances(tri_a, tri_b, outward_b)
        out_ba, in_ba, _area_ba, _truncated_b = _distances(tri_b, tri_a, outward_a)
    finally:
        tri_a.free()
        tri_b.free()
    outside = out_ab + out_ba
    inside = in_ab + in_ba
    base.update({
        "directional_gap": gap,
        "overlap_volume": overlap,
        "nearest_distance": min(outside) if outside else None,
        "max_penetration": max(inside) if inside else None,
        "contact_area": area_ab,
        "contact_area_sampled": truncated,
        "volume_a": abs(_geom_volume(bm_a)) if bm_a.faces else 0.0,
        "volume_b": abs(_geom_volume(bm_b)) if bm_b.faces else 0.0,
        "boolean_solver": solver,
    })
    return base


def _geom_analyze_outward(bm):
    inconsistent = 0
    boundary = 0
    for edge in bm.edges:
        if edge.is_boundary:
            boundary += 1
        loops = edge.link_loops
        if len(loops) == 2 and loops[0].vert == loops[1].vert:
            inconsistent += 1
    if inconsistent or boundary or not bm.faces:
        return False
    return _geom_volume(bm) >= -1e-15


def _geom_clear_modifiers(obj):
    names = [modifier.name for modifier in obj.modifiers]
    if hasattr(obj.modifiers, "clear"):
        obj.modifiers.clear()
    else:
        while obj.modifiers:
            obj.modifiers.remove(obj.modifiers[-1])
    return names


def _geom_copy_modifiers(src, dst):
    _geom_clear_modifiers(dst)
    for src_mod in src.modifiers:
        dst_mod = dst.modifiers.new(src_mod.name, src_mod.type)
        for prop in src_mod.bl_rna.properties:
            ident = prop.identifier
            if ident in {"rna_type", "name", "type"} or prop.is_readonly:
                continue
            if prop.type == "COLLECTION":
                continue
            try:
                setattr(dst_mod, ident, getattr(src_mod, ident))
            except Exception:
                pass


def _geom_capture_visibility(obj):
    """The live object's visibility, captured before the snapshot is hidden."""
    try:
        hidden = bool(obj.hide_get())
    except Exception:
        hidden = bool(getattr(obj, "hide_viewport", False))
    return {
        "hide_viewport": bool(getattr(obj, "hide_viewport", False)),
        "hide_render": bool(getattr(obj, "hide_render", False)),
        "hide_get": hidden,
        "display_type": str(getattr(obj, "display_type", "TEXTURED") or "TEXTURED"),
    }


def _geom_apply_visibility(obj, dup):
    """Write the snapshotted visibility back. The duplicate itself stays hidden."""
    if "mcp_hide_viewport" not in dup.keys():
        # A snapshot from before visibility was stored was forced hidden.
        # Copying its flags would hide the restored object, so leave it.
        return
    try:
        obj.hide_viewport = bool(dup["mcp_hide_viewport"])
    except Exception:
        pass
    try:
        obj.hide_render = bool(dup["mcp_hide_render"])
    except Exception:
        pass
    display = str(dup.get("mcp_display_type") or "")
    if display:
        try:
            obj.display_type = display
        except Exception:
            pass
    try:
        obj.hide_set(bool(dup["mcp_hide_get"]))
    except Exception:
        pass


def _geom_duplicate(obj, tag):
    visibility = _geom_capture_visibility(obj)
    dup = obj.copy()
    if obj.data:
        try:
            dup.data = obj.data.copy()
        except Exception:
            pass
    digest = hashlib.sha1(f"{tag}\0{obj.name}".encode("utf-8")).hexdigest()[:12]
    dup.name = f".mcp_ckpt_{digest}"
    dup["mcp_parent"] = obj.parent.name if obj.parent else ""
    dup["mcp_matrix"] = [float(value) for row in obj.matrix_world for value in row]
    dup["mcp_hide_viewport"] = visibility["hide_viewport"]
    dup["mcp_hide_render"] = visibility["hide_render"]
    dup["mcp_hide_get"] = visibility["hide_get"]
    dup["mcp_display_type"] = visibility["display_type"]
    dup.hide_viewport = True
    dup.hide_render = True
    try:
        dup.hide_set(True)
    except Exception:
        pass
    return dup


def _geom_matrix_from_dup(dup):
    flat = [float(value) for value in dup["mcp_matrix"]]
    return mathutils.Matrix((flat[0:4], flat[4:8], flat[8:12], flat[12:16]))


def _geom_restore_inplace(obj, dup):
    if dup.type == "MESH" and dup.data and obj.type == "MESH":
        new_mesh = dup.data.copy()
        old = obj.data
        obj.data = new_mesh
        if old is not None and old.users == 0:
            bpy.data.meshes.remove(old)
    _geom_copy_modifiers(dup, obj)
    _geom_apply_visibility(obj, dup)


def _geom_relink(dup, name):
    new = dup.copy()
    if dup.data:
        try:
            new.data = dup.data.copy()
        except Exception:
            pass
    new.name = name
    bpy.context.scene.collection.objects.link(new)
    return new


def _geom_apply_matrix(obj, dup):
    parent_name = str(dup.get("mcp_parent") or "")
    obj.parent = bpy.data.objects.get(parent_name) if parent_name else None
    try:
        obj.matrix_world = _geom_matrix_from_dup(dup)
    except Exception:
        pass


def _geom_checkpoint(server, name):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 64 or any(ch in name for ch in "/\\"):
        return {"ok": False, "error": "checkpoint name must be 1-64 characters without slashes"}
    name = name.strip()
    _geom_free_checkpoint(server, name)
    dups = {}
    known = []
    for obj in list(bpy.context.scene.objects):
        if _geom_skip(obj.name):
            continue
        dup = _geom_duplicate(obj, name)
        dups[obj.name] = dup.name
        known.append(obj.name)
    server._checkpoints[name] = {"dups": dups, "names": known}
    return {
        "ok": True,
        "name": name,
        "objects": len(known),
        "checkpoints": sorted(server._checkpoints),
        "note": "Hidden .mcp_ckpt_ datablocks hold the snapshot until this name is overwritten.",
    }


def _geom_free_checkpoint(server, name):
    record = server._checkpoints.pop(name, None)
    if not record:
        return
    for dup_name in record.get("dups", {}).values():
        _geom_delete_object(bpy.data.objects.get(dup_name))


def _geom_restore(server, name):
    if not isinstance(name, str) or name not in server._checkpoints:
        return {
            "ok": False,
            "scene_modified": False,
            "error": f"No checkpoint named {name!r}",
            "checkpoints": sorted(server._checkpoints),
        }
    record = server._checkpoints[name]
    known = set(record["names"])
    removed = []
    for obj in list(bpy.context.scene.objects):
        if obj.name.startswith(".mcp_ckpt_"):
            continue
        if obj.name.startswith(".mcp_tmp_") or obj.name not in known:
            removed.append(obj.name)
            _geom_delete_object(obj)
    restored = []
    missing_dups = []
    live = {}
    for orig, dup_name in record["dups"].items():
        dup = bpy.data.objects.get(dup_name)
        if dup is None:
            missing_dups.append(orig)
            continue
        obj = bpy.data.objects.get(orig)
        if obj is None:
            obj = _geom_relink(dup, orig)
            _geom_apply_visibility(obj, dup)
        else:
            _geom_restore_inplace(obj, dup)
        live[orig] = (obj, dup)
        restored.append(orig)
    for orig, (obj, dup) in live.items():
        _geom_apply_matrix(obj, dup)
    return {
        "ok": not missing_dups,
        "name": name,
        "scene_modified": True,
        "restored": restored,
        "removed": removed,
        "missing_duplicates": missing_dups,
        "checkpoints": sorted(server._checkpoints),
    }


def _geom_parse_ops(ops):
    if not isinstance(ops, list) or not ops:
        return None, "ops must be a non-empty list"
    parsed = []
    for index, op in enumerate(ops):
        if not isinstance(op, dict):
            return None, f"ops[{index}] must be an object"
        operation = _GEOM_OPS.get(str(op.get("operation", "")).strip().upper())
        target = op.get("target") or op.get("object")
        tool = op.get("tool") or op.get("operand")
        if operation is None:
            return None, f"ops[{index}].operation must be UNION, DIFFERENCE, or INTERSECT"
        if not isinstance(target, str) or not isinstance(tool, str):
            return None, f"ops[{index}] needs target and tool object names"
        if target == tool:
            return None, f"ops[{index}] uses {target!r} as both target and tool"
        parsed.append({
            "index": index,
            "operation": operation,
            "target": target,
            "tool": tool,
            "delete_tool": bool(op.get("delete_tool", False)),
        })
    return parsed, None


def _geom_csg(ops):
    parsed, error = _geom_parse_ops(ops)
    if error:
        return {"ok": False, "scene_modified": False, "rolled_back": False, "error": error}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    cache = {}
    created = []
    solvers = []
    try:
        def mesh_of(name):
            if name in cache:
                return cache[name], None
            obj = bpy.data.objects.get(name)
            if obj is None:
                return None, f"Object not found: {name}"
            if obj.type != "MESH":
                return None, f"{name} is a {obj.type}, not a mesh. Convert it before a boolean."
            bm = _geom_world_bmesh(obj, depsgraph)
            if bm is None:
                return None, f"{name} has no mesh data"
            cache[name] = bm
            created.append(name)
            return bm, None

        reports = []
        for op in parsed:
            target_bm, target_error = mesh_of(op["target"])
            tool_bm, tool_error = mesh_of(op["tool"])
            if target_error or tool_error:
                return {
                    "ok": False,
                    "scene_modified": False,
                    "rolled_back": True,
                    "error": target_error or tool_error,
                    "failed_index": op["index"],
                    "operations": reports,
                }
            ok, reason = _geom_watertight(target_bm)
            if not ok:
                return _geom_csg_abort(op, f"target {op['target']} is not manifold: {reason}", reports)
            ok, reason = _geom_watertight(tool_bm)
            if not ok:
                return _geom_csg_abort(op, f"tool {op['tool']} is not manifold: {reason}", reports)
            result, solver, boolean_error, fell_back = _geom_boolean(target_bm, tool_bm, op["operation"])
            if boolean_error or result is None:
                if result is not None:
                    result.free()
                return _geom_csg_abort(op, f"boolean failed: {boolean_error}", reports)
            ok, reason = _geom_watertight(result)
            if not ok:
                result.free()
                return _geom_csg_abort(op, f"boolean result is not manifold: {reason}", reports)
            cache[op["target"]].free()
            cache[op["target"]] = result
            solvers.append(solver)
            reports.append({
                "index": op["index"],
                "operation": op["operation"],
                "target": op["target"],
                "tool": op["tool"],
                "ok": True,
                "solver": solver,
                "solver_fallback": bool(fell_back),
            })
        targets = []
        for op in parsed:
            if op["target"] not in targets:
                targets.append(op["target"])
        backups = {}
        written = []
        try:
            for name in targets:
                obj = bpy.data.objects.get(name)
                backups[name] = _geom_duplicate(obj, f"csg-{name}")
            for name in targets:
                obj = bpy.data.objects.get(name)
                local = cache[name].copy()
                try:
                    local.transform(obj.matrix_world.inverted())
                    new_mesh = bpy.data.meshes.new(obj.data.name if obj.data else name)
                    if obj.data:
                        for material in obj.data.materials:
                            new_mesh.materials.append(material)
                    local.to_mesh(new_mesh)
                finally:
                    local.free()
                old = obj.data
                obj.data = new_mesh
                if old is not None and old.users == 0 and obj.type == "MESH":
                    bpy.data.meshes.remove(old)
                baked = _geom_clear_modifiers(obj)
                written.append({"object": name, "baked_modifiers": baked})
        except Exception as exc:
            for name, dup in backups.items():
                obj = bpy.data.objects.get(name)
                if obj is not None and dup is not None:
                    _geom_restore_inplace(obj, dup)
                    _geom_apply_matrix(obj, dup)
            for dup in backups.values():
                _geom_delete_object(dup)
            return {
                "ok": False,
                "scene_modified": False,
                "rolled_back": True,
                "error": f"commit failed and was rolled back: {exc}",
                "operations": reports,
            }
        for dup in backups.values():
            _geom_delete_object(dup)
        deleted = []
        target_set = set(targets)
        for op in parsed:
            if op["delete_tool"] and op["tool"] not in target_set:
                tool = bpy.data.objects.get(op["tool"])
                if tool is not None:
                    deleted.append(op["tool"])
                    _geom_delete_object(tool)
        return {
            "ok": True,
            "scene_modified": True,
            "rolled_back": False,
            "solver": solvers[-1] if solvers else None,
            "operations": reports,
            "written": written,
            "deleted_tools": deleted,
            "note": "Modifiers on written targets were baked into the boolean result.",
        }
    finally:
        for bm in cache.values():
            try:
                bm.free()
            except Exception:
                pass


def _geom_csg_abort(op, message, reports):
    reports.append({
        "index": op["index"],
        "operation": op["operation"],
        "target": op["target"],
        "tool": op["tool"],
        "ok": False,
        "error": message,
    })
    return {
        "ok": False,
        "scene_modified": False,
        "rolled_back": True,
        "error": message,
        "failed_index": op["index"],
        "operations": reports,
    }


def _geom_box_volume(bm):
    points = [vert.co for vert in bm.verts]
    if not points:
        return [0.0, 0.0, 0.0], 0.0
    low = [min(point[i] for point in points) for i in range(3)]
    high = [max(point[i] for point in points) for i in range(3)]
    dims = [high[i] - low[i] for i in range(3)]
    volume = abs(_geom_volume(bm)) if bm.faces else 0.0
    return dims, volume


def _geom_exceeds(before, after, rel, abs_tol):
    return abs(after - before) > max(abs_tol, rel * max(abs(before), abs(after), abs_tol))


def _geom_repair(obj, weld_distance, max_hole_edges, tolerance, absolute_tolerance):
    import bmesh
    if obj.type != "MESH" or obj.data is None:
        return {"ok": False, "accepted": False, "applied": False, "error": "repair_mesh edits mesh objects only"}
    try:
        tolerance = float(tolerance)
        absolute_tolerance = float(absolute_tolerance)
        weld_distance = float(weld_distance)
        max_hole_edges = int(max_hole_edges)
    except (TypeError, ValueError):
        return {"ok": False, "accepted": False, "applied": False, "error": "repair tolerances must be numbers"}
    if tolerance < 0 or absolute_tolerance < 0 or weld_distance < 0:
        return {"ok": False, "accepted": False, "applied": False, "error": "tolerances and weld_distance must be >= 0"}
    max_hole_edges = max(0, min(max_hole_edges, _GEOM_HOLE_CAP))
    before_bm = bmesh.new()
    before_bm.from_mesh(obj.data)
    before_bm.transform(obj.matrix_world.copy())
    before_bm.normal_update()
    try:
        dims_before, volume_before = _geom_box_volume(before_bm)
    finally:
        before_bm.free()
    diagonal = math.sqrt(sum(value * value for value in dims_before))
    max_weld = max(absolute_tolerance, tolerance * max(diagonal, absolute_tolerance))
    if weld_distance > max_weld:
        return {
            "ok": True,
            "accepted": False,
            "applied": False,
            "rolled_back": True,
            "remesh": False,
            "error": (
                f"weld_distance {weld_distance} exceeds the repair tolerance band ({max_weld}). "
                "Refusing the weld so it cannot collapse the part."
            ),
            "dimensions_before": dims_before,
            "volume_before": volume_before,
        }
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    try:
        bm.transform(obj.matrix_world.copy())
        bm.normal_update()
        if weld_distance > 0 and bm.verts:
            bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=weld_distance)
        filled = 0
        if max_hole_edges >= 3:
            for loop in _geom_boundary_loops(bm):
                if len(loop) <= max_hole_edges:
                    try:
                        bmesh.ops.holes_fill(bm, edges=loop, sides=0)
                        filled += 1
                    except Exception:
                        pass
        if bm.faces:
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.normal_update()
        dims_after, volume_after = _geom_box_volume(bm)
        dim_shift = any(
            _geom_exceeds(before, after, tolerance, absolute_tolerance)
            for before, after in zip(dims_before, dims_after)
        )
        vol_shift = _geom_exceeds(volume_before, volume_after, tolerance, max(absolute_tolerance ** 3, 1e-18))
        report = {
            "ok": True,
            "object": obj.name,
            "remesh": False,
            "operations": ["weld", "recalc_outward_normals", "fill_small_holes"],
            "weld_distance": weld_distance,
            "max_hole_edges": max_hole_edges,
            "holes_filled": filled,
            "tolerance": tolerance,
            "absolute_tolerance": absolute_tolerance,
            "dimensions_before": dims_before,
            "dimensions_after": dims_after,
            "volume_before": volume_before,
            "volume_after": volume_after,
        }
        if dim_shift or vol_shift:
            report.update({
                "accepted": False,
                "applied": False,
                "rolled_back": True,
                "error": "Repair would move bounding-box dimensions or volume beyond tolerance. Mesh left unchanged.",
            })
            return report
        try:
            bm.transform(obj.matrix_world.inverted())
        except Exception as exc:
            report.update({
                "accepted": False,
                "applied": False,
                "rolled_back": True,
                "error": f"Could not convert the repair back to local space ({exc}). Mesh left unchanged.",
            })
            return report
        new_mesh = bpy.data.meshes.new(obj.data.name)
        for material in obj.data.materials:
            new_mesh.materials.append(material)
        bm.to_mesh(new_mesh)
        new_mesh.update()
        old = obj.data
        obj.data = new_mesh
        if old.users == 0:
            bpy.data.meshes.remove(old)
        report.update({"accepted": True, "applied": True, "rolled_back": False})
        return report
    except Exception as exc:
        return {
            "ok": False,
            "accepted": False,
            "applied": False,
            "rolled_back": True,
            "remesh": False,
            "error": f"Repair failed before writing ({exc}). Mesh left unchanged.",
        }
    finally:
        bm.free()


def _geom_mul(matrix, vector):
    return [
        matrix[0][0] * vector[0] + matrix[0][1] * vector[1] + matrix[0][2] * vector[2],
        matrix[1][0] * vector[0] + matrix[1][1] * vector[1] + matrix[1][2] * vector[2],
        matrix[2][0] * vector[0] + matrix[2][1] * vector[1] + matrix[2][2] * vector[2],
    ]


def _geom_rotations():
    mats = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((-1.0, 1.0), repeat=3):
            matrix = [[0.0, 0.0, 0.0] for _ in range(3)]
            for row, src in enumerate(perm):
                matrix[row][src] = signs[row]
            det = (
                matrix[0][0] * (matrix[1][1] * matrix[2][2] - matrix[1][2] * matrix[2][1])
                - matrix[0][1] * (matrix[1][0] * matrix[2][2] - matrix[1][2] * matrix[2][0])
                + matrix[0][2] * (matrix[1][0] * matrix[2][1] - matrix[1][1] * matrix[2][0])
            )
            if det > 0:
                mats.append(matrix)
    mats.sort(key=lambda matrix: tuple(value for row in matrix for value in row))
    return mats


def _geom_overhang_angle(normal):
    horizontal = math.hypot(normal[0], normal[1])
    downward = max(-normal[2], 0.0)
    if horizontal == 0.0 and downward == 0.0:
        return 0.0
    return math.degrees(math.atan2(downward, horizontal))


def _geom_printability(obj, process, orientation, bed_mm, min_wall_mm, overhang_deg):
    import bmesh
    key = str(process or "fdm").strip().lower()
    profile = _GEOM_PROCESSES.get(key)
    if profile is None:
        return {"error": f"Unknown process {process!r}. Use fdm, sla, or sls."}
    try:
        overhang_deg = float(overhang_deg)
    except (TypeError, ValueError):
        return {"error": "overhang_deg must be a number"}
    if bed_mm is None:
        bed = list(profile["bed_mm"])
    else:
        if not isinstance(bed_mm, (list, tuple)) or len(bed_mm) != 3:
            return {"error": "bed_mm must be three millimetre lengths"}
        try:
            bed = [float(value) for value in bed_mm]
        except (TypeError, ValueError):
            return {"error": "bed_mm must be three numbers"}
        if any(value <= 0 for value in bed):
            return {"error": "bed_mm values must be positive"}
    wall = profile["min_wall_mm"] if min_wall_mm is None else float(min_wall_mm)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    bm = _geom_world_bmesh(obj, depsgraph)
    if bm is None:
        return {"object": obj.name, "error": f"{obj.name} has no mesh data"}
    tri = None
    try:
        analysis = _geom_analyze(bm, keep_thickness=True)
        tri = bm.copy()
        if tri.faces:
            bmesh.ops.triangulate(tri, faces=list(tri.faces))
        tri.faces.ensure_lookup_table()
        polygons = []
        for face in tri.faces:
            polygons.append({
                "index": int(face.index),
                "area": float(face.calc_area()),
                "normal": [float(face.normal.x), float(face.normal.y), float(face.normal.z)],
                "verts": [[float(coord) for coord in vert.co] for vert in face.verts],
            })
    finally:
        bm.free()
        if tri is not None:
            tri.free()
    try:
        mode, matrix, orient_note = _geom_orientation(orientation, polygons)
    except ValueError as exc:
        return {"object": obj.name, "error": str(exc)}
    transformed = []
    for poly in polygons:
        transformed.append({
            "index": poly["index"],
            "area": poly["area"],
            "normal": _geom_mul(matrix, poly["normal"]),
            "verts": [_geom_mul(matrix, vert) for vert in poly["verts"]],
        })
    all_verts = [vert for poly in transformed for vert in poly["verts"]]
    if not all_verts:
        return {"object": obj.name, "error": "Mesh has no vertices"}
    zmin = min(vert[2] for vert in all_verts)
    scale = float(bpy.context.scene.unit_settings.scale_length or 1.0)
    mm_per_unit = scale * 1000.0
    bed_eps = 0.05 / mm_per_unit if mm_per_unit else 0.0
    overhang_area = 0.0
    total_area = 0.0
    worst = []
    bed_area = 0.0
    for poly in transformed:
        total_area += poly["area"]
        angle = _geom_overhang_angle(poly["normal"])
        if angle > overhang_deg:
            overhang_area += poly["area"]
            worst.append((poly["area"], poly["index"], angle))
        center_z = sum(vert[2] for vert in poly["verts"]) / len(poly["verts"])
        if center_z - zmin <= bed_eps and poly["normal"][2] < -0.5:
            bed_area += poly["area"]
    worst.sort(key=lambda item: (-item[0], item[1]))
    xs = [vert[0] for vert in all_verts]
    ys = [vert[1] for vert in all_verts]
    zs = [vert[2] for vert in all_verts]
    size_bu = [max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)]
    size_mm = [value * mm_per_unit for value in size_bu]
    fit0 = all(size_mm[i] <= bed[i] + 1e-4 for i in range(3))
    fit90 = size_mm[1] <= bed[0] + 1e-4 and size_mm[0] <= bed[1] + 1e-4 and size_mm[2] <= bed[2] + 1e-4
    if fit0:
        yaw, fits, used = 0, True, size_mm
    elif fit90:
        yaw, fits, used = 90, True, [size_mm[1], size_mm[0], size_mm[2]]
    else:
        yaw, fits, used = None, False, size_mm
    thin = []
    thin_count = 0
    for sample in analysis.get("thickness_samples") or []:
        thickness_mm = sample["thickness"] * mm_per_unit
        if thickness_mm < wall and len(thin) < 50:
            thin.append({"face_index": sample["face_index"], "thickness_mm": thickness_mm})
    for thickness in analysis.pop("thickness_values", None) or []:
        if thickness * mm_per_unit < wall:
            thin_count += 1
    warnings = []
    if not analysis["manifold"]:
        warnings.append("not manifold")
    if analysis["shells"] != 1:
        warnings.append(f"{analysis['shells']} connected shells")
    if thin_count:
        warnings.append(f"{thin_count} sampled faces thinner than {wall} mm")
    if not fits:
        warnings.append("does not fit the build volume")
    overhang_pct = (100.0 * overhang_area / total_area) if total_area else 0.0
    if key == "fdm" and overhang_pct > 0:
        warnings.append(f"{overhang_pct:.4f}% of area overhangs more than {overhang_deg} degrees")
    stl_b64 = None
    slicer_note = None
    if len(transformed) > _GEOM_STL_CAP:
        slicer_note = (
            f"STL export skipped at {len(transformed)} triangles (limit {_GEOM_STL_CAP}). "
            "Geometric DfAM checks above are still valid."
        )
    else:
        import struct
        records = []
        for poly in transformed:
            verts = poly["verts"]
            if len(verts) != 3:
                continue
            shifted = [
                [verts[i][0] * mm_per_unit, verts[i][1] * mm_per_unit, (verts[i][2] - zmin) * mm_per_unit]
                for i in range(3)
            ]
            ax = shifted[1][0] - shifted[0][0]
            ay = shifted[1][1] - shifted[0][1]
            az = shifted[1][2] - shifted[0][2]
            bx = shifted[2][0] - shifted[0][0]
            by = shifted[2][1] - shifted[0][1]
            bz = shifted[2][2] - shifted[0][2]
            nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
            length = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            records.append(struct.pack(
                "<12fH",
                nx / length, ny / length, nz / length,
                *shifted[0], *shifted[1], *shifted[2],
                0,
            ))
        blob = bytearray(b"\0" * 80)
        blob += struct.pack("<I", len(records))
        for record in records:
            blob += record
        stl_b64 = base64.b64encode(bytes(blob)).decode("ascii")
    euler = mathutils.Matrix(matrix).to_euler("XYZ")
    return {
        "object": obj.name,
        "process": key,
        "process_description": profile["description"],
        "orientation": {
            "mode": mode,
            "rotation_matrix": matrix,
            "euler_xyz_deg": [math.degrees(float(euler.x)), math.degrees(float(euler.y)), math.degrees(float(euler.z))],
            "applied_to_scene": False,
            "note": orient_note,
        },
        "manifold": analysis["manifold"],
        "shells": analysis["shells"],
        "non_manifold_edges": analysis["non_manifold_edges"],
        "boundary_edges": analysis["boundary_edges"],
        "overhang": {
            "threshold_deg": overhang_deg,
            "definition": "angle from vertical; 0 is a vertical wall, 90 is a horizontal downward face; strictly greater than the threshold",
            "percentage": overhang_pct,
            "area_mm2": overhang_area * mm_per_unit * mm_per_unit,
            "face_count": len(worst),
            "face_indices": [index for _area, index, _angle in worst[:200]],
            "face_indices_truncated": len(worst) > 200,
            "face_index_order": "largest_area",
            "face_index_space": "evaluated_triangles",
            "worst_deg": worst[0][2] if worst else 0.0,
            "supports_expected": key == "fdm",
        },
        "bed_contact_area_mm2": bed_area * mm_per_unit * mm_per_unit,
        "bed_epsilon_mm": 0.05,
        "thin_walls": thin,
        "thin_wall_count_in_sample": thin_count,
        "thin_wall_threshold_mm": wall,
        "thin_wall_sampled": analysis["thickness_sampled"],
        "min_wall_thickness_mm": None if analysis["min_wall_thickness"] is None else analysis["min_wall_thickness"] * mm_per_unit,
        "build_volume": {
            "fits": fits,
            "yaw_deg": yaw,
            "size_mm": size_mm,
            "bed_mm": bed,
            "margin_mm": [bed[i] - used[i] for i in range(3)],
        },
        "warnings": warnings,
        "units": "mm",
        "stl_base64": stl_b64,
        "slicer_note": slicer_note,
        "notes": analysis["notes"],
    }


def _geom_orientation(orientation, polygons):
    text = "current" if orientation is None else str(orientation).strip().lower()
    if text in {"", "current", "none"}:
        return "current", [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], "Analyzed in the current orientation."
    if text in {"min_height", "min-height", "flat"}:
        best = None
        for matrix in _geom_rotations():
            verts = [_geom_mul(matrix, vert) for poly in polygons for vert in poly["verts"]]
            if not verts:
                continue
            zs = [vert[2] for vert in verts]
            height = max(zs) - min(zs)
            zmin = min(zs)
            contact = 0.0
            for poly in polygons:
                normal = _geom_mul(matrix, poly["normal"])
                center = _geom_mul(matrix, [
                    sum(vert[i] for vert in poly["verts"]) / len(poly["verts"]) for i in range(3)
                ])
                if center[2] - zmin <= 1e-6 and normal[2] < -0.5:
                    contact += poly["area"]
            key = (height, -contact, tuple(value for row in matrix for value in row))
            if best is None or key < best[0]:
                best = (key, matrix)
        if best is None:
            raise ValueError("min_height could not find a rotation")
        return "min_height", best[1], "Shortest axis-aligned height, then greatest bed contact. The object was not rotated."
    parts = [part.strip() for part in str(orientation).split(",")]
    if len(parts) != 3:
        raise ValueError("orientation must be current, min_height, or rx,ry,rz degrees")
    try:
        rx, ry, rz = (float(part) for part in parts)
    except ValueError as exc:
        raise ValueError("orientation euler degrees must be three numbers") from exc
    euler = mathutils.Euler((math.radians(rx), math.radians(ry), math.radians(rz)), "XYZ")
    rot = euler.to_matrix()
    matrix = [[float(rot[row][col]) for col in range(3)] for row in range(3)]
    return "euler", matrix, "Euler XYZ degrees applied to the analysis copy only."


def _geom_measure_batch(objects, pairs, contact_tol, include_mesh, all_meshes):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    names = []
    for name in objects or []:
        if isinstance(name, str) and name not in names:
            names.append(name)
    if all_meshes:
        for obj in bpy.context.scene.objects:
            if _geom_skip(obj.name) or obj.type != "MESH":
                continue
            if obj.name not in names:
                names.append(obj.name)
    reports = {}
    meshes = {}
    try:
        for name in names:
            obj = bpy.data.objects.get(name)
            if obj is None:
                reports[name] = {"object": name, "error": f"Object not found: {name}"}
                continue
            reports[name] = _geom_inspect(obj)
            if include_mesh and not reports[name].get("error"):
                rebuilt = _geom_world_bmesh(obj, depsgraph)
                if rebuilt is not None:
                    try:
                        vertices, faces = _geom_triangle_arrays(rebuilt)
                    finally:
                        rebuilt.free()
                    if len(faces) <= _GEOM_MESH_CAP:
                        meshes[name] = {"vertices": vertices, "faces": faces}
                    else:
                        reports[name].setdefault("notes", []).append(
                            f"Triangle mesh omitted ({len(faces)} triangles, limit {_GEOM_MESH_CAP}); fit uses bmesh."
                        )
        # Fit needs bmeshes. Rebuild the pair members once.
        cache = {}
        fits = []
        try:
            for pair in pairs or []:
                if not isinstance(pair, dict):
                    fits.append({"error": "each pair must be an object with a and b"})
                    continue
                a, b = pair.get("a"), pair.get("b")
                for name in (a, b):
                    if name in cache or not isinstance(name, str):
                        continue
                    obj = bpy.data.objects.get(name)
                    cache[name] = None if obj is None else _geom_world_bmesh(obj, depsgraph)
                fits.append(_geom_fit_bmeshes(a, b, cache.get(a), cache.get(b), float(contact_tol or 1e-5)))
        finally:
            for bm in cache.values():
                if bm is not None:
                    bm.free()
        result = {"objects": reports, "fits": fits}
        if meshes:
            result["meshes"] = meshes
        return result
    except Exception as exc:
        return {"error": str(exc), "objects": reports, "fits": []}


def _geom_check_fit(a, b, contact_tol, include_mesh):
    batch = _geom_measure_batch([a, b], [{"a": a, "b": b}], contact_tol, include_mesh, False)
    fits = batch.get("fits") or [{}]
    fit = dict(fits[0])
    if include_mesh and batch.get("meshes"):
        fit["meshes"] = batch["meshes"]
    return fit


def _geom_find_view3d():
    screen = getattr(bpy.context, "screen", None)
    if screen is None:
        return None, None, None
    for area in screen.areas:
        if area.type != "VIEW_3D":
            continue
        space = area.spaces.active
        region = next((item for item in area.regions if item.type == "WINDOW"), None)
        if space is not None and region is not None:
            return area, space, region
    return None, None, None


def _geom_set_attr(obj, attr, value, saved):
    if not hasattr(obj, attr):
        return
    saved.append((obj, attr, getattr(obj, attr)))
    try:
        setattr(obj, attr, value)
    except Exception:
        saved.pop()


def _geom_restore_attrs(saved):
    for obj, attr, value in reversed(saved):
        try:
            setattr(obj, attr, value)
        except Exception:
            pass


def _geom_targets(obj_name):
    if obj_name:
        root = bpy.data.objects.get(obj_name)
        if root is None:
            return None, f"Object not found: {obj_name}"
        found = []

        def walk(obj):
            if obj not in found and not _geom_skip(obj.name):
                found.append(obj)
                for child in obj.children:
                    walk(child)

        walk(root)
        return found, None
    found = [
        obj for obj in bpy.context.scene.objects
        if not _geom_skip(obj.name) and obj.type not in {"CAMERA", "LIGHT"} and obj.visible_get()
    ]
    return found, None


def _geom_bound_points(objects, depsgraph):
    points = []
    for obj in objects:
        try:
            evaluated = obj.evaluated_get(depsgraph)
            for corner in evaluated.bound_box:
                points.append(evaluated.matrix_world @ mathutils.Vector(corner))
        except Exception:
            points.append(obj.matrix_world.translation.copy())
    return points or [mathutils.Vector((0.0, 0.0, 0.0))]


def _geom_window_matrix_fallback(data, width, height):
    """Projection used only when neither Object nor Camera exposes calc_matrix_camera."""
    near = max(float(getattr(data, "clip_start", 0.1) or 0.1), 1e-4)
    far = max(float(getattr(data, "clip_end", 100.0) or 100.0), near + 1e-3)
    aspect = float(width) / float(max(int(height), 1))
    if getattr(data, "type", "PERSP") == "ORTHO":
        scale = max(float(getattr(data, "ortho_scale", 1.0) or 1.0), 1e-6)
        if aspect >= 1.0:
            x_half = scale * 0.5
            y_half = x_half / aspect
        else:
            y_half = scale * 0.5
            x_half = y_half * aspect
        return mathutils.Matrix((
            (1.0 / x_half, 0.0, 0.0, 0.0),
            (0.0, 1.0 / y_half, 0.0, 0.0),
            (0.0, 0.0, -2.0 / (far - near), -(far + near) / (far - near)),
            (0.0, 0.0, 0.0, 1.0),
        ))
    lens = max(float(getattr(data, "lens", 50.0) or 50.0), 1e-3)
    sensor = max(float(getattr(data, "sensor_width", 36.0) or 36.0), 1e-3)
    fov_x = 2.0 * math.atan(sensor / (2.0 * lens))
    fx = 1.0 / max(math.tan(fov_x * 0.5), 1e-6)
    fy = fx * aspect
    return mathutils.Matrix((
        (fx, 0.0, 0.0, 0.0),
        (0.0, fy, 0.0, 0.0),
        (0.0, 0.0, (far + near) / (near - far), (2.0 * far * near) / (near - far)),
        (0.0, 0.0, -1.0, 0.0),
    ))


def _geom_window_matrix(camera, depsgraph, width, height):
    """Camera window matrix on the object, which Blender 4.1+ and 5.x both provide.

    Camera.calc_matrix_camera lived on the data-block and was removed in
    Blender 5.0, so Blender 5.3 raises AttributeError if it is called there.
    Object.calc_matrix_camera is the supported call. The data-block method
    remains a fallback for a build that only has the older API.
    """
    data = getattr(camera, "data", None)
    render = getattr(getattr(bpy.context, "scene", None), "render", None)
    aspect_x = float(getattr(render, "pixel_aspect_x", 1.0) or 1.0) if render is not None else 1.0
    aspect_y = float(getattr(render, "pixel_aspect_y", 1.0) or 1.0) if render is not None else 1.0
    for owner in (camera, data):
        fn = getattr(owner, "calc_matrix_camera", None)
        if fn is None:
            continue
        try:
            return fn(depsgraph, x=int(width), y=int(height), scale_x=aspect_x, scale_y=aspect_y)
        except TypeError:
            try:
                return fn(depsgraph, x=int(width), y=int(height))
            except Exception:
                continue
        except Exception:
            continue
    return _geom_window_matrix_fallback(data, width, height)


def _geom_look_matrix(eye, target, up):
    backward = (eye - target)
    if backward.length < 1e-8:
        backward = mathutils.Vector((0.0, -1.0, 0.0))
    backward.normalize()
    right = up.cross(backward)
    if right.length < 1e-8:
        fallback = mathutils.Vector((0.0, 1.0, 0.0)) if abs(backward.z) > 0.9 else mathutils.Vector((0.0, 0.0, 1.0))
        right = fallback.cross(backward)
    right.normalize()
    true_up = backward.cross(right).normalized()
    return mathutils.Matrix((
        (right.x, true_up.x, backward.x, eye.x),
        (right.y, true_up.y, backward.y, eye.y),
        (right.z, true_up.z, backward.z, eye.z),
        (0.0, 0.0, 0.0, 1.0),
    ))


def _geom_draw(space, region, view_matrix, window_matrix, size):
    import gpu
    import numpy as np
    offscreen = gpu.types.GPUOffScreen(size, size)
    try:
        offscreen.draw_view3d(
            bpy.context.scene,
            bpy.context.view_layer,
            space,
            region,
            view_matrix,
            window_matrix,
            do_color_management=True,
        )
        buf = offscreen.texture_color.read()
    finally:
        offscreen.free()
    buf.dimensions = size * size * 4
    pixels = np.asarray(buf, dtype=np.float32) / 255.0
    image = bpy.data.images.new(".mcp_view", size, size, alpha=True)
    path = os.path.join(tempfile.gettempdir(), f"mcp_view_{uuid.uuid4().hex}.png")
    try:
        image.pixels.foreach_set(pixels.ravel())
        image.filepath_raw = path
        image.file_format = "PNG"
        image.save()
        with open(path, "rb") as handle:
            data = handle.read()
    finally:
        bpy.data.images.remove(image)
        try:
            os.remove(path)
        except OSError:
            pass
    return base64.b64encode(data).decode("ascii")


def _geom_section_mesh(objects, depsgraph, axis, offset):
    import bmesh
    bm = bmesh.new()
    for obj in objects:
        piece = _geom_world_bmesh(obj, depsgraph)
        if piece is None:
            continue
        try:
            piece.verts.ensure_lookup_table()
            copied = [bm.verts.new(vert.co) for vert in piece.verts]
            bm.verts.ensure_lookup_table()
            for face in piece.faces:
                try:
                    bm.faces.new([copied[vert.index] for vert in face.verts])
                except ValueError:
                    pass
        finally:
            piece.free()
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    if not bm.verts:
        bm.free()
        return None, None
    index = {"x": 0, "y": 1, "z": 2}[axis]
    coords = [vert.co[index] for vert in bm.verts]
    center = sum(coords) / len(coords)
    plane_value = float(offset) if offset is not None else center
    plane_co = mathutils.Vector((0.0, 0.0, 0.0))
    plane_co[index] = plane_value
    normal = mathutils.Vector((0.0, 0.0, 0.0))
    normal[index] = 1.0
    geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
    bmesh.ops.bisect_plane(
        bm,
        geom=geom,
        plane_co=plane_co,
        plane_no=normal,
        clear_inner=False,
        clear_outer=True,
        dist=1e-6,
    )
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    diagonal = 1.0
    if bm.verts:
        low = [min(vert.co[i] for vert in bm.verts) for i in range(3)]
        high = [max(vert.co[i] for vert in bm.verts) for i in range(3)]
        diagonal = math.sqrt(sum((high[i] - low[i]) ** 2 for i in range(3))) or 1.0
    for loop in _geom_boundary_loops(bm):
        midpoint = mathutils.Vector((0.0, 0.0, 0.0))
        count = 0
        for edge in loop:
            midpoint += edge.verts[0].co
            count += 1
        if count == 0:
            continue
        midpoint /= count
        if abs((midpoint - plane_co).dot(normal)) <= 1e-4 * diagonal:
            try:
                bmesh.ops.holes_fill(bm, edges=loop, sides=0)
            except Exception:
                pass
    bm.normal_update()
    for face in list(bm.faces):
        if abs(face.normal.dot(normal)) > 0.9 and face.normal.dot(normal) < 0:
            if abs((face.calc_center_median() - plane_co).dot(normal)) <= 1e-4 * diagonal:
                face.normal_flip()
    bm.normal_update()
    info = {"axis": axis, "offset": plane_value, "normal": [float(c) for c in normal], "kept": "negative"}
    return bm, info


def _geom_capture_views(preset, obj, max_size, section_offset):
    preset = preset or "front"
    if preset == "all":
        presets = list(_GEOM_VIEW_PRESETS)
        if section_offset is not None:
            section_note = "section_offset is ignored for preset all; each cut is the midplane."
        else:
            section_note = None
    elif preset in _GEOM_VIEW_EYE:
        presets = [preset]
        section_note = None
    else:
        return {"error": f"Unknown preset {preset!r}."}
    try:
        size = max(200, min(int(max_size or 768), 1600))
    except (TypeError, ValueError):
        return {"error": "max_size must be an integer"}
    _area, space, region = _geom_find_view3d()
    if space is None:
        return {"error": "No 3D viewport is open in Blender, so a view cannot be drawn."}
    targets, error = _geom_targets(obj)
    if error:
        return {"error": error}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    saved = []
    shading = space.shading
    overlay = space.overlay
    _geom_set_attr(shading, "type", "SOLID", saved)
    _geom_set_attr(shading, "light", "STUDIO", saved)
    _geom_set_attr(shading, "color_type", "MATERIAL", saved)
    _geom_set_attr(shading, "show_xray", False, saved)
    _geom_set_attr(shading, "show_shadows", False, saved)
    try:
        background = shading.bl_rna.properties["background_type"]
        if "VIEWPORT" in {item.identifier for item in background.enum_items}:
            _geom_set_attr(shading, "background_type", "VIEWPORT", saved)
    except Exception:
        pass
    for attr in (
        "show_overlays", "show_floor", "show_ortho_grid", "show_axis_x", "show_axis_y",
        "show_axis_z", "show_cursor", "show_extras", "show_relationship_lines",
        "show_bones", "show_outline_selected",
    ):
        _geom_set_attr(overlay, attr, False, saved)
    views = []
    try:
        for name in presets:
            eye_dir, up_dir, section_axis = _GEOM_VIEW_EYE[name]
            view, view_error = _geom_one_view(
                name, eye_dir, up_dir, section_axis, targets, depsgraph, space, region, size,
                None if preset == "all" else section_offset,
            )
            views.append(view if view_error is None else {"preset": name, "error": view_error, "overlay_grid": False})
    finally:
        _geom_restore_attrs(saved)
    return {
        "preset": preset,
        "object": obj,
        "overlay_grid": False,
        "projection": "ORTHO",
        "note": section_note,
        "views": views,
    }


def _geom_one_view(name, eye_dir, up_dir, section_axis, targets, depsgraph, space, region, size, section_offset):
    points = _geom_bound_points(targets, depsgraph)
    section_obj = None
    section_info = None
    hidden = []
    camera = None
    try:
        if section_axis:
            section_bm, section_info = _geom_section_mesh(targets, depsgraph, section_axis, section_offset)
            if section_bm is None:
                return None, "Nothing to section"
            try:
                section_obj = _geom_object_from_bmesh(section_bm, ".mcp_tmp_section")
            finally:
                section_bm.free()
            points = [section_obj.matrix_world @ mathutils.Vector(corner) for corner in section_obj.bound_box]
            for obj in list(bpy.context.scene.objects):
                if obj == section_obj:
                    continue
                try:
                    hidden.append((obj, obj.hide_get()))
                    obj.hide_set(True)
                except Exception:
                    pass
            try:
                section_obj.hide_set(False)
            except Exception:
                pass
        center = sum(points, mathutils.Vector()) / len(points)
        radius = max((point - center).length for point in points)
        radius = max(radius, 0.05)
        direction = mathutils.Vector(eye_dir).normalized()
        distance = max(radius * 3.0, 1.0)
        eye = center + direction * distance
        up = mathutils.Vector(up_dir)
        matrix = _geom_look_matrix(eye, center, up)
        inverse = matrix.inverted()
        local = [inverse @ point for point in points]
        half = max(max(abs(point.x) for point in local), max(abs(point.y) for point in local), 0.01)
        ortho = half * 2.0 * 1.12
        camera_data = bpy.data.cameras.new(".mcp_view_cam")
        camera = bpy.data.objects.new(".mcp_view_cam", camera_data)
        bpy.context.scene.collection.objects.link(camera)
        camera.matrix_world = matrix
        camera.rotation_mode = "XYZ"
        camera_data.type = "ORTHO"
        camera_data.ortho_scale = ortho
        camera_data.clip_start = max(0.001, distance - radius * 4.0)
        camera_data.clip_end = distance + radius * 6.0
        camera_data.sensor_fit = "AUTO"
        deps = bpy.context.evaluated_depsgraph_get()
        view_matrix = camera.matrix_world.inverted()
        window_matrix = _geom_window_matrix(camera, deps, size, size)
        encoded = _geom_draw(space, region, view_matrix, window_matrix, size)
        rotation = camera.rotation_euler
        quaternion = camera.rotation_quaternion
        forward = camera.matrix_world.to_3x3() @ mathutils.Vector((0.0, 0.0, -1.0))
        up_world = camera.matrix_world.to_3x3() @ mathutils.Vector((0.0, 1.0, 0.0))
        return {
            "preset": name,
            "width": size,
            "height": size,
            "png_base64": encoded,
            "overlay_grid": False,
            "section": section_info,
            "camera": {
                "location": [float(camera.location.x), float(camera.location.y), float(camera.location.z)],
                "rotation_euler_xyz_rad": [float(rotation.x), float(rotation.y), float(rotation.z)],
                "rotation_euler_xyz_deg": [math.degrees(float(rotation.x)), math.degrees(float(rotation.y)), math.degrees(float(rotation.z))],
                "rotation_quaternion_wxyz": [float(quaternion.w), float(quaternion.x), float(quaternion.y), float(quaternion.z)],
                "direction": [float(forward.x), float(forward.y), float(forward.z)],
                "up": [float(up_world.x), float(up_world.y), float(up_world.z)],
                "look_at": [float(center.x), float(center.y), float(center.z)],
                "projection": "ORTHO",
                "ortho_scale": float(camera_data.ortho_scale),
                "clip_start": float(camera_data.clip_start),
                "clip_end": float(camera_data.clip_end),
                "lens_axis": "-Z",
            },
        }, None
    except Exception as exc:
        return None, str(exc)
    finally:
        for obj, was_hidden in hidden:
            try:
                obj.hide_set(was_hidden)
            except Exception:
                pass
        _geom_delete_object(section_obj)
        _geom_delete_object(camera)



# Pure helpers duplicated from src/blender_mcp/surface_math.py so the
# installed addon stays one file. tests/test_bodywork.py asserts they match.
# BEGIN surface_math
AXES = ("x", "y", "z", "longest")
FORWARD_AXES = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")
ZONES = ("all", "front", "rear", "left", "right", "top", "bottom", "custom")
INTERPOLATIONS = ("KEY_BSPLINE", "KEY_CATMULL_ROM", "KEY_LINEAR", "KEY_CARDINAL")
TRANSFORMS = ("translate", "scale", "inset", "bevel", "extrude", "none")
FALLOFFS = ("SMOOTH", "SPHERE", "ROOT", "INVERSE_SQUARE", "LINEAR", "SHARP", "CONSTANT")
SHRINKWRAP_METHODS = ("NEAREST_SURFACEPOINT", "PROJECT", "NEAREST_VERTEX", "TARGET_PROJECT")
COMPARE_PRESETS = ("three_quarter", "hero", "side", "left", "front", "rear", "top", "all")
COMPARE_SHADING = ("clay", "matcap", "wire", "solid_wire")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tga", ".tif", ".tiff", ".exr")
_AXIS_INDEX = {"x": 0, "y": 1, "z": 2}


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _finite3(value, name):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None, "%s must be three numbers" % name
    out = []
    for item in value:
        if not _is_number(item):
            return None, "%s must be three finite numbers" % name
        out.append(float(item))
    return (out[0], out[1], out[2]), None


def _optional_finite3(value, name):
    if value is None:
        return None, None
    return _finite3(value, name)


def _positive(value, name):
    if not _is_number(value) or float(value) <= 0:
        return None, "%s must be a positive number" % name
    return float(value), None


def _non_negative(value, name):
    if not _is_number(value) or float(value) < 0:
        return None, "%s must be zero or a positive number" % name
    return float(value), None


def _bool(value, name):
    if not isinstance(value, bool):
        return None, "%s must be a boolean" % name
    return value, None


def _name(value, name, required=False):
    if value is None:
        if required:
            return None, "%s is required" % name
        return None, None
    if not isinstance(value, str) or not value.strip():
        return None, "%s must be an object name" % name
    text = value.strip()
    if len(text) > 255:
        return None, "%s is too long" % name
    return text, None


def bounds_report(bounds_min, bounds_max, unit_scale):
    dims = tuple(bounds_max[i] - bounds_min[i] for i in range(3))
    center = tuple(0.5 * (bounds_min[i] + bounds_max[i]) for i in range(3))
    unit = float(unit_scale)
    return {
        "min": [bounds_min[0], bounds_min[1], bounds_min[2]],
        "max": [bounds_max[0], bounds_max[1], bounds_max[2]],
        "center": [center[0], center[1], center[2]],
        "dimensions": [dims[0], dims[1], dims[2]],
        "dimensions_m": [dims[0] * unit, dims[1] * unit, dims[2] * unit],
    }


def body_scale_plan(bounds_min, bounds_max, axis, target_length_m, scale_factor, unit_scale, ground, center_xy):
    """Uniform scale about the world origin, then an optional ground/center shift.

    new_point = offset + factor * old_point. factor is chosen so the chosen
    axis length, times the scene unit scale, equals target_length_m.
    """
    if not _is_number(unit_scale) or float(unit_scale) <= 0:
        return {"ok": False, "error": "scene unit scale must be a positive number"}
    unit = float(unit_scale)
    chosen = (axis or "x").strip().lower()
    if chosen == "max":
        chosen = "longest"
    if chosen not in AXES:
        return {"ok": False, "error": "axis must be one of: %s" % ", ".join(AXES)}
    if target_length_m is not None and scale_factor is not None:
        return {"ok": False, "error": "pass target_length_m or scale_factor, not both"}
    if target_length_m is None and scale_factor is None:
        return {"ok": False, "error": "pass target_length_m or scale_factor"}
    try:
        low = tuple(float(bounds_min[i]) for i in range(3))
        high = tuple(float(bounds_max[i]) for i in range(3))
    except (TypeError, ValueError, IndexError):
        return {"ok": False, "error": "bounds must be two 3D points"}
    dims = tuple(high[i] - low[i] for i in range(3))
    if chosen == "longest":
        axis_index = max(range(3), key=lambda i: abs(dims[i]))
        axis_name = "xyz"[axis_index]
    else:
        axis_index = _AXIS_INDEX[chosen]
        axis_name = chosen
    if scale_factor is not None:
        if not _is_number(scale_factor) or float(scale_factor) <= 0:
            return {"ok": False, "error": "scale_factor must be a positive number"}
        factor = float(scale_factor)
    else:
        if not _is_number(target_length_m) or float(target_length_m) <= 0:
            return {"ok": False, "error": "target_length_m must be a positive number of metres"}
        length_m = abs(dims[axis_index]) * unit
        if length_m <= 1e-12:
            return {
                "ok": False,
                "error": "length along %s is zero, so the assembly cannot be scaled to a target length" % axis_name,
            }
        factor = float(target_length_m) / length_m
    if not math.isfinite(factor) or factor <= 0:
        return {"ok": False, "error": "scale factor must be a positive finite number"}
    if factor > 1e6 or factor < 1e-6:
        return {
            "ok": False,
            "error": "scale factor %s is outside 1e-6..1e6; check the target length and the current bounds" % factor,
        }
    offset = [0.0, 0.0, 0.0]
    if center_xy:
        for index in (0, 1):
            center = 0.5 * (low[index] + high[index])
            offset[index] = -factor * center
    if ground:
        offset[2] = -factor * low[2]
    offset_t = (offset[0], offset[1], offset[2])
    new_min = tuple(offset_t[i] + factor * low[i] for i in range(3))
    new_max = tuple(offset_t[i] + factor * high[i] for i in range(3))
    return {
        "ok": True,
        "factor": factor,
        "axis": axis_name,
        "axis_index": axis_index,
        "requested_axis": chosen,
        "offset": [offset_t[0], offset_t[1], offset_t[2]],
        "before": bounds_report(low, high, unit),
        "after": bounds_report(new_min, new_max, unit),
    }


def body_falloff_weight(distance, radius, mode):
    """1 at the selection, 0 at and beyond radius. mode is a Blender falloff name."""
    if not _is_number(distance):
        raise ValueError("distance must be a number")
    dist = float(distance)
    kind = (mode or "SMOOTH").strip().upper()
    if kind not in FALLOFFS:
        raise ValueError("falloff must be one of: %s" % ", ".join(FALLOFFS))
    if radius is None or float(radius) <= 0:
        return 1.0 if dist <= 1e-12 else 0.0
    radius = float(radius)
    if dist <= 0:
        return 1.0
    if dist >= radius:
        return 0.0
    t = 1.0 - (dist / radius)
    if kind == "CONSTANT":
        return 1.0
    if kind == "LINEAR":
        return t
    if kind == "SMOOTH":
        return t * t * (3.0 - 2.0 * t)
    if kind == "SPHERE":
        return math.sqrt(max(0.0, 2.0 * t - t * t))
    if kind == "ROOT":
        return math.sqrt(t)
    if kind == "SHARP":
        return t * t
    edge = 1.0 / 1.25
    center = 4.0
    raw = 1.0 / ((1.0 - t) * (1.0 - t) + 0.25)
    return max(0.0, (raw - edge) / (center - edge))


def parse_forward(axis):
    text = (axis or "-Y").strip().upper().replace(" ", "")
    aliases = {"X": "+X", "Y": "+Y", "Z": "+Z", "FRONT": "-Y", "-FRONT": "+Y"}
    text = aliases.get(text, text)
    if text not in FORWARD_AXES:
        return None
    sign = -1 if text[0] == "-" else 1
    index = "XYZ".index(text[-1])
    return text, index, sign


def body_right_axis(forward_index, forward_sign):
    """World axis that points to the vehicle's right for this forward axis.

    Blender's forward is -Y and its right is +X (up is +Z): right = up × forward.
    """
    forward = [0.0, 0.0, 0.0]
    forward[forward_index] = float(forward_sign)
    right = (-forward[1], forward[0], 0.0)
    if abs(right[0]) + abs(right[1]) < 1e-8:
        return 0, 1
    if abs(right[0]) >= abs(right[1]):
        return 0, (1 if right[0] >= 0 else -1)
    return 1, (1 if right[1] >= 0 else -1)


def body_zone_flags(centroid, center, forward_axis):
    parsed = parse_forward(forward_axis)
    if parsed is None:
        raise ValueError("forward_axis must be one of: %s" % ", ".join(FORWARD_AXES))
    _label, f_index, f_sign = parsed
    r_index, r_sign = body_right_axis(f_index, f_sign)
    flags = []
    if (centroid[f_index] - center[f_index]) * f_sign >= 0:
        flags.append("front")
    else:
        flags.append("rear")
    if (centroid[r_index] - center[r_index]) * r_sign >= 0:
        flags.append("right")
    else:
        flags.append("left")
    if centroid[2] >= center[2]:
        flags.append("top")
    else:
        flags.append("bottom")
    return {
        "flags": flags,
        "forward_axis": parsed[0],
        "forward_index": f_index,
        "right_index": r_index,
    }


def body_spans(bounds_min, bounds_max, center, axis_index, tol):
    return bounds_min[axis_index] < center[axis_index] - tol and bounds_max[axis_index] > center[axis_index] + tol


def body_expand_mirror_x(bounds_min, bounds_max, plane):
    mirrored = (
        min(bounds_min[0], bounds_max[0], 2.0 * plane - bounds_min[0], 2.0 * plane - bounds_max[0]),
        bounds_min[1],
        bounds_min[2],
    )
    high = (
        max(bounds_min[0], bounds_max[0], 2.0 * plane - bounds_min[0], 2.0 * plane - bounds_max[0]),
        bounds_max[1],
        bounds_max[2],
    )
    return mirrored, high


def body_scale_displacement(point, center, factor, weight):
    """World displacement that scales point toward center by factor, blended by weight."""
    if isinstance(factor, (int, float)) and not isinstance(factor, bool):
        factors = (float(factor), float(factor), float(factor))
    else:
        factors = (float(factor[0]), float(factor[1]), float(factor[2]))
    blend = float(weight)
    out = []
    for i in range(3):
        scaled = center[i] + (point[i] - center[i]) * factors[i]
        out.append((scaled - point[i]) * blend)
    return (out[0], out[1], out[2])


def body_symmetrize_displacements(points, displacements, plane, tol):
    """Mirror displacements across world X = plane. None means no displacement."""
    tol = max(float(tol), 1e-8)
    buckets = {}
    for i, point in enumerate(points):
        key = (int(round(point[0] / tol)), int(round(point[1] / tol)), int(round(point[2] / tol)))
        buckets.setdefault(key, []).append(i)
    partners = {}
    for i, point in enumerate(points):
        mirror = (2.0 * plane - point[0], point[1], point[2])
        base = (int(round(mirror[0] / tol)), int(round(mirror[1] / tol)), int(round(mirror[2] / tol)))
        best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in buckets.get((base[0] + dx, base[1] + dy, base[2] + dz), ()):
                        if j == i:
                            continue
                        other = points[j]
                        dist = math.sqrt(
                            (other[0] - mirror[0]) ** 2
                            + (other[1] - mirror[1]) ** 2
                            + (other[2] - mirror[2]) ** 2
                        )
                        if dist <= tol and (best is None or dist < best[0]):
                            best = (dist, j)
        if best:
            partners[i] = best[1]
    out = list(displacements)
    seen = set()
    for i, disp in enumerate(displacements):
        if i in seen:
            continue
        j = partners.get(i)
        on_plane = abs(points[i][0] - plane) <= tol
        if j is None or j == i or on_plane:
            if on_plane and disp is not None:
                out[i] = (0.0, disp[1], disp[2])
            seen.add(i)
            continue
        other = displacements[j]
        mag_i = 0.0 if disp is None else abs(disp[0]) + abs(disp[1]) + abs(disp[2])
        mag_j = 0.0 if other is None else abs(other[0]) + abs(other[1]) + abs(other[2])
        source_i = i
        source_d = disp
        target = j
        if mag_j > mag_i:
            source_i = j
            source_d = other
            target = i
        if source_d is None:
            seen.add(i)
            seen.add(j)
            continue
        out[source_i] = source_d
        out[target] = (-source_d[0], source_d[1], source_d[2])
        seen.add(i)
        seen.add(j)
    return out


def body_symmetry_pairs(records, axis, origin, tol):
    """Pair parts whose centroids mirror across one axis. records need name, centroid, dimensions."""
    index = _AXIS_INDEX[(axis or "x").lower()]
    tol = float(tol)
    unused = set(range(len(records)))
    pairs = []
    center_parts = []
    for i in list(unused):
        centroid = records[i]["centroid"]
        if abs(centroid[index] - origin) <= tol:
            center_parts.append(records[i]["name"])
            unused.remove(i)
    for i in sorted(unused):
        if i not in unused:
            continue
        centroid = records[i]["centroid"]
        mirror = [centroid[0], centroid[1], centroid[2]]
        mirror[index] = 2.0 * origin - centroid[index]
        best = None
        dims_i = records[i]["dimensions"]
        for j in unused:
            if j == i:
                continue
            other = records[j]["centroid"]
            dist = math.sqrt(sum((mirror[k] - other[k]) ** 2 for k in range(3)))
            if dist > tol:
                continue
            dim_err = sum(abs(dims_i[k] - records[j]["dimensions"][k]) for k in range(3))
            if best is None or dist < best[0] or (dist == best[0] and dim_err < best[1]):
                best = (dist, dim_err, j)
        if best is None:
            continue
        j = best[2]
        unused.remove(i)
        unused.remove(j)
        if centroid[index] >= records[j]["centroid"][index]:
            positive, negative = records[i], records[j]
        else:
            positive, negative = records[j], records[i]
        pairs.append({
            "positive": positive["name"],
            "negative": negative["name"],
            "distance": best[0],
        })
    unpaired = [records[i]["name"] for i in sorted(unused)]
    pairs.sort(key=lambda row: (row["positive"], row["negative"]))
    center_parts.sort()
    return {"pairs": pairs, "on_plane": center_parts, "unpaired": unpaired}


def _dist(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _lerp(a, b, t):
    return (a[0] * (1.0 - t) + b[0] * t, a[1] * (1.0 - t) + b[1] * t, a[2] * (1.0 - t) + b[2] * t)


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _normalize(vector):
    length = math.sqrt(_dot(vector, vector))
    if length < 1e-12:
        return None
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def body_resample_open(points, count):
    if count < 2:
        raise ValueError("resample count must be at least 2")
    pts = [tuple(p) for p in points]
    if len(pts) < 2:
        raise ValueError("a polyline needs at least two points")
    if len(pts) == count:
        return pts
    lengths = [0.0]
    for start, end in zip(pts, pts[1:]):
        lengths.append(lengths[-1] + _dist(start, end))
    total = lengths[-1]
    if total < 1e-12:
        return [pts[0] for _ in range(count)]
    out = []
    seg = 0
    for i in range(count):
        distance = total * (float(i) / float(count - 1))
        while seg < len(lengths) - 2 and lengths[seg + 1] < distance:
            seg += 1
        span = lengths[seg + 1] - lengths[seg]
        t = 0.0 if span < 1e-12 else (distance - lengths[seg]) / span
        t = max(0.0, min(1.0, t))
        out.append(_lerp(pts[seg], pts[seg + 1], t))
    return out


def body_resample_closed(points, count):
    if count < 3:
        raise ValueError("a closed profile needs at least 3 samples")
    pts = [tuple(p) for p in points]
    if len(pts) < 3:
        raise ValueError("a closed profile needs at least 3 points")
    loop = pts + [pts[0]]
    return body_resample_open(loop, count + 1)[:-1]


def body_align_loop(prev, curr):
    """Roll and maybe reverse curr so its vertices sit near prev. Same length required."""
    count = len(curr)
    if count != len(prev) or count == 0:
        raise ValueError("profiles must share a vertex count before they are aligned")
    best = None
    for reverse in (False, True):
        seq = list(reversed(curr)) if reverse else list(curr)
        for shift in range(count):
            rolled = seq[shift:] + seq[:shift]
            cost = 0.0
            for i in range(count):
                cost += _dist(rolled[i], prev[i])
            if best is None or cost < best[0]:
                best = (cost, rolled)
    return best[1]


def _catmull(p0, p1, p2, p3, t):
    t2 = t * t
    t3 = t2 * t
    out = []
    for i in range(3):
        out.append(0.5 * (
            2.0 * p1[i]
            + (-p0[i] + p2[i]) * t
            + (2.0 * p0[i] - 5.0 * p1[i] + 4.0 * p2[i] - p3[i]) * t2
            + (-p0[i] + 3.0 * p1[i] - 3.0 * p2[i] + p3[i]) * t3
        ))
    return (out[0], out[1], out[2])


def body_sample_stations(stations, samples):
    """Catmull-Rom through equal-length station polylines. samples includes the ends."""
    count = len(stations)
    if count == 0:
        return []
    if samples <= count:
        return [list(row) for row in stations]
    width = len(stations[0])
    rows = []
    for step in range(samples):
        u = (float(step) / float(samples - 1)) * float(count - 1) if samples > 1 else 0.0
        i1 = int(math.floor(u))
        if i1 >= count - 1:
            i1 = count - 2
            local = 1.0
        else:
            local = u - float(i1)
        i0 = i1 - 1 if i1 - 1 >= 0 else i1
        i2 = i1 + 1
        i3 = i2 + 1 if i2 + 1 < count else i2
        row = []
        for j in range(width):
            row.append(_catmull(stations[i0][j], stations[i1][j], stations[i2][j], stations[i3][j], local))
        rows.append(row)
    return rows


def body_guide_frames(points):
    pts = [tuple(p) for p in points]
    if len(pts) < 2:
        return None, "guide needs at least two points"
    tangents = []
    for i in range(len(pts)):
        if i == 0:
            tangent = _sub(pts[1], pts[0])
        elif i == len(pts) - 1:
            tangent = _sub(pts[-1], pts[-2])
        else:
            tangent = _sub(pts[i + 1], pts[i - 1])
        normal = _normalize(tangent)
        if normal is None:
            return None, "guide has a zero-length span"
        tangents.append(normal)
    frames = []
    up = (0.0, 0.0, 1.0)
    if abs(_dot(tangents[0], up)) > 0.95:
        up = (0.0, 1.0, 0.0)
    right = _normalize(_cross(tangents[0], up))
    if right is None:
        return None, "could not build a guide frame"
    up = _normalize(_cross(right, tangents[0]))
    frames.append({"origin": pts[0], "right": right, "up": up, "tangent": tangents[0]})
    for i in range(1, len(pts)):
        prev_t = tangents[i - 1]
        tangent = tangents[i]
        axis = _normalize(_cross(prev_t, tangent))
        prev_up = frames[-1]["up"]
        if axis is None:
            new_up = prev_up
        else:
            cos_a = max(-1.0, min(1.0, _dot(prev_t, tangent)))
            sin_a = math.sqrt(max(0.0, 1.0 - cos_a * cos_a))
            crossed = _cross(axis, prev_up)
            new_up = _add(
                _add(_scale(prev_up, cos_a), _scale(crossed, sin_a)),
                _scale(axis, _dot(axis, prev_up) * (1.0 - cos_a)),
            )
        new_up = _sub(new_up, _scale(tangent, _dot(new_up, tangent)))
        new_up = _normalize(new_up) or (0.0, 0.0, 1.0)
        right = _normalize(_cross(tangent, new_up))
        if right is None:
            return None, "could not build a guide frame"
        new_up = _normalize(_cross(right, tangent))
        frames.append({"origin": pts[i], "right": right, "up": new_up, "tangent": tangent})
    return frames, None


def _place_section(frame, points):
    origin = frame["origin"]
    right = frame["right"]
    up = frame["up"]
    tangent = frame["tangent"]
    placed = []
    for point in points:
        along = point[2]
        placed.append((
            origin[0] + right[0] * point[0] + up[0] * point[1] + tangent[0] * along,
            origin[1] + right[1] * point[0] + up[1] * point[1] + tangent[1] * along,
            origin[2] + right[2] * point[0] + up[2] * point[1] + tangent[2] * along,
        ))
    return placed


def _as_point(raw):
    if not isinstance(raw, (list, tuple)) or len(raw) not in (2, 3):
        return None
    nums = []
    for item in raw:
        if not _is_number(item):
            return None
        nums.append(float(item))
    if len(nums) == 2:
        nums.append(0.0)
    return (nums[0], nums[1], nums[2])


def body_parse_profiles(profiles):
    if not isinstance(profiles, list) or not profiles:
        return None, "profiles must be a non-empty list of cross-sections"
    if len(profiles) > 64:
        return None, "at most 64 profiles"
    parsed = []
    for index, item in enumerate(profiles):
        closed = None
        station = None
        points_raw = item
        if isinstance(item, dict):
            points_raw = item.get("points")
            closed = item.get("closed")
            station = item.get("t")
            unknown = set(item.keys()) - {"points", "closed", "t"}
            if unknown:
                return None, "profile %s has unknown fields: %s" % (index, ", ".join(sorted(unknown)))
        if not isinstance(points_raw, list) or len(points_raw) < 2:
            return None, "profile %s needs at least two points" % index
        if len(points_raw) > 256:
            return None, "profile %s has more than 256 points" % index
        points = []
        for raw in points_raw:
            point = _as_point(raw)
            if point is None:
                return None, "profile %s has a point that is not 2 or 3 finite numbers" % index
            points.append(point)
        if closed is not None and not isinstance(closed, bool):
            return None, "profile %s closed must be a boolean" % index
        if station is not None:
            if not _is_number(station):
                return None, "profile %s t must be a finite number from 0 to 1" % index
            station = float(station)
            if station < 0.0 or station > 1.0:
                return None, "profile %s t must be from 0 to 1" % index
        if _dist(points[0], points[-1]) <= 1e-6 and len(points) >= 4:
            points = points[:-1]
            if closed is None:
                closed = True
        if closed is None:
            closed = False
        if closed and len(points) < 3:
            return None, "profile %s is closed and needs at least 3 distinct points" % index
        parsed.append({"points": points, "closed": bool(closed), "t": station})
    if len({item["closed"] for item in parsed}) > 1:
        return None, "all profiles must be closed or all open"
    stations = [item["t"] for item in parsed]
    if any(item is not None for item in stations):
        if any(item is None for item in stations):
            return None, "set t on every profile, or on none of them"
        for earlier, later in zip(stations, stations[1:]):
            if later <= earlier:
                return None, "profile t values must increase along the loft"
    return parsed, None


def _resample_profile(points, closed, count):
    if closed:
        return body_resample_closed(points, count)
    return body_resample_open(points, count)


def body_loft_rows(profiles, guide, resolution, profile_resolution, profile_space):
    """Return world-space station rows for a loft, or an error string.

    profile_space "world": each profile is already placed in world space.
    profile_space "section": profile X is guide-right and Y is guide-up.
    resolution 0 uses the profiles themselves (world) or 32 guide samples.
    """
    parsed, error = body_parse_profiles(profiles)
    if error:
        return None, error
    closed = parsed[0]["closed"]
    space = (profile_space or "").strip().lower()
    if space not in ("world", "section"):
        return None, "profile_space must be world or section"
    if resolution is None:
        resolution = 0
    if not isinstance(resolution, int) or isinstance(resolution, bool) or resolution < 0 or resolution > 256:
        return None, "resolution must be an integer from 0 to 256"
    widths = [len(item["points"]) for item in parsed]
    if profile_resolution is None:
        count = max(widths) if space == "world" else max(8, max(widths))
        count = max(count, 3 if closed else 2)
        count = min(count, 64)
    else:
        if not isinstance(profile_resolution, int) or isinstance(profile_resolution, bool):
            return None, "profile_resolution must be an integer"
        count = profile_resolution
    minimum = 3 if closed else 2
    if count < minimum or count > 128:
        return None, "profile_resolution must be from %s to 128" % minimum
    resampled = []
    for item in parsed:
        try:
            resampled.append(_resample_profile(item["points"], closed, count))
        except ValueError as exc:
            return None, str(exc)
    aligned = [resampled[0]]
    for row in resampled[1:]:
        aligned.append(body_align_loop(aligned[-1], row))
    if space == "world":
        if guide:
            return None, "a world-space loft uses the profile positions; omit guide or set profile_space to section"
        if len(aligned) < 2:
            return None, "a world-space loft needs at least two profiles"
        samples = len(aligned) if resolution == 0 else max(resolution, 2)
        rows = body_sample_stations(aligned, samples) if samples > len(aligned) else aligned
        return {"rows": rows, "closed": closed, "profile_space": "world"}, None
    if not guide:
        return None, "a section-space loft needs a guide curve"
    if not isinstance(guide, list) or len(guide) < 2:
        return None, "guide must be a list of at least two 3D points"
    if len(guide) > 512:
        return None, "guide has more than 512 points"
    guide_points = []
    for raw in guide:
        point = _as_point(raw)
        if point is None:
            return None, "guide points must be 2 or 3 finite numbers"
        guide_points.append(point)
    samples = 32 if resolution == 0 else max(resolution, 2)
    try:
        guide_points = body_resample_open(guide_points, samples)
    except ValueError as exc:
        return None, str(exc)
    frames, frame_error = body_guide_frames(guide_points)
    if frame_error:
        return None, frame_error
    if len(aligned) == 1:
        placed = [_place_section(frame, aligned[0]) for frame in frames]
        return {"rows": placed, "closed": closed, "profile_space": "section"}, None
    times = []
    if parsed[0]["t"] is None:
        for i in range(len(aligned)):
            times.append(float(i) / float(len(aligned) - 1))
    else:
        times = [item["t"] for item in parsed]
    rows = []
    for frame_index, frame in enumerate(frames):
        u = 0.0 if len(frames) == 1 else float(frame_index) / float(len(frames) - 1)
        if u <= times[0]:
            section = aligned[0]
        elif u >= times[-1]:
            section = aligned[-1]
        else:
            hi = 1
            while hi < len(times) - 1 and times[hi] < u:
                hi += 1
            lo = hi - 1
            span = times[hi] - times[lo]
            local = 0.0 if span <= 1e-12 else (u - times[lo]) / span
            section = [_lerp(aligned[lo][j], aligned[hi][j], local) for j in range(count)]
        rows.append(_place_section(frame, section))
    return {"rows": rows, "closed": closed, "profile_space": "section"}, None


def prepare_normalize(root, target_length_m, axis, scale_factor, apply_scale, ground, center_xy, verbose=False):
    root_name, error = _name(root, "root")
    if error:
        return None, error
    chosen = axis if axis is not None else "x"
    if not isinstance(chosen, str):
        return None, "axis must be a string"
    key = chosen.strip().lower()
    if key == "max":
        key = "longest"
    if key not in AXES:
        return None, "axis must be one of: %s" % ", ".join(AXES)
    if target_length_m is not None and scale_factor is not None:
        return None, "pass target_length_m or scale_factor, not both"
    if target_length_m is None and scale_factor is None:
        return None, "pass target_length_m or scale_factor"
    if target_length_m is not None:
        target_length_m, error = _positive(target_length_m, "target_length_m")
        if error:
            return None, error + " of metres"
    if scale_factor is not None:
        scale_factor, error = _positive(scale_factor, "scale_factor")
        if error:
            return None, error
        if scale_factor > 1e6 or scale_factor < 1e-6:
            return None, "scale_factor must be from 1e-6 to 1e6"
    apply_scale, error = _bool(apply_scale, "apply_scale")
    if error:
        return None, error
    ground, error = _bool(ground, "ground")
    if error:
        return None, error
    center_xy, error = _bool(center_xy, "center_xy")
    if error:
        return None, error
    verbose, error = _bool(verbose, "verbose")
    if error:
        return None, error
    return {
        "root": root_name,
        "target_length_m": target_length_m,
        "axis": key,
        "scale_factor": scale_factor,
        "apply_scale": apply_scale,
        "ground": ground,
        "center_xy": center_xy,
        "verbose": verbose,
    }, None


def prepare_inspect_parts(root, zone, forward_axis, bbox_min, bbox_max, symmetry_axis, symmetry_tol, symmetry_origin, limit, detail="summary"):
    root_name, error = _name(root, "root")
    if error:
        return None, error
    zone_name = (zone or "all").strip().lower()
    if zone_name not in ZONES:
        return None, "zone must be one of: %s" % ", ".join(ZONES)
    parsed = parse_forward(forward_axis or "-Y")
    if parsed is None:
        return None, "forward_axis must be one of: %s" % ", ".join(FORWARD_AXES)
    low, error = _optional_finite3(bbox_min, "bbox_min")
    if error:
        return None, error
    high, error = _optional_finite3(bbox_max, "bbox_max")
    if error:
        return None, error
    if zone_name == "custom" and (low is None or high is None):
        return None, "custom zone needs bbox_min and bbox_max"
    if (low is None) != (high is None):
        return None, "bbox_min and bbox_max must be passed together"
    if low is not None and any(high[i] < low[i] for i in range(3)):
        return None, "bbox_max must be greater than or equal to bbox_min on each axis"
    sym = (symmetry_axis or "x").strip().lower()
    if sym not in ("x", "y", "z"):
        return None, "symmetry_axis must be x, y, or z"
    if symmetry_tol is not None:
        symmetry_tol, error = _non_negative(symmetry_tol, "symmetry_tol")
        if error:
            return None, error
    origin = (symmetry_origin or "center").strip().lower()
    if origin not in ("center", "world"):
        return None, "symmetry_origin must be center or world"
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 2000:
        return None, "limit must be an integer from 1 to 2000"
    mode = detail if isinstance(detail, str) else ""
    mode = mode.strip().lower() or "summary"
    if mode not in ("summary", "full"):
        return None, "detail must be summary or full"
    return {
        "root": root_name,
        "zone": zone_name,
        "forward_axis": parsed[0],
        "bbox_min": None if low is None else [low[0], low[1], low[2]],
        "bbox_max": None if high is None else [high[0], high[1], high[2]],
        "symmetry_axis": sym,
        "symmetry_tol": symmetry_tol,
        "symmetry_origin": origin,
        "limit": limit,
        "detail": mode,
    }, None


def _prepare_points(points):
    if points is None:
        return [], None
    if not isinstance(points, list):
        return None, "points must be a list"
    if len(points) > 2000:
        return None, "at most 2000 lattice points"
    cleaned = []
    for index, item in enumerate(points):
        if not isinstance(item, dict):
            return None, "lattice point %s must be an object" % index
        unknown = set(item.keys()) - {"uvw", "index", "offset", "co", "space"}
        if unknown:
            return None, "lattice point %s has unknown fields: %s" % (index, ", ".join(sorted(unknown)))
        if ("uvw" in item) == ("index" in item):
            return None, "lattice point %s needs exactly one of uvw or index" % index
        if ("offset" in item) == ("co" in item):
            return None, "lattice point %s needs exactly one of offset or co" % index
        entry = {}
        if "uvw" in item:
            uvw, error = _finite3(item["uvw"], "lattice point %s uvw" % index)
            if error:
                return None, error
            if any(int(round(component)) != component or component < 0 for component in uvw):
                return None, "lattice point %s uvw must be non-negative integers" % index
            entry["uvw"] = [int(component) for component in uvw]
        else:
            if not isinstance(item["index"], int) or isinstance(item["index"], bool) or item["index"] < 0:
                return None, "lattice point %s index must be a non-negative integer" % index
            entry["index"] = item["index"]
        space = item.get("space", "world")
        if not isinstance(space, str) or space.strip().lower() not in ("world", "local"):
            return None, "lattice point %s space must be world or local" % index
        entry["space"] = space.strip().lower()
        if "offset" in item:
            offset, error = _finite3(item["offset"], "lattice point %s offset" % index)
            if error:
                return None, error
            if any(abs(component) > 100.0 for component in offset):
                return None, "lattice point %s offset is larger than 100 metres; normalize the scene first" % index
            entry["offset"] = [offset[0], offset[1], offset[2]]
        else:
            co, error = _finite3(item["co"], "lattice point %s co" % index)
            if error:
                return None, error
            entry["co"] = [co[0], co[1], co[2]]
        cleaned.append(entry)
    return cleaned, None


def prepare_deform_lattice(objects, resolution, points, interpolation, symmetry, symmetry_plane, apply, bbox_min, bbox_max, name, use_outside, strength, vertex_group):
    if isinstance(objects, str):
        objects = [objects]
    if not isinstance(objects, list) or not objects:
        return None, "objects must be a non-empty list of mesh names"
    if len(objects) > 500:
        return None, "deform_lattice accepts at most 500 objects"
    names = []
    for item in objects:
        cleaned, error = _name(item, "object", required=True)
        if error:
            return None, error
        if cleaned not in names:
            names.append(cleaned)
    if resolution is None:
        res = [4, 4, 4]
    else:
        coords, error = _finite3(resolution, "resolution")
        if error:
            return None, error
        res = []
        for component in coords:
            if int(round(component)) != component:
                return None, "resolution must be three integers"
            count = int(component)
            if count < 2 or count > 12:
                return None, "lattice resolution on each axis must be from 2 to 12"
            res.append(count)
    cleaned_points, error = _prepare_points(points)
    if error:
        return None, error
    kind = (interpolation or "KEY_BSPLINE").strip().upper()
    if kind not in INTERPOLATIONS:
        return None, "interpolation must be one of: %s" % ", ".join(INTERPOLATIONS)
    symmetry, error = _bool(symmetry, "symmetry")
    if error:
        return None, error
    if symmetry_plane is None:
        plane = 0.0
    else:
        if not _is_number(symmetry_plane):
            return None, "symmetry_plane must be a finite world-X value"
        plane = float(symmetry_plane)
    apply, error = _bool(apply, "apply")
    if error:
        return None, error
    low, error = _optional_finite3(bbox_min, "bbox_min")
    if error:
        return None, error
    high, error = _optional_finite3(bbox_max, "bbox_max")
    if error:
        return None, error
    if (low is None) != (high is None):
        return None, "bbox_min and bbox_max must be passed together"
    if low is not None and any(high[i] <= low[i] for i in range(3)):
        return None, "lattice bbox_max must be greater than bbox_min on each axis"
    lattice_name, error = _name(name, "name")
    if error:
        return None, error
    use_outside, error = _bool(use_outside, "use_outside")
    if error:
        return None, error
    if not _is_number(strength) or float(strength) < 0 or float(strength) > 1:
        return None, "strength must be from 0 to 1"
    group, error = _name(vertex_group, "vertex_group")
    if error:
        return None, error
    return {
        "objects": names,
        "resolution": res,
        "points": cleaned_points,
        "interpolation": kind,
        "symmetry": symmetry,
        "symmetry_plane": plane,
        "apply": apply,
        "bbox_min": None if low is None else [low[0], low[1], low[2]],
        "bbox_max": None if high is None else [high[0], high[1], high[2]],
        "name": lattice_name,
        "use_outside": use_outside,
        "strength": float(strength),
        "vertex_group": group,
    }, None


def prepare_edit_panel(obj, select, transform, value, falloff, radius, center, symmetry, symmetry_plane, shrinkwrap_target, shrinkwrap_offset, shrinkwrap_method, smooth, subsurf_levels, weighted_normal, shade_smooth, apply, bevel_segments, extrude_faces):
    obj_name, error = _name(obj, "obj", required=True)
    if error:
        return None, error
    if not isinstance(select, dict) or not select:
        return None, "select must describe a box, sphere, normal, material, or a combination"
    unknown = set(select.keys()) - {"box", "sphere", "normal", "material"}
    if unknown:
        return None, "select has unknown fields: %s" % ", ".join(sorted(unknown))
    cleaned_select = {}
    if "box" in select:
        box = select["box"]
        if not isinstance(box, dict):
            return None, "select.box must be an object with min and max"
        low, error = _finite3(box.get("min"), "select.box.min")
        if error:
            return None, error
        high, error = _finite3(box.get("max"), "select.box.max")
        if error:
            return None, error
        if any(high[i] < low[i] for i in range(3)):
            return None, "select.box max must be greater than or equal to min"
        cleaned_select["box"] = {"min": [low[0], low[1], low[2]], "max": [high[0], high[1], high[2]]}
    if "sphere" in select:
        sphere = select["sphere"]
        if not isinstance(sphere, dict):
            return None, "select.sphere must be an object with center and radius"
        origin, error = _finite3(sphere.get("center"), "select.sphere.center")
        if error:
            return None, error
        radius_s, error = _positive(sphere.get("radius"), "select.sphere.radius")
        if error:
            return None, error
        cleaned_select["sphere"] = {"center": [origin[0], origin[1], origin[2]], "radius": radius_s}
    if "normal" in select:
        normal = select["normal"]
        if not isinstance(normal, dict):
            return None, "select.normal must be an object with direction and optional min_dot"
        direction, error = _finite3(normal.get("direction"), "select.normal.direction")
        if error:
            return None, error
        if _dot(direction, direction) < 1e-12:
            return None, "select.normal.direction must be non-zero"
        min_dot = normal.get("min_dot", 0.5)
        if not _is_number(min_dot) or float(min_dot) < -1 or float(min_dot) > 1:
            return None, "select.normal.min_dot must be from -1 to 1"
        cleaned_select["normal"] = {
            "direction": [direction[0], direction[1], direction[2]],
            "min_dot": float(min_dot),
        }
    if "material" in select:
        material = select["material"]
        if isinstance(material, bool) or not isinstance(material, (str, int)):
            return None, "select.material must be a material name or a slot index"
        if isinstance(material, int) and material < 0:
            return None, "select.material slot index must be >= 0"
        if isinstance(material, str) and not material.strip():
            return None, "select.material name is empty"
        cleaned_select["material"] = material.strip() if isinstance(material, str) else material
    if not cleaned_select:
        return None, "select must include a box, sphere, normal, or material"
    kind = (transform or "").strip().lower()
    if kind not in TRANSFORMS:
        return None, "transform must be one of: %s" % ", ".join(TRANSFORMS)
    cleaned_value = None
    if kind == "translate":
        cleaned_value_t, error = _finite3(value, "value")
        if error:
            return None, "translate value must be a world-space [dx, dy, dz]"
        if any(abs(component) > 100.0 for component in cleaned_value_t):
            return None, "translate value is larger than 100 metres; normalize the scene first"
        cleaned_value = [cleaned_value_t[0], cleaned_value_t[1], cleaned_value_t[2]]
    elif kind == "scale":
        if _is_number(value):
            cleaned_value = float(value)
        else:
            vector, error = _finite3(value, "value")
            if error:
                return None, "scale value must be a number or [sx, sy, sz]"
            cleaned_value = [vector[0], vector[1], vector[2]]
    elif kind in ("inset", "bevel", "extrude"):
        cleaned_value, error = _non_negative(value, "value")
        if error:
            return None, error + " in metres"
        if cleaned_value > 2.0:
            return None, "%s distance is larger than 2 metres; normalize the scene and use a body-scale distance" % kind
    elif kind == "none":
        if value is not None:
            return None, "transform none does not take a value"
    falloff_name = (falloff or "SMOOTH").strip().upper()
    if falloff_name not in FALLOFFS:
        return None, "falloff must be one of: %s" % ", ".join(FALLOFFS)
    if radius is not None:
        radius, error = _non_negative(radius, "radius")
        if error:
            return None, error
    center_v, error = _optional_finite3(center, "center")
    if error:
        return None, error
    symmetry, error = _bool(symmetry, "symmetry")
    if error:
        return None, error
    if symmetry_plane is None:
        plane = 0.0
    elif not _is_number(symmetry_plane):
        return None, "symmetry_plane must be a finite world-X value"
    else:
        plane = float(symmetry_plane)
    target, error = _name(shrinkwrap_target, "shrinkwrap_target")
    if error:
        return None, error
    if not _is_number(shrinkwrap_offset):
        return None, "shrinkwrap_offset must be a finite number"
    if abs(float(shrinkwrap_offset)) > 1.0:
        return None, "shrinkwrap_offset must be within 1 metre"
    method = (shrinkwrap_method or "NEAREST_SURFACEPOINT").strip().upper()
    if method not in SHRINKWRAP_METHODS:
        return None, "shrinkwrap_method must be one of: %s" % ", ".join(SHRINKWRAP_METHODS)
    smooth, error = _bool(smooth, "smooth")
    if error:
        return None, error
    if not isinstance(subsurf_levels, int) or isinstance(subsurf_levels, bool) or subsurf_levels < 0 or subsurf_levels > 4:
        return None, "subsurf_levels must be an integer from 0 to 4"
    weighted_normal, error = _bool(weighted_normal, "weighted_normal")
    if error:
        return None, error
    shade_smooth, error = _bool(shade_smooth, "shade_smooth")
    if error:
        return None, error
    apply, error = _bool(apply, "apply")
    if error:
        return None, error
    if not isinstance(bevel_segments, int) or isinstance(bevel_segments, bool) or bevel_segments < 1 or bevel_segments > 8:
        return None, "bevel_segments must be an integer from 1 to 8"
    extrude_faces, error = _bool(extrude_faces, "extrude_faces")
    if error:
        return None, error
    levels = subsurf_levels
    use_weighted = weighted_normal
    use_shade = shade_smooth
    if smooth:
        if levels == 0:
            levels = 2
        use_weighted = True
        use_shade = True
    return {
        "obj": obj_name,
        "select": cleaned_select,
        "transform": kind,
        "value": cleaned_value,
        "falloff": falloff_name,
        "radius": radius,
        "center": None if center_v is None else [center_v[0], center_v[1], center_v[2]],
        "symmetry": symmetry,
        "symmetry_plane": plane,
        "shrinkwrap_target": target,
        "shrinkwrap_offset": float(shrinkwrap_offset),
        "shrinkwrap_method": method,
        "subsurf_levels": levels,
        "weighted_normal": use_weighted,
        "shade_smooth": use_shade,
        "apply": apply,
        "bevel_segments": bevel_segments,
        "extrude_faces": extrude_faces,
    }, None


def prepare_loft(name, profiles, guide, resolution, profile_resolution, profile_space, mirror_x, subsurf, solidify, bevel, bevel_segments, shade_smooth, weighted_normal, cap):
    object_name, error = _name(name, "name")
    if error:
        return None, error
    _parsed, error = body_parse_profiles(profiles)
    if error:
        return None, error
    if guide is not None:
        if not isinstance(guide, list) or len(guide) < 2:
            return None, "guide must be a list of at least two points"
        if len(guide) > 512:
            return None, "guide has more than 512 points"
        for raw in guide:
            if _as_point(raw) is None:
                return None, "guide points must be 2 or 3 finite numbers"
    if resolution is None:
        resolution = 0
    if not isinstance(resolution, int) or isinstance(resolution, bool) or resolution < 0 or resolution > 256:
        return None, "resolution must be an integer from 0 to 256"
    if profile_resolution is not None:
        if not isinstance(profile_resolution, int) or isinstance(profile_resolution, bool) or profile_resolution < 2 or profile_resolution > 128:
            return None, "profile_resolution must be an integer from 2 to 128"
    space = profile_space
    if space is None:
        space = "section" if guide else "world"
    if not isinstance(space, str) or space.strip().lower() not in ("world", "section"):
        return None, "profile_space must be world or section"
    space = space.strip().lower()
    mirror_x, error = _bool(mirror_x, "mirror_x")
    if error:
        return None, error
    if not isinstance(subsurf, int) or isinstance(subsurf, bool) or subsurf < 0 or subsurf > 4:
        return None, "subsurf must be an integer from 0 to 4"
    solidify, error = _non_negative(solidify, "solidify")
    if error:
        return None, error
    if solidify > 2.0:
        return None, "solidify thickness is larger than 2 metres; pass a body-scale thickness"
    bevel, error = _non_negative(bevel, "bevel")
    if error:
        return None, error
    if bevel > 1.0:
        return None, "bevel width is larger than 1 metre; pass a body-scale width"
    if not isinstance(bevel_segments, int) or isinstance(bevel_segments, bool) or bevel_segments < 1 or bevel_segments > 8:
        return None, "bevel_segments must be an integer from 1 to 8"
    shade_smooth, error = _bool(shade_smooth, "shade_smooth")
    if error:
        return None, error
    weighted_normal, error = _bool(weighted_normal, "weighted_normal")
    if error:
        return None, error
    cap, error = _bool(cap, "cap")
    if error:
        return None, error
    # Run the loft once here so a bad combination fails before Blender is touched
    # and so the addon repeats the same construction.
    preview, loft_error = body_loft_rows(profiles, guide, resolution, profile_resolution, space)
    if loft_error:
        return None, loft_error
    if not preview["rows"] or len(preview["rows"]) < 2:
        return None, "the loft produced fewer than two stations"
    return {
        "name": object_name or "MCP_Loft",
        "profiles": profiles,
        "guide": guide,
        "resolution": resolution,
        "profile_resolution": profile_resolution,
        "profile_space": space,
        "mirror_x": mirror_x,
        "subsurf": subsurf,
        "solidify": solidify,
        "bevel": bevel,
        "bevel_segments": bevel_segments,
        "shade_smooth": shade_smooth,
        "weighted_normal": weighted_normal,
        "cap": cap,
    }, None


def parse_ref_crop(value):
    """Normalized [x0, y0, x1, y1] in 0..1, or pixel [x, y, w, h].

    A 4-list whose values all lie in 0..1, with x1 > x0 and y1 > y0, is a
    normalized top-left box. Any other positive 4-list is pixels. A 1x1 pixel
    crop uses {"x", "y", "w", "h"} so it is not read as the full frame.
    """
    if value is None:
        return None, None
    if isinstance(value, dict):
        if all(key in value for key in ("x0", "y0", "x1", "y1")):
            return _normalized_crop(value["x0"], value["y0"], value["x1"], value["y1"])
        if all(key in value for key in ("x", "y", "w", "h")):
            return _pixel_crop(value["x"], value["y"], value["w"], value["h"])
        return None, "ref_crop object needs x0,y0,x1,y1 or x,y,w,h"
    if isinstance(value, (list, tuple)) and len(value) == 4 and all(_is_number(item) for item in value):
        nums = [float(item) for item in value]
        if all(0.0 <= item <= 1.0 for item in nums) and nums[2] > nums[0] and nums[3] > nums[1]:
            return {
                "mode": "normalized",
                "x0": nums[0],
                "y0": nums[1],
                "x1": nums[2],
                "y1": nums[3],
            }, None
        return _pixel_crop(nums[0], nums[1], nums[2], nums[3])
    return None, "ref_crop must be normalized [x0, y0, x1, y1] or pixel [x, y, w, h]"


def _normalized_crop(x0, y0, x1, y1):
    coords = []
    for item in (x0, y0, x1, y1):
        if not _is_number(item):
            return None, "ref_crop must be finite numbers"
        coords.append(float(item))
    if not all(0.0 <= item <= 1.0 for item in coords) or coords[2] <= coords[0] or coords[3] <= coords[1]:
        return None, "normalized ref_crop must be inside 0..1 with x1 > x0 and y1 > y0"
    return {"mode": "normalized", "x0": coords[0], "y0": coords[1], "x1": coords[2], "y1": coords[3]}, None


def _pixel_crop(x, y, w, h):
    coords = []
    for item in (x, y, w, h):
        if not _is_number(item):
            return None, "ref_crop must be finite numbers"
        coords.append(float(item))
    if coords[0] < 0 or coords[1] < 0 or coords[2] <= 0 or coords[3] <= 0:
        return None, "pixel ref_crop needs x >= 0, y >= 0, w > 0, h > 0"
    if coords[2] > 16000 or coords[3] > 16000:
        return None, "pixel ref_crop is larger than 16000px"
    return {"mode": "pixels", "x": coords[0], "y": coords[1], "w": coords[2], "h": coords[3]}, None


def parse_target_bbox(value):
    if value is None:
        return None, None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None, "target_bbox must be [[x0, y0, z0], [x1, y1, z1]]"
    low, error = _finite3(value[0], "target_bbox min")
    if error:
        return None, error
    high, error = _finite3(value[1], "target_bbox max")
    if error:
        return None, error
    return [[low[0], low[1], low[2]], [high[0], high[1], high[2]]], None


def _round_nums(values, digits):
    return [round(float(item), digits) for item in values]


def _round_tree(value, digits):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return round(float(value), digits)
    if isinstance(value, list):
        return [_round_tree(item, digits) for item in value]
    if isinstance(value, dict):
        return {key: _round_tree(item, digits) for key, item in value.items()}
    return value


def _compact_part(row):
    materials = []
    for slot in row.get("materials") or []:
        name = slot.get("name") if isinstance(slot, dict) else None
        if name and name not in materials:
            materials.append(name)
        if len(materials) >= 4:
            break
    bbox = row.get("bbox_world") or {}
    return {
        "name": row.get("name"),
        "zones": list(row.get("zones") or []),
        "spans": list(row.get("spans") or []),
        "materials": materials,
        "vertices": row.get("vertices"),
        "faces": row.get("faces"),
        "dimensions": _round_nums(row.get("dimensions") or [], 4),
        "bbox_world": {
            "min": _round_nums((bbox.get("min") or []), 4),
            "max": _round_nums((bbox.get("max") or []), 4),
        },
    }


def compact_normalize_report(report, verbose):
    """Drop per-object name dumps unless verbose was requested."""
    if not isinstance(report, dict) or not report.get("ok"):
        return report
    out = dict(report)
    baked = list(out.get("baked_objects") or [])
    matrix_only = list(out.get("matrix_only_objects") or [])
    warnings = list(out.get("warnings") or [])
    cap = 80 if verbose else 8
    if verbose:
        out["baked_objects"] = baked[:cap]
        out["matrix_only_objects"] = matrix_only[:cap]
        out["baked_omitted"] = max(0, len(baked) - cap)
        out["matrix_only_omitted"] = max(0, len(matrix_only) - cap)
    else:
        out.pop("baked_objects", None)
        out.pop("matrix_only_objects", None)
        out["baked_sample"] = baked[:cap]
        out["matrix_only_sample"] = matrix_only[:cap]
        out["baked_omitted"] = max(0, len(baked) - cap)
        out["matrix_only_omitted"] = max(0, len(matrix_only) - cap)
    warn_cap = 12
    out["warnings"] = warnings[:warn_cap]
    out["warnings_omitted"] = max(0, len(warnings) - warn_cap)
    out["detail"] = "full" if verbose else "summary"
    return out


def compact_inspect_report(report, detail, limit):
    """Bound inspect_parts to the requested limit and a short zone summary."""
    if not isinstance(report, dict) or not report.get("ok"):
        return report
    mode = detail if detail in ("summary", "full") else "summary"
    cap = int(limit) if isinstance(limit, int) and limit > 0 else 20
    parts = list(report.get("parts") or [])
    if len(parts) > cap:
        parts = parts[:cap]
    symmetry = report.get("symmetry") or {}
    pairs = list(symmetry.get("pairs") or [])
    on_plane = list(symmetry.get("on_plane") or [])
    unpaired = list(symmetry.get("unpaired") or [])
    pair_cap = 12 if mode == "summary" else cap
    name_cap = 8 if mode == "summary" else cap
    materials = list(report.get("materials") or [])
    materials_sorted = sorted(
        materials,
        key=lambda item: (-int(item.get("objects") or 0), str(item.get("name") or "")),
    )
    mat_cap = 12 if mode == "summary" else min(40, max(cap, 12))
    out = dict(report)
    out["parts"] = [_compact_part(row) for row in parts] if mode == "summary" else parts
    out["part_count_returned"] = len(out["parts"])
    out["detail"] = mode
    out["symmetry"] = {
        "pair_count": len(pairs),
        "on_plane_count": len(on_plane),
        "unpaired_count": len(unpaired),
        "pairs": pairs[:pair_cap],
        "on_plane": on_plane[:name_cap],
        "unpaired": unpaired[:name_cap],
        "pairs_omitted": max(0, len(pairs) - pair_cap),
        "on_plane_omitted": max(0, len(on_plane) - name_cap),
        "unpaired_omitted": max(0, len(unpaired) - name_cap),
    }
    out["materials"] = materials_sorted[:mat_cap]
    out["material_count"] = len(materials)
    out["materials_omitted"] = max(0, len(materials) - mat_cap)
    if mode == "summary":
        out.pop("forward_convention", None)
        if isinstance(out.get("assembly"), dict):
            out["assembly"] = _round_tree(out["assembly"], 4)
    return out


def prepare_compare_views(
    preset, obj, shading, max_size, reference_image, hide_lattices,
    ref_crop=None, target_bbox=None, objects=None, azimuth_deg=None, elevation_deg=None,
    lens_mm=None, camera_direction=None, projection=None, depth=False,
):
    name = (preset or "three_quarter").strip().lower().replace(" ", "_").replace("-", "_").replace("/", "_")
    aliases = {"3_4": "three_quarter", "threequarter": "three_quarter", "3q": "three_quarter", "matched": "matched"}
    name = aliases.get(name, name)
    if name not in COMPARE_PRESETS and name != "matched":
        return None, "preset must be one of: %s" % ", ".join(COMPARE_PRESETS)
    obj_name, error = _name(obj, "obj")
    if error:
        return None, error
    shade = (shading or "clay").strip().lower()
    if shade not in COMPARE_SHADING:
        return None, "shading must be one of: %s" % ", ".join(COMPARE_SHADING)
    if not isinstance(max_size, int) or isinstance(max_size, bool):
        return None, "max_size must be an integer"
    if max_size < 200 or max_size > 1600:
        return None, "max_size must be from 200 to 1600"
    if reference_image is not None:
        if not isinstance(reference_image, str) or not reference_image.strip():
            return None, "reference_image must be a local image path"
        path = reference_image.strip()
        if "://" in path:
            return None, "reference_image must be a local file path, not a URL"
        suffix = path[path.rfind("."):].lower() if "." in path else ""
        if suffix not in IMAGE_EXTENSIONS:
            return None, "reference_image must be an image file (%s)" % ", ".join(IMAGE_EXTENSIONS)
        reference_image = path
    hide_lattices, error = _bool(hide_lattices, "hide_lattices")
    if error:
        return None, error
    crop, error = parse_ref_crop(ref_crop)
    if error:
        return None, error
    box, error = parse_target_bbox(target_bbox)
    if error:
        return None, error
    object_names = None
    if objects is not None:
        if isinstance(objects, str):
            objects = [objects]
        if not isinstance(objects, list) or not objects:
            return None, "objects must be a non-empty list of object names"
        if len(objects) > 200:
            return None, "objects accepts at most 200 names"
        object_names = []
        for item in objects:
            cleaned, error = _name(item, "object", required=True)
            if error:
                return None, error
            if cleaned not in object_names:
                object_names.append(cleaned)
    if azimuth_deg is not None:
        if not _is_number(azimuth_deg):
            return None, "azimuth_deg must be a finite number"
        azimuth_deg = float(azimuth_deg)
    if elevation_deg is not None:
        if not _is_number(elevation_deg) or not -90.0 <= float(elevation_deg) <= 90.0:
            return None, "elevation_deg must be from -90 to 90"
        elevation_deg = float(elevation_deg)
    if lens_mm is not None:
        lens_mm, error = _positive(lens_mm, "lens_mm")
        if error:
            return None, error
        if lens_mm < 1.0 or lens_mm > 500.0:
            return None, "lens_mm must be from 1 to 500"
    direction = None
    if camera_direction is not None:
        direction, error = _finite3(camera_direction, "camera_direction")
        if error:
            return None, error
        if abs(direction[0]) + abs(direction[1]) + abs(direction[2]) < 1e-8:
            return None, "camera_direction must be a non-zero vector"
        direction = [direction[0], direction[1], direction[2]]
    proj = None
    if projection is not None:
        if not isinstance(projection, str):
            return None, "projection must be ORTHO or PERSP"
        proj = projection.strip().upper()
        if proj not in ("ORTHO", "PERSP"):
            return None, "projection must be ORTHO or PERSP"
    elif lens_mm is not None or direction is not None or azimuth_deg is not None or elevation_deg is not None:
        proj = "PERSP" if lens_mm is not None else "ORTHO"
    depth, error = _bool(depth, "depth")
    if error:
        return None, error
    if depth and name == "all" and azimuth_deg is None and elevation_deg is None and direction is None:
        return None, "depth needs one viewpoint: a single preset, azimuth_deg, or camera_direction"
    if (azimuth_deg is not None or elevation_deg is not None or direction is not None) and name == "all":
        name = "matched"
    return {
        "preset": name,
        "obj": obj_name,
        "shading": shade,
        "max_size": max_size,
        "reference_image": reference_image,
        "hide_lattices": hide_lattices,
        "ref_crop": crop,
        "target_bbox": box,
        "objects": object_names,
        "azimuth_deg": azimuth_deg,
        "elevation_deg": elevation_deg,
        "lens_mm": lens_mm,
        "camera_direction": direction,
        "projection": proj,
        "depth": depth,
    }, None
# END surface_math

_BODY_COMPARE_EYE = {
    "front": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    "rear": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "side": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "left": ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "top": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "three_quarter": ((0.85, -1.15, 0.55), (0.0, 0.0, 1.0)),
    "hero": ((0.85, -1.15, 0.55), (0.0, 0.0, 1.0)),
}
_BODY_COMPARE_ALL = ("three_quarter", "side", "front", "rear", "top")


def _body_ensure_object_mode():
    context = bpy.context
    if getattr(context, "mode", "OBJECT") == "OBJECT":
        return None
    try:
        active = context.view_layer.objects.active
        kwargs = {}
        if active is not None:
            kwargs = {"object": active, "active_object": active}
        if hasattr(context, "temp_override") and kwargs:
            with context.temp_override(**kwargs):
                bpy.ops.object.mode_set(mode="OBJECT")
        else:
            bpy.ops.object.mode_set(mode="OBJECT")
    except Exception as exc:
        return "Could not leave edit mode (%s)" % exc
    if getattr(bpy.context, "mode", "OBJECT") != "OBJECT":
        return "Blender is not in Object Mode"
    return None


def _body_single_user(obj):
    data = getattr(obj, "data", None)
    if data is not None and getattr(data, "users", 1) > 1:
        obj.data = data.copy()


def _body_link(obj, sibling=None):
    collection = None
    if sibling is not None:
        users = getattr(sibling, "users_collection", None) or []
        if users:
            collection = users[0]
    if collection is None:
        collection = bpy.context.scene.collection
    try:
        collection.objects.link(obj)
    except RuntimeError:
        bpy.context.scene.collection.objects.link(obj)


def _body_unique_name(base):
    if bpy.data.objects.get(base) is None:
        return base
    index = 1
    while bpy.data.objects.get("%s.%03d" % (base, index)) is not None:
        index += 1
    return "%s.%03d" % (base, index)


def _body_enum_set(owner, attr, candidates):
    prop = owner.bl_rna.properties.get(attr) if hasattr(owner, "bl_rna") else None
    if prop is None or not getattr(prop, "enum_items", None):
        return False
    available = {item.identifier for item in prop.enum_items}
    for name in candidates:
        if name in available:
            setattr(owner, attr, name)
            return True
    return False


def _body_depth(obj, parents):
    depth = 0
    seen = set()
    while obj is not None and obj not in seen and depth < 64:
        seen.add(obj)
        obj = parents.get(obj)
        depth += 1
    return depth


def _body_collect(root_name):
    if root_name:
        root = bpy.data.objects.get(root_name)
        if root is None:
            return None, "Object not found: %s" % root_name
        found = []

        def walk(obj):
            if obj in found or _geom_skip(obj.name):
                return
            found.append(obj)
            for child in obj.children:
                walk(child)

        walk(root)
        return found, None
    found = []
    seen = set()
    meshes = [
        obj for obj in bpy.context.scene.objects
        if obj.type == "MESH" and not _geom_skip(obj.name)
    ]

    def add_chain(obj):
        chain = []
        guard = set()
        while obj is not None and obj not in guard:
            guard.add(obj)
            chain.append(obj)
            obj = obj.parent
        for item in reversed(chain):
            if item in seen or _geom_skip(item.name):
                continue
            seen.add(item)
            found.append(item)

    for mesh in meshes:
        add_chain(mesh)
    return found, None


def _body_mesh_bounds(objects):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    lows = []
    highs = []
    for obj in objects:
        if getattr(obj, "type", None) != "MESH":
            continue
        try:
            evaluated = obj.evaluated_get(depsgraph)
            corners = [evaluated.matrix_world @ mathutils.Vector(corner) for corner in evaluated.bound_box]
        except Exception:
            try:
                corners = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
            except Exception:
                continue
        if not corners:
            continue
        lows.append((
            min(point.x for point in corners),
            min(point.y for point in corners),
            min(point.z for point in corners),
        ))
        highs.append((
            max(point.x for point in corners),
            max(point.y for point in corners),
            max(point.z for point in corners),
        ))
    if not lows:
        return None
    low = (
        min(item[0] for item in lows),
        min(item[1] for item in lows),
        min(item[2] for item in lows),
    )
    high = (
        max(item[0] for item in highs),
        max(item[1] for item in highs),
        max(item[2] for item in highs),
    )
    return low, high


def _body_set_world(obj, matrix):
    obj.delta_location = (0.0, 0.0, 0.0)
    obj.delta_rotation_euler = (0.0, 0.0, 0.0)
    try:
        obj.delta_rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    except Exception:
        pass
    obj.delta_scale = (1.0, 1.0, 1.0)
    obj.matrix_world = matrix.copy()


def _body_transform_mesh(mesh, matrix):
    try:
        mesh.transform(matrix, shape_keys=True)
        return
    except TypeError:
        pass
    mesh.transform(matrix)
    keys = getattr(mesh, "shape_keys", None)
    if not keys:
        return
    for block in list(keys.key_blocks)[1:]:
        for element in block.data:
            element.co = matrix @ element.co


def _body_bake_bones(obj, bake):
    context = bpy.context
    previous = context.view_layer.objects.active
    try:
        context.view_layer.objects.active = obj
        kwargs = {"object": obj, "active_object": obj, "selected_objects": [obj]}
        if hasattr(context, "temp_override"):
            with context.temp_override(**kwargs):
                bpy.ops.object.mode_set(mode="EDIT")
        else:
            bpy.ops.object.mode_set(mode="EDIT")
        scale = bake.to_scale()
        mean = (abs(float(scale.x)) + abs(float(scale.y)) + abs(float(scale.z))) / 3.0 or 1.0
        for bone in obj.data.edit_bones:
            bone.head = bake @ bone.head
            bone.tail = bake @ bone.tail
            if hasattr(bone, "envelope_distance"):
                bone.envelope_distance *= mean
            if hasattr(bone, "bbone_x"):
                bone.bbone_x *= mean
            if hasattr(bone, "bbone_z"):
                bone.bbone_z *= mean
        if hasattr(context, "temp_override"):
            with context.temp_override(**kwargs):
                bpy.ops.object.mode_set(mode="OBJECT")
        else:
            bpy.ops.object.mode_set(mode="OBJECT")
        return True, None
    except Exception as exc:
        return False, "%s: armature scale was left on the object (%s)" % (obj.name, exc)
    finally:
        try:
            if getattr(obj, "mode", "OBJECT") != "OBJECT":
                kwargs = {"object": obj, "active_object": obj}
                if hasattr(context, "temp_override"):
                    with context.temp_override(**kwargs):
                        bpy.ops.object.mode_set(mode="OBJECT")
                else:
                    bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass
        try:
            context.view_layer.objects.active = previous
        except Exception:
            pass


def _body_bake_object(obj, factor, offset, apply_scale, warnings):
    world = obj.matrix_world.copy()
    new_full = mathutils.Matrix.Translation(mathutils.Vector(offset)) @ mathutils.Matrix.Scale(factor, 4) @ world
    if obj.type == "LATTICE" or not apply_scale:
        _body_set_world(obj, new_full)
        return "matrix"
    location, rotation, _scale = new_full.decompose()
    if rotation.magnitude < 1e-8:
        rotation = mathutils.Quaternion((1.0, 0.0, 0.0, 0.0))
    target = mathutils.Matrix.LocRotScale(location, rotation, mathutils.Vector((1.0, 1.0, 1.0)))
    if obj.type == "EMPTY":
        _body_set_world(obj, target)
        return "baked"
    if obj.type not in {"MESH", "CURVE", "SURFACE", "FONT", "ARMATURE"}:
        _body_set_world(obj, new_full)
        return "matrix"
    try:
        bake = target.inverted() @ new_full
    except Exception as exc:
        _body_set_world(obj, new_full)
        warnings.append("%s: kept object scale (%s)" % (obj.name, exc))
        return "matrix"
    linked = getattr(obj, "library", None) is not None or getattr(getattr(obj, "data", None), "library", None) is not None
    if linked:
        _body_set_world(obj, new_full)
        warnings.append("%s: linked datablock, scale left on the object" % obj.name)
        return "matrix"
    if obj.type == "MESH" and obj.data is not None:
        _body_single_user(obj)
        _body_transform_mesh(obj.data, bake)
        _body_set_world(obj, target)
        return "baked"
    if obj.type in {"CURVE", "SURFACE", "FONT"} and obj.data is not None and hasattr(obj.data, "transform"):
        _body_single_user(obj)
        try:
            obj.data.transform(bake)
            _body_set_world(obj, target)
            return "baked"
        except Exception as exc:
            _body_set_world(obj, new_full)
            warnings.append("%s: curve scale left on the object (%s)" % (obj.name, exc))
            return "matrix"
    if obj.type == "ARMATURE" and obj.data is not None:
        ok, message = _body_bake_bones(obj, bake)
        if ok:
            _body_set_world(obj, target)
            return "baked"
        _body_set_world(obj, new_full)
        if message:
            warnings.append(message)
        return "matrix"
    _body_set_world(obj, new_full)
    return "matrix"


def _body_normalize_scene(root, target_length_m, axis, scale_factor, apply_scale, ground, center_xy, verbose=False):
    mode_error = _body_ensure_object_mode()
    if mode_error:
        return {"ok": False, "error": mode_error}
    objects, error = _body_collect(root)
    if error:
        return {"ok": False, "error": error}
    meshes = [obj for obj in objects if obj.type == "MESH"]
    if not meshes:
        return {"ok": False, "error": "no mesh objects to normalize"}
    bounds = _body_mesh_bounds(meshes)
    if bounds is None:
        return {"ok": False, "error": "the meshes have no bounds"}
    unit = float(bpy.context.scene.unit_settings.scale_length or 1.0)
    plan = body_scale_plan(
        bounds[0], bounds[1], axis, target_length_m, scale_factor, unit, ground, center_xy,
    )
    if not plan.get("ok"):
        return {"ok": False, "error": plan.get("error", "could not plan the scale")}
    parents = {obj: obj.parent for obj in objects}
    warnings = []
    constrained = [obj.name for obj in objects if getattr(obj, "constraints", None) and len(obj.constraints)]
    if constrained:
        warnings.append(
            "constraints on %s may override the new transform on the next update"
            % ", ".join(constrained[:8])
        )
    for obj in sorted(objects, key=lambda item: _body_depth(item, parents), reverse=True):
        world = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_parent_inverse = mathutils.Matrix.Identity(4)
        _body_set_world(obj, world)
    baked = []
    matrix_only = []
    for obj in objects:
        try:
            kind = _body_bake_object(obj, plan["factor"], plan["offset"], apply_scale, warnings)
        except Exception as exc:
            warnings.append("%s: %s" % (obj.name, exc))
            kind = "error"
        if kind == "baked":
            baked.append(obj.name)
        else:
            matrix_only.append(obj.name)
    finals = {obj: obj.matrix_world.copy() for obj in objects}
    for obj in sorted(objects, key=lambda item: _body_depth(item, parents)):
        parent = parents.get(obj)
        if parent is None:
            continue
        obj.parent = parent
        obj.matrix_parent_inverse = mathutils.Matrix.Identity(4)
        _body_set_world(obj, finals[obj])
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass
    after_bounds = _body_mesh_bounds(meshes)
    unit_after = float(bpy.context.scene.unit_settings.scale_length or 1.0)
    after = plan["after"]
    if after_bounds is not None:
        after = bounds_report(after_bounds[0], after_bounds[1], unit_after)
    max_scale_error = 0.0
    if apply_scale:
        for obj in meshes:
            try:
                scl = obj.matrix_world.to_scale()
            except Exception:
                continue
            max_scale_error = max(
                max_scale_error,
                abs(float(scl.x) - 1.0),
                abs(float(scl.y) - 1.0),
                abs(float(scl.z) - 1.0),
            )
        if max_scale_error > 1e-3:
            warnings.append(
                "some meshes still have a world scale other than 1 (max error %s); bevel and solidify may not be in metres"
                % max_scale_error
            )
    report = {
        "ok": True,
        "root": root,
        "object_count": len(objects),
        "mesh_count": len(meshes),
        "axis": plan["axis"],
        "scale_factor": plan["factor"],
        "apply_scale": apply_scale,
        "ground": ground,
        "center_xy": center_xy,
        "offset": plan["offset"],
        "unit_scale_meters_per_blender_unit": unit,
        "before": plan["before"],
        "after": after,
        "baked_count": len(baked),
        "matrix_only_count": len(matrix_only),
        "baked_objects": baked,
        "matrix_only_objects": matrix_only,
        "max_world_scale_error": max_scale_error,
        "warnings": warnings,
    }
    return compact_normalize_report(report, bool(verbose))


def _body_object_bbox(obj, depsgraph):
    try:
        evaluated = obj.evaluated_get(depsgraph)
        corners = [evaluated.matrix_world @ mathutils.Vector(corner) for corner in evaluated.bound_box]
    except Exception:
        corners = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
    low = (
        min(point.x for point in corners),
        min(point.y for point in corners),
        min(point.z for point in corners),
    )
    high = (
        max(point.x for point in corners),
        max(point.y for point in corners),
        max(point.z for point in corners),
    )
    return low, high


def _body_poly_counts(mesh):
    tris = quads = ngons = 0
    for poly in mesh.polygons:
        loops = poly.loop_total
        if loops == 3:
            tris += 1
        elif loops == 4:
            quads += 1
        elif loops > 4:
            ngons += 1
    return len(mesh.vertices), len(mesh.polygons), tris, quads, ngons


def _body_boxes_overlap(a_min, a_max, b_min, b_max):
    return all(a_min[i] <= b_max[i] and a_max[i] >= b_min[i] for i in range(3))


def _body_inspect_parts(root, zone, forward_axis, bbox_min, bbox_max, symmetry_axis, symmetry_tol, symmetry_origin, limit, detail="summary"):
    objects, error = _body_collect(root)
    if error:
        return {"ok": False, "error": error}
    meshes = [obj for obj in objects if obj.type == "MESH" and obj.data is not None]
    if not meshes:
        return {"ok": False, "error": "no mesh objects to inspect"}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    unit = float(bpy.context.scene.unit_settings.scale_length or 1.0)
    assembly = _body_mesh_bounds(meshes)
    if assembly is None:
        return {"ok": False, "error": "the meshes have no bounds"}
    center = tuple(0.5 * (assembly[0][i] + assembly[1][i]) for i in range(3))
    dims = tuple(assembly[1][i] - assembly[0][i] for i in range(3))
    length_axis = "xyz"[max(range(3), key=lambda i: abs(dims[i]))]
    tol = symmetry_tol
    if tol is None:
        tol = max(1e-4, 0.005 * max(abs(value) for value in dims))
    origin = 0.0 if symmetry_origin == "world" else center[{"x": 0, "y": 1, "z": 2}[symmetry_axis]]
    zone_info = body_zone_flags(center, center, forward_axis)
    filter_low = None if bbox_min is None else tuple(bbox_min)
    filter_high = None if bbox_max is None else tuple(bbox_max)
    records = []
    counts = {"front": 0, "rear": 0, "left": 0, "right": 0, "top": 0, "bottom": 0}
    materials = {}
    for obj in meshes:
        low, high = _body_object_bbox(obj, depsgraph)
        centroid = tuple(0.5 * (low[i] + high[i]) for i in range(3))
        flags = body_zone_flags(centroid, center, forward_axis)["flags"]
        for flag in flags:
            counts[flag] += 1
        spans = []
        span_tol = max(tol, 1e-6)
        if body_spans(low, high, center, zone_info["forward_index"], span_tol):
            spans.append("front_rear")
        if body_spans(low, high, center, zone_info["right_index"], span_tol):
            spans.append("left_right")
        if body_spans(low, high, center, 2, span_tol):
            spans.append("top_bottom")
        slots = []
        for index, slot in enumerate(obj.material_slots):
            mat = slot.material
            mat_name = None if mat is None else mat.name
            slots.append({"slot": index, "name": mat_name})
            if mat_name:
                materials[mat_name] = materials.get(mat_name, 0) + 1
        verts, faces, tris, quads, ngons = _body_poly_counts(obj.data)
        records.append({
            "name": obj.name,
            "parent": None if obj.parent is None else obj.parent.name,
            "materials": slots,
            "vertices": verts,
            "faces": faces,
            "quads": quads,
            "tris": tris,
            "ngons": ngons,
            "bbox_world": {
                "min": [low[0], low[1], low[2]],
                "max": [high[0], high[1], high[2]],
            },
            "dimensions": [high[0] - low[0], high[1] - low[1], high[2] - low[2]],
            "centroid": [centroid[0], centroid[1], centroid[2]],
            "zones": flags,
            "spans": spans,
            "_low": low,
            "_high": high,
        })
    symmetry = body_symmetry_pairs(
        [
            {"name": row["name"], "centroid": tuple(row["centroid"]), "dimensions": tuple(row["dimensions"])}
            for row in records
        ],
        symmetry_axis,
        origin,
        tol,
    )

    def keep(row):
        if filter_low is not None and not _body_boxes_overlap(row["_low"], row["_high"], filter_low, filter_high):
            return False
        if zone in ("all",):
            return True
        if zone == "custom":
            return filter_low is not None
        if zone in row["zones"]:
            return True
        span_key = {
            "front": "front_rear",
            "rear": "front_rear",
            "left": "left_right",
            "right": "left_right",
            "top": "top_bottom",
            "bottom": "top_bottom",
        }[zone]
        return span_key in row["spans"]

    matched = [row for row in records if keep(row)]
    matched.sort(key=lambda row: row["name"])
    truncated = len(matched) > limit
    shown = []
    for row in matched[:limit]:
        item = dict(row)
        item.pop("_low", None)
        item.pop("_high", None)
        shown.append(item)
    other = {}
    for obj in objects:
        if obj.type != "MESH":
            other[obj.type] = other.get(obj.type, 0) + 1
    report = {
        "ok": True,
        "root": root,
        "zone": zone,
        "forward_axis": forward_axis,
        "forward_convention": "Blender forward is -Y, right is +X, up is +Z. Pass forward_axis when the model faces another way.",
        "centroid": "bbox_center",
        "bounds": "evaluated_bound_box",
        "mesh_count": len(records),
        "matched": len(matched),
        "truncated": truncated,
        "limit": limit,
        "other_types": other,
        "length_axis": length_axis,
        "assembly": bounds_report(assembly[0], assembly[1], unit),
        "unit_scale_meters_per_blender_unit": unit,
        "counts_by_zone": counts,
        "materials": [
            {"name": name, "objects": materials[name]}
            for name in sorted(materials)
        ],
        "symmetry_axis": symmetry_axis,
        "symmetry_origin": origin,
        "symmetry_tol": tol,
        "symmetry": symmetry,
        "parts": shown,
    }
    return compact_inspect_report(report, detail, limit)


def _body_lattice_index(u, v, w, nu, nv):
    return (w * nv + v) * nu + u


def _body_lattice_rest(u, v, w, nu, nv, nw):
    def axis(index, count):
        if count <= 1:
            return 0.0
        return float(index) / float(count - 1) - 0.5
    return mathutils.Vector((axis(u, nu), axis(v, nv), axis(w, nw)))


def _body_move_lattice_points(lat_obj, nu, nv, nw, points, symmetry, plane):
    data = lat_obj.data
    total = nu * nv * nw
    if len(data.points) != total:
        return None, "lattice has %s points, expected %s" % (len(data.points), total)
    matrix = lat_obj.matrix_world.copy()
    try:
        inverse = matrix.inverted()
        linear_inv = matrix.to_3x3().inverted()
    except Exception:
        return None, "lattice matrix is not invertible"
    explicit = set()

    def resolve(entry):
        if "uvw" in entry:
            u, v, w = entry["uvw"]
            if u >= nu or v >= nv or w >= nw:
                return None, "uvw %s is outside the %sx%sx%s lattice" % (entry["uvw"], nu, nv, nw)
            return _body_lattice_index(u, v, w, nu, nv), None
        index = entry["index"]
        if index >= total:
            return None, "lattice index %s is outside the lattice" % index
        return index, None

    for entry in points:
        index, error = resolve(entry)
        if error:
            return None, error
        explicit.add(index)
        point = data.points[index]
        if "offset" in entry:
            if entry["space"] == "local":
                point.co_deform = mathutils.Vector(point.co_deform) + mathutils.Vector(entry["offset"])
            else:
                point.co_deform = mathutils.Vector(point.co_deform) + linear_inv @ mathutils.Vector(entry["offset"])
        elif entry["space"] == "local":
            point.co_deform = mathutils.Vector(entry["co"])
        else:
            point.co_deform = inverse @ mathutils.Vector(entry["co"])
    moved = list(explicit)
    if symmetry:
        for index in list(explicit):
            u = index % nu
            v = (index // nu) % nv
            w = index // (nu * nv)
            mirror_u = nu - 1 - u
            mirror_index = _body_lattice_index(mirror_u, v, w, nu, nv)
            if mirror_index == index:
                rest = _body_lattice_rest(u, v, w, nu, nv, nw)
                co = mathutils.Vector(data.points[index].co_deform)
                data.points[index].co_deform = mathutils.Vector((rest.x, co.y, co.z))
                continue
            if mirror_index in explicit:
                continue
            rest = _body_lattice_rest(u, v, w, nu, nv, nw)
            delta_world = matrix.to_3x3() @ (mathutils.Vector(data.points[index].co_deform) - rest)
            delta_world.x *= -1.0
            mirror_rest = _body_lattice_rest(mirror_u, v, w, nu, nv, nw)
            data.points[mirror_index].co_deform = mirror_rest + linear_inv @ delta_world
            moved.append(mirror_index)
    return moved, None


def _body_deform_lattice(objects, resolution, points, interpolation, symmetry, symmetry_plane, apply, bbox_min, bbox_max, name, use_outside, strength, vertex_group):
    mode_error = _body_ensure_object_mode()
    if mode_error:
        return {"ok": False, "error": mode_error}
    meshes = []
    for obj_name in objects:
        obj = bpy.data.objects.get(obj_name)
        if obj is None:
            return {"ok": False, "error": "Object not found: %s" % obj_name}
        if obj.type != "MESH" or obj.data is None:
            return {"ok": False, "error": "%s is not a mesh" % obj_name}
        meshes.append(obj)
    if vertex_group:
        missing = [obj.name for obj in meshes if obj.vertex_groups.get(vertex_group) is None]
        if missing:
            return {
                "ok": False,
                "error": "vertex group %s is missing on %s" % (vertex_group, ", ".join(missing)),
            }
    if bbox_min is not None:
        low = tuple(bbox_min)
        high = tuple(bbox_max)
    else:
        bounds = _body_mesh_bounds(meshes)
        if bounds is None:
            return {"ok": False, "error": "the meshes have no bounds"}
        low, high = bounds
    if symmetry:
        low, high = body_expand_mirror_x(low, high, symmetry_plane)
    size = [max(high[i] - low[i], 1e-5) for i in range(3)]
    pad = [size[i] * 0.02 for i in range(3)]
    low = tuple(low[i] - pad[i] for i in range(3))
    high = tuple(high[i] + pad[i] for i in range(3))
    center = tuple(0.5 * (low[i] + high[i]) for i in range(3))
    dimensions = tuple(max(high[i] - low[i], 1e-5) for i in range(3))
    nu, nv, nw = resolution
    lattice_data = bpy.data.lattices.new(name or "MCP_Lattice")
    lattice_data.points_u = int(nu)
    lattice_data.points_v = int(nv)
    lattice_data.points_w = int(nw)
    for suffix in ("u", "v", "w"):
        if not _body_enum_set(lattice_data, "interpolation_type_%s" % suffix, [interpolation, "KEY_BSPLINE", "KEY_LINEAR"]):
            bpy.data.lattices.remove(lattice_data)
            return {"ok": False, "error": "this Blender cannot set lattice interpolation %s" % interpolation}
    if hasattr(lattice_data, "use_outside"):
        lattice_data.use_outside = bool(use_outside)
    lattice_obj = bpy.data.objects.new(_body_unique_name(name or "MCP_Lattice"), lattice_data)
    _body_link(lattice_obj, meshes[0])
    lattice_obj.rotation_mode = "XYZ"
    lattice_obj.rotation_euler = (0.0, 0.0, 0.0)
    lattice_obj.location = mathutils.Vector(center)
    lattice_obj.scale = (1.0, 1.0, 1.0)
    try:
        bpy.context.view_layer.update()
        lattice_obj.dimensions = mathutils.Vector(dimensions)
        bpy.context.view_layer.update()
    except Exception:
        lattice_obj.scale = mathutils.Vector(dimensions)
        try:
            bpy.context.view_layer.update()
        except Exception:
            pass
    moved, move_error = _body_move_lattice_points(
        lattice_obj, nu, nv, nw, points or [], symmetry, symmetry_plane,
    )
    if move_error:
        _geom_delete_object(lattice_obj)
        return {"ok": False, "error": move_error}
    modifiers = []
    created = []
    try:
        for obj in meshes:
            modifier = obj.modifiers.new("MCP Lattice", "LATTICE")
            modifier.object = lattice_obj
            if hasattr(modifier, "strength"):
                modifier.strength = strength
            if vertex_group and hasattr(modifier, "vertex_group"):
                modifier.vertex_group = vertex_group
            modifiers.append({"object": obj.name, "modifier": modifier.name})
            created.append((obj, modifier.name))
    except Exception as exc:
        for obj, modifier_name in created:
            found = obj.modifiers.get(modifier_name)
            if found is not None:
                obj.modifiers.remove(found)
        _geom_delete_object(lattice_obj)
        return {"ok": False, "error": "could not add the lattice modifier (%s)" % exc}
    applied = False
    apply_errors = []
    if apply:
        for obj, modifier_name in created:
            err = _geom_apply_modifier(obj, modifier_name)
            if err:
                apply_errors.append("%s: %s" % (obj.name, err))
        if not apply_errors:
            applied = True
            _geom_delete_object(lattice_obj)
    return {
        "ok": True,
        "lattice": None if applied else lattice_obj.name,
        "resolution": [nu, nv, nw],
        "interpolation": interpolation,
        "symmetry": symmetry,
        "symmetry_plane": symmetry_plane,
        "use_outside": bool(use_outside),
        "strength": strength,
        "applied": applied,
        "objects": modifiers,
        "points_moved": len(moved or []),
        "bbox_world": {"min": list(low), "max": list(high)},
        "warnings": apply_errors,
        "note": (
            "The lattice is non-destructive until apply is true. "
            "Symmetry mirrors control points across world X and expands the cage so both sides are covered."
            if symmetry else
            "The lattice deforms vertices inside its cage. use_outside is false, so the rest of each mesh stays put."
        ),
    }


def _body_material_index(obj, material):
    if material is None:
        return None, None
    if isinstance(material, int):
        if material >= len(obj.material_slots):
            return None, "material slot %s does not exist on %s" % (material, obj.name)
        return material, None
    for index, slot in enumerate(obj.material_slots):
        if slot.material and slot.material.name == material:
            return index, None
    return None, "material %s is not on %s" % (material, obj.name)


def _body_select_verts(bm, world, matrix, select, material_index):
    count = len(world)
    mask = [True] * count
    if "box" in select:
        low = select["box"]["min"]
        high = select["box"]["max"]
        for index, point in enumerate(world):
            if not all(low[axis] <= point[axis] <= high[axis] for axis in range(3)):
                mask[index] = False
    if "sphere" in select:
        origin = select["sphere"]["center"]
        limit = select["sphere"]["radius"] ** 2
        for index, point in enumerate(world):
            if not mask[index]:
                continue
            dist = sum((point[axis] - origin[axis]) ** 2 for axis in range(3))
            if dist > limit:
                mask[index] = False
    if "normal" in select or material_index is not None:
        direction = None
        min_dot = 0.5
        if "normal" in select:
            direction = mathutils.Vector(select["normal"]["direction"])
            if direction.length < 1e-12:
                return None, "select.normal.direction must be non-zero"
            direction.normalize()
            min_dot = select["normal"]["min_dot"]
        normal_matrix = matrix.inverted().transposed().to_3x3()
        matched = [False] * count
        for face in bm.faces:
            ok = True
            if direction is not None:
                normal = normal_matrix @ face.normal
                if normal.length < 1e-12 or direction.dot(normal.normalized()) < min_dot:
                    ok = False
            if ok and material_index is not None and face.material_index != material_index:
                ok = False
            if not ok:
                continue
            for vert in face.verts:
                matched[vert.index] = True
        for index in range(count):
            mask[index] = mask[index] and matched[index]
    return [index for index, keep in enumerate(mask) if keep], None


def _body_weights(world, selected, radius, falloff):
    weights = [0.0] * len(world)
    for index in selected:
        weights[index] = 1.0
    if radius is None or radius <= 0 or not selected:
        return weights
    cell = float(radius)
    buckets = {}
    chosen = []
    for index in selected:
        chosen.append(world[index])
        key = tuple(int(math.floor(world[index][axis] / cell)) for axis in range(3))
        buckets.setdefault(key, []).append(len(chosen) - 1)
    for index, point in enumerate(world):
        if weights[index] >= 1.0:
            continue
        key = tuple(int(math.floor(point[axis] / cell)) for axis in range(3))
        best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for other_index in buckets.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                        other = chosen[other_index]
                        dist = math.sqrt(sum((point[axis] - other[axis]) ** 2 for axis in range(3)))
                        if best is None or dist < best:
                            best = dist
        if best is None:
            continue
        weights[index] = body_falloff_weight(best, radius, falloff)
    return weights


def _body_average_scale(matrix):
    scale = matrix.to_scale()
    mean = (abs(float(scale.x)) + abs(float(scale.y)) + abs(float(scale.z))) / 3.0
    return mean or 1.0


def _body_bmesh_bevel(bm, edges, offset, segments):
    import bmesh
    kwargs = {
        "geom": edges,
        "offset": float(offset),
        "offset_type": "OFFSET",
        "segments": int(segments),
        "profile": 0.5,
        "clamp_overlap": True,
    }
    try:
        return bmesh.ops.bevel(bm, affect="EDGES", **kwargs)
    except TypeError:
        return bmesh.ops.bevel(bm, vertex_only=False, **kwargs)


def _body_world_normal(vert, normal_matrix):
    normal = normal_matrix @ vert.normal
    if normal.length < 1e-12:
        return None
    normal.normalize()
    return normal


def _body_expand_symmetric(world, selected, plane, tol):
    flags = [(1.0, 0.0, 0.0) if index in selected else None for index in range(len(world))]
    flags = body_symmetrize_displacements(world, flags, plane, tol)
    return {index for index, flag in enumerate(flags) if flag is not None}


def _body_apply_field(bm, world, disps, inverse):
    changed = 0
    bm.verts.ensure_lookup_table()
    for index, disp in enumerate(disps):
        if disp is None:
            continue
        if abs(disp[0]) + abs(disp[1]) + abs(disp[2]) <= 0.0:
            continue
        moved = mathutils.Vector((
            world[index][0] + disp[0],
            world[index][1] + disp[1],
            world[index][2] + disp[2],
        ))
        bm.verts[index].co = inverse @ moved
        changed += 1
    return changed


def _body_shade_smooth(obj):
    mesh = obj.data
    # Polygon smooth flags. Blender 4.1 removed the mesh auto-smooth property.
    if hasattr(mesh, "shade_smooth"):
        try:
            mesh.shade_smooth()
            return
        except Exception:
            pass
    for poly in mesh.polygons:
        poly.use_smooth = True
    mesh.update()


def _body_add_subsurf(obj, levels):
    modifier = obj.modifiers.new("MCP Subsurf", "SUBSURF")
    modifier.levels = int(levels)
    modifier.render_levels = int(levels)
    return modifier.name


def _body_add_weighted(obj):
    modifier = obj.modifiers.new("MCP Weighted Normal", "WEIGHTED_NORMAL")
    if hasattr(modifier, "keep_sharp"):
        modifier.keep_sharp = True
    return modifier.name


def _body_add_shrinkwrap(obj, target, offset, method, group_name):
    modifier = obj.modifiers.new("MCP Shrinkwrap", "SHRINKWRAP")
    modifier.target = target
    _body_enum_set(modifier, "wrap_method", [method, "NEAREST_SURFACEPOINT"])
    if hasattr(modifier, "offset"):
        modifier.offset = float(offset)
    if method == "PROJECT":
        for axis_name in ("use_project_x", "use_project_y", "use_project_z"):
            if hasattr(modifier, axis_name):
                setattr(modifier, axis_name, True)
        if hasattr(modifier, "use_positive_direction"):
            modifier.use_positive_direction = True
        if hasattr(modifier, "use_negative_direction"):
            modifier.use_negative_direction = True
    _body_enum_set(modifier, "wrap_mode", ["OUTSIDE", "ON_SURFACE", "ABOVE_SURFACE"])
    if group_name and hasattr(modifier, "vertex_group"):
        modifier.vertex_group = group_name
    return modifier.name


def _body_layer_weights(bm, layer):
    bm.verts.ensure_lookup_table()
    weights = []
    for vert in bm.verts:
        stored = float(vert[layer])
        if stored < 0.0:
            weights.append(0.0)
        elif stored == 0.0:
            weights.append(1.0)
        else:
            weights.append(max(0.0, min(1.0, stored)))
    bm.verts.layers.float.remove(layer)
    return weights


def _body_weights_to_group(obj, weights):
    group = obj.vertex_groups.new(name="MCP_Panel")
    for index, weight in enumerate(weights):
        if weight > 0.0:
            group.add([index], weight, "REPLACE")
    return group.name


def _body_edit_panel(obj, select, transform, value, falloff, radius, center, symmetry, symmetry_plane, shrinkwrap_target, shrinkwrap_offset, shrinkwrap_method, subsurf_levels, weighted_normal, shade_smooth, apply, bevel_segments, extrude_faces):
    import bmesh
    mode_error = _body_ensure_object_mode()
    if mode_error:
        return {"ok": False, "error": mode_error}
    target_obj = bpy.data.objects.get(obj)
    if target_obj is None:
        return {"ok": False, "error": "Object not found: %s" % obj}
    if target_obj.type != "MESH" or target_obj.data is None:
        return {"ok": False, "error": "edit_panel edits mesh objects only"}
    if getattr(target_obj, "library", None) is not None or getattr(target_obj.data, "library", None) is not None:
        return {"ok": False, "error": "%s is linked and cannot be edited" % target_obj.name}
    if target_obj.data.shape_keys is not None:
        return {
            "ok": False,
            "error": "%s has shape keys. Apply or remove them before edit_panel so the edit cannot destroy them." % target_obj.name,
        }
    if any(mod.type == "MULTIRES" for mod in target_obj.modifiers):
        return {"ok": False, "error": "%s has a Multires modifier. edit_panel will not rewrite it." % target_obj.name}
    wrap_target = None
    if shrinkwrap_target:
        wrap_target = bpy.data.objects.get(shrinkwrap_target)
        if wrap_target is None or wrap_target.type != "MESH":
            return {"ok": False, "error": "shrinkwrap target %s is not a mesh" % shrinkwrap_target}
    material_index, material_error = _body_material_index(target_obj, select.get("material"))
    if material_error:
        return {"ok": False, "error": material_error}
    _body_single_user(target_obj)
    matrix = target_obj.matrix_world.copy()
    try:
        inverse = matrix.inverted()
    except Exception:
        return {"ok": False, "error": "object matrix is not invertible"}
    bm = bmesh.new()
    bm.from_mesh(target_obj.data)
    try:
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        world = []
        for vert in bm.verts:
            co = matrix @ vert.co
            world.append((float(co.x), float(co.y), float(co.z)))
        if not world:
            return {"ok": False, "error": "%s has no vertices" % target_obj.name}
        selected, sel_error = _body_select_verts(bm, world, matrix, select, material_index)
        if sel_error:
            return {"ok": False, "error": sel_error}
        if not selected:
            return {"ok": False, "error": "selection is empty; widen the box, sphere, normal, or material"}
        before = bounds_report(
            (
                min(point[0] for point in world),
                min(point[1] for point in world),
                min(point[2] for point in world),
            ),
            (
                max(point[0] for point in world),
                max(point[1] for point in world),
                max(point[2] for point in world),
            ),
            float(bpy.context.scene.unit_settings.scale_length or 1.0),
        )
        if radius is None and selected:
            picked = [world[index] for index in selected]
            diagonal = math.sqrt(sum(
                (max(point[axis] for point in picked) - min(point[axis] for point in picked)) ** 2
                for axis in range(3)
            ))
            radius = 0.2 * diagonal
        weights = _body_weights(world, selected, radius or 0.0, falloff)
        plane_tol = max(1e-5, (radius or 0.0) * 1e-4)
        core = {index for index, weight in enumerate(weights) if weight >= 1.0 - 1e-8}
        topology = transform in ("inset", "bevel") or (transform == "extrude" and extrude_faces)
        if symmetry and core and topology:
            core = _body_expand_symmetric(world, core, symmetry_plane, plane_tol)
            selected = sorted(core)
        layer = bm.verts.layers.float.new("mcp_panel")
        for index, vert in enumerate(bm.verts):
            if index in core:
                vert[layer] = 1.0
            elif weights[index] > 0.0:
                vert[layer] = weights[index]
            else:
                vert[layer] = -1.0
        changed = 0
        normal_matrix = matrix.inverted().transposed().to_3x3()
        if transform in ("translate", "scale") or (transform == "extrude" and not extrude_faces):
            if center is None:
                pts = [world[index] for index in core] or [world[index] for index, weight in enumerate(weights) if weight > 0]
                pivot = tuple(sum(point[axis] for point in pts) / float(len(pts)) for axis in range(3)) if pts else (0.0, 0.0, 0.0)
            else:
                pivot = tuple(center)
            disps = [None] * len(world)
            for index, weight in enumerate(weights):
                if weight <= 0.0:
                    continue
                if transform == "translate":
                    disps[index] = (value[0] * weight, value[1] * weight, value[2] * weight)
                elif transform == "scale":
                    disps[index] = body_scale_displacement(world[index], pivot, value, weight)
                else:
                    normal = _body_world_normal(bm.verts[index], normal_matrix)
                    if normal is None:
                        continue
                    disps[index] = (normal.x * value * weight, normal.y * value * weight, normal.z * value * weight)
            if symmetry:
                disps = body_symmetrize_displacements(world, disps, symmetry_plane, plane_tol)
            changed = _body_apply_field(bm, world, disps, inverse)
        elif transform == "extrude":
            for index, weight in enumerate(weights):
                if weight <= 0.0 or weight >= 1.0:
                    continue
                normal = _body_world_normal(bm.verts[index], normal_matrix)
                if normal is None:
                    continue
                moved = mathutils.Vector(world[index]) + normal * (value * weight)
                bm.verts[index].co = inverse @ moved
                changed += 1
            faces = [
                face for face in bm.faces
                if face.verts and all(vert.index in core for vert in face.verts)
            ]
            if not faces:
                return {"ok": False, "error": "extrude needs at least one fully selected face, or extrude_faces false"}
            extruded = bmesh.ops.extrude_face_region(bm, geom=faces)
            bm.normal_update()
            for element in extruded.get("geom", []):
                if not isinstance(element, bmesh.types.BMVert):
                    continue
                normal = _body_world_normal(element, normal_matrix)
                if normal is None:
                    normal = mathutils.Vector((0.0, 0.0, 1.0))
                world_co = matrix @ element.co
                element.co = inverse @ (world_co + normal * value)
                changed += 1
        elif transform == "inset":
            faces = [
                face for face in bm.faces
                if face.verts and all(vert.index in core for vert in face.verts)
            ]
            if not faces:
                return {"ok": False, "error": "inset needs at least one fully selected face"}
            local = float(value) / _body_average_scale(matrix)
            try:
                bmesh.ops.inset_region(
                    bm,
                    faces=faces,
                    thickness=local,
                    depth=0.0,
                    use_even_offset=True,
                    use_interpolate=True,
                )
            except TypeError:
                bmesh.ops.inset_region(
                    bm,
                    faces=faces,
                    thickness=local,
                    depth=0.0,
                    use_even_offset=True,
                )
            changed = len(faces)
        elif transform == "bevel":
            edges = [
                edge for edge in bm.edges
                if all(vert.index in core for vert in edge.verts)
            ]
            if not edges:
                return {"ok": False, "error": "bevel needs at least one fully selected edge"}
            local = float(value) / _body_average_scale(matrix)
            _body_bmesh_bevel(bm, edges, local, bevel_segments)
            changed = len(edges)
        bm.normal_update()
        if wrap_target is not None:
            group_weights = _body_layer_weights(bm, layer)
        else:
            group_weights = None
            bm.verts.layers.float.remove(layer)
        bm.to_mesh(target_obj.data)
        target_obj.data.update()
    except Exception as exc:
        return {"ok": False, "error": "edit failed before writing (%s). Mesh left unchanged." % exc}
    finally:
        bm.free()
    group_name = None
    group_warning = None
    if group_weights is not None:
        try:
            group_name = _body_weights_to_group(target_obj, group_weights)
        except Exception as exc:
            group_warning = "shrinkwrap vertex group was not created (%s)" % exc
    modifiers = []
    if shade_smooth:
        _body_shade_smooth(target_obj)
    if wrap_target is not None and group_name:
        modifiers.append(_body_add_shrinkwrap(
            target_obj, wrap_target, shrinkwrap_offset, shrinkwrap_method, group_name,
        ))
    if subsurf_levels:
        modifiers.append(_body_add_subsurf(target_obj, subsurf_levels))
    if weighted_normal:
        modifiers.append(_body_add_weighted(target_obj))
    applied_mods = []
    apply_errors = []
    if apply:
        for modifier_name in list(modifiers):
            err = _geom_apply_modifier(target_obj, modifier_name)
            if err:
                apply_errors.append("%s: %s" % (modifier_name, err))
            else:
                applied_mods.append(modifier_name)
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass
    after_bounds = _body_mesh_bounds([target_obj])
    after = None
    if after_bounds is not None:
        after = bounds_report(
            after_bounds[0], after_bounds[1], float(bpy.context.scene.unit_settings.scale_length or 1.0),
        )
    return {
        "ok": True,
        "object": target_obj.name,
        "transform": transform,
        "falloff": falloff,
        "radius": radius,
        "selected_vertices": len(selected),
        "changed_vertices": changed,
        "symmetry": symmetry,
        "modifiers": modifiers,
        "applied_modifiers": applied_mods,
        "shade_smooth": shade_smooth,
        "bbox_before": before,
        "bbox_after": after,
        "warnings": ([group_warning] if group_warning else []) + apply_errors,
        "note": (
            "translate, scale, and extrude use proportional falloff. "
            "inset and bevel edit the fully selected faces and edges at full width."
        ),
    }


def _body_loft_profile(name, profiles, guide, resolution, profile_resolution, profile_space, mirror_x, subsurf, solidify, bevel, bevel_segments, shade_smooth, weighted_normal, cap):
    import bmesh
    mode_error = _body_ensure_object_mode()
    if mode_error:
        return {"ok": False, "error": mode_error}
    preview, error = body_loft_rows(profiles, guide, resolution, profile_resolution, profile_space)
    if error:
        return {"ok": False, "error": error}
    rows = preview["rows"]
    closed = preview["closed"]
    if len(rows) < 2:
        return {"ok": False, "error": "the loft produced fewer than two stations"}
    bm = bmesh.new()
    try:
        created = []
        for row in rows:
            verts = []
            for point in row:
                x, y, z = float(point[0]), float(point[1]), float(point[2])
                if mirror_x and abs(x) <= 1e-5:
                    x = 0.0
                verts.append(bm.verts.new((x, y, z)))
            created.append(verts)
        bm.verts.ensure_lookup_table()
        width = len(created[0])
        for i in range(len(created) - 1):
            for j in range(width - 1):
                try:
                    bm.faces.new((created[i][j], created[i][j + 1], created[i + 1][j + 1], created[i + 1][j]))
                except ValueError:
                    pass
            if closed and width > 2:
                try:
                    bm.faces.new((created[i][width - 1], created[i][0], created[i + 1][0], created[i + 1][width - 1]))
                except ValueError:
                    pass
        capped = False
        if cap and closed:
            for row, flip in ((created[0], True), (created[-1], False)):
                center = mathutils.Vector((0.0, 0.0, 0.0))
                for vert in row:
                    center += vert.co
                center /= float(len(row))
                hub = bm.verts.new(center)
                for j in range(len(row)):
                    a = row[j]
                    b = row[(j + 1) % len(row)]
                    try:
                        if flip:
                            bm.faces.new((b, a, hub))
                        else:
                            bm.faces.new((a, b, hub))
                    except ValueError:
                        pass
            capped = True
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.normal_update()
        if not bm.faces:
            return {"ok": False, "error": "the loft did not produce any faces"}
        mesh = bpy.data.meshes.new(name or "MCP_Loft")
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    obj = bpy.data.objects.new(_body_unique_name(name or "MCP_Loft"), mesh)
    _body_link(obj)
    obj.location = (0.0, 0.0, 0.0)
    obj.rotation_euler = (0.0, 0.0, 0.0)
    obj.scale = (1.0, 1.0, 1.0)
    if shade_smooth:
        _body_shade_smooth(obj)
    modifiers = []
    if mirror_x:
        modifier = obj.modifiers.new("MCP Mirror", "MIRROR")
        modifier.use_axis[0] = True
        modifier.use_axis[1] = False
        modifier.use_axis[2] = False
        if hasattr(modifier, "use_clip"):
            modifier.use_clip = True
        if hasattr(modifier, "use_mirror_merge"):
            modifier.use_mirror_merge = True
        if hasattr(modifier, "merge_threshold"):
            modifier.merge_threshold = 1e-4
        if hasattr(modifier, "use_bisect_axis"):
            modifier.use_bisect_axis[0] = True
        if hasattr(modifier, "use_bisect_flip_axis"):
            modifier.use_bisect_flip_axis[0] = False
        modifiers.append(modifier.name)
    if solidify > 0:
        modifier = obj.modifiers.new("MCP Solidify", "SOLIDIFY")
        modifier.thickness = float(solidify)
        if hasattr(modifier, "offset"):
            modifier.offset = 0.0
        if hasattr(modifier, "use_even_offset"):
            modifier.use_even_offset = True
        modifiers.append(modifier.name)
    if bevel > 0:
        modifier = obj.modifiers.new("MCP Bevel", "BEVEL")
        modifier.width = float(bevel)
        if hasattr(modifier, "segments"):
            modifier.segments = int(bevel_segments)
        _body_enum_set(modifier, "affect", ["EDGES"])
        _body_enum_set(modifier, "limit_method", ["ANGLE"])
        if hasattr(modifier, "angle_limit"):
            modifier.angle_limit = math.radians(40.0)
        modifiers.append(modifier.name)
    if subsurf > 0:
        modifiers.append(_body_add_subsurf(obj, subsurf))
    if weighted_normal:
        modifiers.append(_body_add_weighted(obj))
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass
    bounds = _body_mesh_bounds([obj])
    report = None
    if bounds is not None:
        report = bounds_report(bounds[0], bounds[1], float(bpy.context.scene.unit_settings.scale_length or 1.0))
    return {
        "ok": True,
        "object": obj.name,
        "vertices": len(mesh.vertices),
        "faces": len(mesh.polygons),
        "stations": len(rows),
        "profile_vertices": len(rows[0]),
        "closed": closed,
        "capped": capped,
        "profile_space": preview["profile_space"],
        "mirror_x": mirror_x,
        "modifiers": modifiers,
        "shade_smooth": shade_smooth,
        "bbox_world": report,
        "origin": [0.0, 0.0, 0.0],
        "note": (
            "Vertices are in world space and the object scale is 1, so solidify, bevel, and subsurf "
            "distances are metres after normalize_scene. mirror_x clips and bisects on world X."
        ),
    }


def _body_png(pixels):
    import numpy as np
    height, width = int(pixels.shape[0]), int(pixels.shape[1])
    flat = np.asarray(pixels, dtype=np.float32).reshape(-1)
    image = bpy.data.images.new(".mcp_compare", width, height, alpha=True)
    path = os.path.join(tempfile.gettempdir(), "mcp_compare_%s.png" % uuid.uuid4().hex)
    try:
        image.pixels.foreach_set(flat)
        image.filepath_raw = path
        image.file_format = "PNG"
        image.save()
        with open(path, "rb") as handle:
            data = handle.read()
    finally:
        bpy.data.images.remove(image)
        try:
            os.remove(path)
        except OSError:
            pass
    return base64.b64encode(data).decode("ascii"), width, height


def _body_resize(pixels, dst_w, dst_h):
    import numpy as np
    src_h, src_w = int(pixels.shape[0]), int(pixels.shape[1])
    if src_w == dst_w and src_h == dst_h:
        return pixels
    ys = np.linspace(0, src_h - 1, dst_h).astype(np.int32)
    xs = np.linspace(0, src_w - 1, dst_w).astype(np.int32)
    return np.ascontiguousarray(pixels[ys][:, xs])


def _body_draw_pixels(space, region, view_matrix, window_matrix, size):
    import gpu
    import numpy as np
    offscreen = gpu.types.GPUOffScreen(size, size)
    try:
        offscreen.draw_view3d(
            bpy.context.scene,
            bpy.context.view_layer,
            space,
            region,
            view_matrix,
            window_matrix,
            do_color_management=True,
        )
        buf = offscreen.texture_color.read()
    finally:
        offscreen.free()
    buf.dimensions = size * size * 4
    pixels = np.asarray(buf, dtype=np.float32).reshape(size, size, 4) / 255.0
    encoded, width, height = _body_png(pixels)
    return encoded, pixels, width, height


def _body_pick_matcap():
    prefs = getattr(bpy.context, "preferences", None)
    if prefs is None:
        return None
    lights = [sl for sl in prefs.studio_lights if getattr(sl, "type", None) == "MATCAP"]
    if not lights:
        return None
    for token in ("clay", "ceramic", "studio", "brown"):
        for sl in lights:
            if token in sl.name.lower():
                return sl.name
    return lights[0].name


def _body_enum_assign(obj, attr, candidates, saved):
    prop = obj.bl_rna.properties.get(attr) if hasattr(obj, "bl_rna") else None
    available = None
    if prop is not None and getattr(prop, "enum_items", None):
        available = {item.identifier for item in prop.enum_items}
    for name in candidates:
        if available is not None and name not in available:
            continue
        _geom_set_attr(obj, attr, name, saved)
        return


def _body_apply_shading(space, shading, saved):
    shade = space.shading
    overlay = space.overlay
    _geom_set_attr(shade, "type", "SOLID", saved)
    if shading == "matcap":
        _geom_set_attr(shade, "light", "MATCAP", saved)
        matcap = _body_pick_matcap()
        if matcap:
            _geom_set_attr(shade, "studio_light", matcap, saved)
    else:
        _geom_set_attr(shade, "light", "STUDIO", saved)
        _geom_set_attr(shade, "color_type", "SINGLE", saved)
        _geom_set_attr(shade, "single_color", (0.78, 0.76, 0.72), saved)
        _geom_set_attr(shade, "show_cavity", True, saved)
        _body_enum_assign(shade, "cavity_type", ["BOTH", "WORLD", "SCREEN"], saved)
    _geom_set_attr(shade, "show_xray", False, saved)
    _geom_set_attr(shade, "show_shadows", False, saved)
    _geom_set_attr(shade, "show_backface_culling", False, saved)
    for attr in (
        "show_floor", "show_ortho_grid", "show_axis_x", "show_axis_y", "show_axis_z",
        "show_cursor", "show_extras", "show_relationship_lines", "show_bones", "show_outline_selected",
    ):
        _geom_set_attr(overlay, attr, False, saved)
    wires = shading in ("wire", "solid_wire")
    _geom_set_attr(overlay, "show_overlays", True if wires else False, saved)
    _geom_set_attr(overlay, "show_wireframes", wires, saved)
    if wires:
        _geom_set_attr(overlay, "wireframe_threshold", 1.0, saved)
        _geom_set_attr(overlay, "wireframe_opacity", 0.45, saved)


def _body_load_reference(path):
    if not isinstance(path, str) or "://" in path:
        return None, "reference_image must be a local file path"
    suffix = os.path.splitext(path)[1].lower()
    if suffix not in IMAGE_EXTENSIONS:
        return None, "reference_image must be an image file"
    if not os.path.isfile(path):
        return None, "reference image not found: %s" % path
    if os.path.getsize(path) > 40 * 1024 * 1024:
        return None, "reference image is larger than 40 MB"
    import numpy as np
    image = bpy.data.images.load(path, check_existing=False)
    try:
        width, height = int(image.size[0]), int(image.size[1])
        if width < 1 or height < 1 or width * height > 16000000:
            return None, "reference image dimensions are not usable"
        buf = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(buf)
        return {"pixels": buf.reshape(height, width, 4), "width": width, "height": height}, None
    finally:
        bpy.data.images.remove(image)


def _body_contact_sheet(buffers, reference, size):
    import numpy as np
    ref_h = size
    ref_w = max(1, int(round(ref_h * (reference["width"] / float(reference["height"])))))
    ref = _body_resize(reference["pixels"], ref_w, ref_h)
    gap = 8
    sheet_w = ref_w + gap + len(buffers) * size + gap * max(0, len(buffers) - 1)
    sheet_h = size
    canvas = np.full((sheet_h, sheet_w, 4), 0.16, dtype=np.float32)
    canvas[:, :, 3] = 1.0
    canvas[:, 0:ref_w, :] = ref
    cursor = ref_w + gap
    for buf in buffers:
        canvas[:, cursor:cursor + size, :] = buf
        cursor += size + gap
    if sheet_w > 4096:
        canvas = _body_resize(canvas, 4096, max(1, int(round(sheet_h * (4096.0 / sheet_w)))))
    encoded, width, height = _body_png(canvas)
    return {"png_base64": encoded, "width": width, "height": height, "views": len(buffers)}


def _body_crop_reference(reference, crop):
    """Crop in top-left image space. The pixel buffer is stored bottom-up."""
    import numpy as np
    if not crop:
        return reference
    pixels = reference["pixels"]
    height = int(reference["height"])
    width = int(reference["width"])
    if crop.get("mode") == "pixels":
        x0 = int(math.floor(float(crop["x"])))
        y0 = int(math.floor(float(crop["y"])))
        x1 = x0 + max(1, int(math.ceil(float(crop["w"]))))
        y1 = y0 + max(1, int(math.ceil(float(crop["h"]))))
    else:
        x0 = int(math.floor(float(crop["x0"]) * width))
        x1 = int(math.ceil(float(crop["x1"]) * width))
        y0 = int(math.floor(float(crop["y0"]) * height))
        y1 = int(math.ceil(float(crop["y1"]) * height))
    x0 = max(0, min(width - 1, x0))
    x1 = max(x0 + 1, min(width, x1))
    y0 = max(0, min(height - 1, y0))
    y1 = max(y0 + 1, min(height, y1))
    row0 = max(0, min(height - 1, height - y1))
    row1 = max(row0 + 1, min(height, height - y0))
    cropped = np.ascontiguousarray(pixels[row0:row1, x0:x1, :])
    return {"pixels": cropped, "width": int(cropped.shape[1]), "height": int(cropped.shape[0])}


def _body_frame_points(targets, depsgraph, target_bbox):
    if target_bbox:
        low, high = target_bbox
        corners = []
        for x in (low[0], high[0]):
            for y in (low[1], high[1]):
                for z in (low[2], high[2]):
                    corners.append(mathutils.Vector((float(x), float(y), float(z))))
        return corners
    return _geom_bound_points(targets, depsgraph)


def _body_eye_direction(azimuth_deg, elevation_deg, camera_direction):
    """Direction from the framed centre toward the camera.

    Azimuth 0 is the front view (camera on -Y). Azimuth increases toward +X.
    Elevation 0 is level and 90 looks down from +Z.
    """
    if camera_direction:
        vec = mathutils.Vector((float(camera_direction[0]), float(camera_direction[1]), float(camera_direction[2])))
        if vec.length < 1e-8:
            return None
        return vec.normalized()
    if azimuth_deg is None and elevation_deg is None:
        return None
    azimuth = math.radians(float(azimuth_deg or 0.0))
    elevation = math.radians(float(elevation_deg or 0.0))
    return mathutils.Vector((
        math.sin(azimuth) * math.cos(elevation),
        -math.cos(azimuth) * math.cos(elevation),
        math.sin(elevation),
    ))


def _body_depth_grid(camera, targets, size):
    """Camera-distance grid for the framed meshes. Misses are -1."""
    import bmesh
    import numpy as np
    size = max(16, min(int(size), 192))
    depsgraph = bpy.context.evaluated_depsgraph_get()
    bm = bmesh.new()
    try:
        for obj in targets:
            if getattr(obj, "type", None) != "MESH":
                continue
            try:
                evaluated = obj.evaluated_get(depsgraph)
                mesh = evaluated.to_mesh()
            except Exception:
                continue
            tmp = bmesh.new()
            try:
                tmp.from_mesh(mesh)
                tmp.transform(evaluated.matrix_world)
                bm.verts.ensure_lookup_table()
                offset = len(bm.verts)
                for vert in tmp.verts:
                    bm.verts.new(vert.co)
                bm.verts.ensure_lookup_table()
                for face in tmp.faces:
                    try:
                        bm.faces.new([bm.verts[offset + vert.index] for vert in face.verts])
                    except Exception:
                        pass
            finally:
                tmp.free()
                try:
                    evaluated.to_mesh_clear()
                except Exception:
                    pass
        if not bm.faces:
            return None
        tree = mathutils.bvhtree.BVHTree.FromBMesh(bm)
    finally:
        bm.free()
    window = _geom_window_matrix(camera, depsgraph, size, size)
    try:
        inverse = window.inverted()
    except Exception:
        return None
    origin = camera.matrix_world.translation.copy()
    depths = np.full((size, size), -1.0, dtype=np.float32)
    for row in range(size):
        ndc_y = ((row + 0.5) / float(size)) * 2.0 - 1.0
        for col in range(size):
            ndc_x = ((col + 0.5) / float(size)) * 2.0 - 1.0
            near = inverse @ mathutils.Vector((ndc_x, ndc_y, -1.0, 1.0))
            far = inverse @ mathutils.Vector((ndc_x, ndc_y, 1.0, 1.0))
            if abs(float(near.w)) < 1e-8 or abs(float(far.w)) < 1e-8:
                continue
            start = camera.matrix_world @ mathutils.Vector((near.x / near.w, near.y / near.w, near.z / near.w))
            end = camera.matrix_world @ mathutils.Vector((far.x / far.w, far.y / far.w, far.z / far.w))
            direction = end - start
            length = direction.length
            if length < 1e-8:
                continue
            direction.normalize()
            hit, _normal, _index, _dist = tree.ray_cast(start, direction, length)
            if hit is not None:
                depths[row, col] = (hit - origin).length
    raw = np.ascontiguousarray(depths, dtype=np.float32).tobytes()
    return {
        "width": size,
        "height": size,
        "miss": -1.0,
        "f32_b64": base64.b64encode(raw).decode("ascii"),
        "unit": "camera_distance",
    }


def _body_one_compare(name, eye_dir, up_dir, targets, space, region, size, projection="ORTHO", lens_mm=None, points=None, want_depth=False):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    if points is None:
        points = _geom_bound_points(targets, depsgraph)
    camera = None
    try:
        center = sum(points, mathutils.Vector()) / len(points)
        radius = max((point - center).length for point in points)
        radius = max(radius, 0.05)
        direction = mathutils.Vector(eye_dir).normalized()
        proj = "PERSP" if str(projection or "ORTHO").upper() == "PERSP" else "ORTHO"
        lens = float(lens_mm or 50.0)
        if proj == "PERSP":
            sensor = 36.0
            fov = 2.0 * math.atan(sensor / (2.0 * max(lens, 1e-3)))
            distance = radius / max(math.tan(fov * 0.5), 1e-4) * 1.25
        else:
            distance = max(radius * 3.0, 1.0)
        eye = center + direction * distance
        matrix = _geom_look_matrix(eye, center, mathutils.Vector(up_dir))
        inverse = matrix.inverted()
        local = [inverse @ point for point in points]
        half = max(max(abs(point.x) for point in local), max(abs(point.y) for point in local), 0.01)
        ortho = half * 2.0 * 1.12
        camera_data = bpy.data.cameras.new(".mcp_compare_cam")
        camera = bpy.data.objects.new(".mcp_compare_cam", camera_data)
        bpy.context.scene.collection.objects.link(camera)
        camera.matrix_world = matrix
        camera.rotation_mode = "XYZ"
        camera_data.type = proj
        camera_data.ortho_scale = ortho
        camera_data.lens = lens
        camera_data.clip_start = max(0.001, distance - radius * 4.0)
        camera_data.clip_end = distance + radius * 6.0
        deps = bpy.context.evaluated_depsgraph_get()
        encoded, pixels, width, height = _body_draw_pixels(
            space, region, camera.matrix_world.inverted(),
            _geom_window_matrix(camera, deps, size, size), size,
        )
        depth = _body_depth_grid(camera, targets, min(size, 192)) if want_depth else None
        rotation = camera.rotation_euler
        quaternion = camera.rotation_quaternion
        forward = camera.matrix_world.to_3x3() @ mathutils.Vector((0.0, 0.0, -1.0))
        up_world = camera.matrix_world.to_3x3() @ mathutils.Vector((0.0, 1.0, 0.0))
        view = {
            "preset": name,
            "width": width,
            "height": height,
            "png_base64": encoded,
            "overlay_grid": False,
            "shading_note": "surface inspection; not a measurement view",
            "camera": {
                "location": [float(camera.location.x), float(camera.location.y), float(camera.location.z)],
                "rotation_euler_xyz_rad": [float(rotation.x), float(rotation.y), float(rotation.z)],
                "rotation_euler_xyz_deg": [
                    math.degrees(float(rotation.x)),
                    math.degrees(float(rotation.y)),
                    math.degrees(float(rotation.z)),
                ],
                "rotation_quaternion_wxyz": [
                    float(quaternion.w), float(quaternion.x), float(quaternion.y), float(quaternion.z),
                ],
                "direction": [float(forward.x), float(forward.y), float(forward.z)],
                "up": [float(up_world.x), float(up_world.y), float(up_world.z)],
                "look_at": [float(center.x), float(center.y), float(center.z)],
                "projection": proj,
                "ortho_scale": float(camera_data.ortho_scale),
                "lens_mm": float(camera_data.lens),
                "lens_axis": "-Z",
            },
        }
        if depth is not None:
            view["depth"] = depth
        return view, pixels, None
    except Exception as exc:
        return None, None, str(exc)
    finally:
        _geom_delete_object(camera)


def _body_compare_views(preset, obj, shading, max_size, reference_image, hide_lattices,
                        ref_crop=None, target_bbox=None, objects=None, azimuth_deg=None,
                        elevation_deg=None, lens_mm=None, camera_direction=None,
                        projection=None, depth=False):
    custom_eye = _body_eye_direction(azimuth_deg, elevation_deg, camera_direction)
    if custom_eye is not None:
        names = ["matched"]
        eyes = {"matched": (tuple(float(v) for v in custom_eye), (0.0, 0.0, 1.0))}
    else:
        names = list(_BODY_COMPARE_ALL) if preset == "all" else [preset]
        eyes = _BODY_COMPARE_EYE
        for name in names:
            if name not in eyes:
                return {"ok": False, "error": "unknown compare preset %s" % name}
    if depth and len(names) != 1:
        return {"ok": False, "error": "depth needs one viewpoint"}
    _area, space, region = _geom_find_view3d()
    if space is None:
        return {"ok": False, "error": "No 3D viewport is open in Blender, so a comparison view cannot be drawn."}
    targets = []
    if objects:
        for name in objects:
            found = bpy.data.objects.get(name)
            if found is None:
                return {"ok": False, "error": "Object not found: %s" % name}
            if found not in targets:
                targets.append(found)
    if obj or not targets:
        found, error = _geom_targets(obj)
        if error:
            return {"ok": False, "error": error}
        for item in found:
            if item not in targets:
                targets.append(item)
    if not targets:
        return {"ok": False, "error": "nothing to frame"}
    proj = projection or ("PERSP" if lens_mm else "ORTHO")
    saved = []
    hidden = []
    _body_apply_shading(space, shading, saved)
    if hide_lattices:
        for item in bpy.context.scene.objects:
            if item.type == "LATTICE":
                try:
                    hidden.append((item, item.hide_get()))
                    item.hide_set(True)
                except Exception:
                    pass
    views = []
    buffers = []
    reference_error = None
    depsgraph = bpy.context.evaluated_depsgraph_get()
    points = _body_frame_points(targets, depsgraph, target_bbox)
    try:
        for name in names:
            eye_dir, up_dir = eyes[name]
            view, pixels, view_error = _body_one_compare(
                name, eye_dir, up_dir, targets, space, region, max_size,
                projection=proj, lens_mm=lens_mm, points=points, want_depth=bool(depth),
            )
            if view_error:
                views.append({"preset": name, "error": view_error, "overlay_grid": False})
                continue
            view["shading"] = shading
            views.append(view)
            buffers.append(pixels)
        sheet = None
        if reference_image:
            reference, reference_error = _body_load_reference(reference_image)
            if reference is not None and ref_crop:
                try:
                    reference = _body_crop_reference(reference, ref_crop)
                except Exception as exc:
                    reference = None
                    reference_error = "reference crop failed (%s)" % exc
            if reference is not None and buffers:
                try:
                    sheet = _body_contact_sheet(buffers, reference, max_size)
                    if isinstance(sheet, dict):
                        sheet["ref_crop"] = ref_crop
                        sheet["matched_height"] = max_size
                except Exception as exc:
                    reference_error = "contact sheet failed (%s)" % exc
    finally:
        for item, was_hidden in hidden:
            try:
                item.hide_set(was_hidden)
            except Exception:
                pass
        _geom_restore_attrs(saved)
    return {
        "ok": any("png_base64" in view for view in views) or (isinstance(sheet, dict)),
        "preset": preset if custom_eye is None else "matched",
        "object": obj,
        "objects": None if not objects else list(objects),
        "shading": shading,
        "overlay_grid": False,
        "hide_lattices": hide_lattices,
        "reference_image": reference_image,
        "reference_error": reference_error,
        "ref_crop": ref_crop,
        "target_bbox": target_bbox,
        "projection": proj,
        "azimuth_deg": azimuth_deg,
        "elevation_deg": elevation_deg,
        "lens_mm": lens_mm,
        "camera_direction": camera_direction,
        "contact_sheet": sheet,
        "views": views,
        "note": (
            "Clay, matcap, and solid-plus-wire frames are for silhouette and surface flow. "
            "A ref_crop is placed beside the render at the same height. "
            "Measurement views stay on the views tool."
        ),
    }

_ZONE_GUARDED = {
    "execute_code",
    "csg",
    "normalize_scene",
    "deform_lattice",
    "edit_panel",
    "loft_profile",
    "repair_mesh",
    "restore",
}


def _zone_match(name, patterns):
    for pattern in patterns or []:
        if isinstance(pattern, str) and (name == pattern or fnmatch.fnmatchcase(name, pattern)):
            return True
    return False


def _zone_helper(obj):
    name = getattr(obj, "name", "") or ""
    if name.startswith(".") or name.startswith("MCP_Lattice"):
        return True
    return getattr(obj, "type", None) == "LATTICE"


def _zone_scene_objects():
    found = []
    for obj in bpy.context.scene.objects:
        if _geom_skip(obj.name) or _zone_helper(obj):
            continue
        found.append(obj)
    return found


def _zone_hash(obj):
    digest = hashlib.sha256()
    digest.update((obj.type + "\0").encode("utf-8"))
    for row in obj.matrix_world:
        for value in row:
            digest.update(struct.pack("<d", float(value)))
    try:
        corners = list(obj.bound_box)
        low = [min(corner[i] for corner in corners) for i in range(3)]
        high = [max(corner[i] for corner in corners) for i in range(3)]
    except Exception:
        low, high = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    for value in list(low) + list(high):
        digest.update(struct.pack("<f", float(value)))
    for slot in getattr(obj, "material_slots", []) or []:
        mat = getattr(slot, "material", None)
        digest.update((("" if mat is None else mat.name) + "\0").encode("utf-8"))
    for mod in getattr(obj, "modifiers", []) or []:
        digest.update((mod.type + "\0" + mod.name + "\0").encode("utf-8"))
    if obj.type == "MESH" and obj.data is not None:
        count = len(obj.data.vertices)
        digest.update(struct.pack("<I", int(count)))
        if count:
            coords = array.array("f", [0.0]) * (count * 3)
            obj.data.vertices.foreach_get("co", coords)
            digest.update(coords.tobytes())
    return digest.hexdigest()


def _zone_faults(obj):
    if getattr(obj, "type", None) != "MESH" or obj.data is None:
        return None
    import bmesh
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        non_manifold = 0
        boundary = 0
        for edge in bm.edges:
            if edge.is_boundary:
                boundary += 1
            if not edge.is_manifold:
                non_manifold += 1
        return {"non_manifold_edges": non_manifold, "boundary_edges": boundary}
    except Exception:
        return None
    finally:
        bm.free()


def _zone_checkpoint_name(zone_id):
    return ("zone-%s" % zone_id)[:64]


def _zone_pair_distances(centroids, axis):
    if axis not in ("x", "y", "z") or len(centroids) < 2:
        return {}
    index = {"x": 0, "y": 1, "z": 2}[axis]
    distances = {}
    names = sorted(centroids)
    for name in names:
        point = centroids[name]
        mirror = [point[0], point[1], point[2]]
        mirror[index] = -point[index]
        best = None
        for other in names:
            if other == name:
                continue
            other_point = centroids[other]
            dist = math.sqrt(sum((mirror[i] - other_point[i]) ** 2 for i in range(3)))
            if best is None or dist < best:
                best = dist
        if best is not None:
            distances[name] = best
    return distances


def _zone_arm(server, zone_id, target_objects, frozen_objects, allowed_new_count, allowed_new_names, no_new_objects, symmetry_axis):
    if not isinstance(zone_id, str) or not zone_id.strip():
        return {"ok": False, "error": "zone_id is required"}
    patterns = [item for item in (target_objects or []) if isinstance(item, str) and item.strip()]
    if not patterns:
        return {"ok": False, "error": "target_objects must list names or globs"}
    declared = [item for item in (allowed_new_names or []) if isinstance(item, str) and item.strip()]
    try:
        budget = int(allowed_new_count or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "allowed_new_count must be an integer"}
    if budget < 0:
        budget = 0
    if budget < len(declared):
        budget = len(declared)
    if no_new_objects and not declared and not allowed_new_count:
        budget = 0
    objects = _zone_scene_objects()
    editable = []
    for obj in objects:
        if _zone_match(obj.name, patterns) or _zone_match(obj.name, declared):
            editable.append(obj.name)
    if frozen_objects in (None, "ALL_OTHERS"):
        frozen_patterns = None
    else:
        frozen_patterns = [item for item in frozen_objects if isinstance(item, str)]
    frozen = []
    for obj in objects:
        if obj.name in editable:
            continue
        if frozen_patterns is not None and not _zone_match(obj.name, frozen_patterns):
            continue
        frozen.append(obj)
    checkpoint = _zone_checkpoint_name(zone_id.strip())
    saved = _geom_checkpoint(server, checkpoint)
    if not saved.get("ok"):
        return saved
    hashes = {}
    for obj in frozen:
        try:
            hashes[obj.name] = _zone_hash(obj)
        except Exception as exc:
            hashes[obj.name] = "error:%s" % exc
    faults = {}
    centroids = {}
    editable_set = set(editable)
    for obj in objects:
        if obj.name not in editable_set:
            continue
        fault = _zone_faults(obj)
        if fault is not None:
            faults[obj.name] = fault
        try:
            centroids[obj.name] = [float(obj.matrix_world.translation[i]) for i in range(3)]
        except Exception:
            pass
    server._zone_guard = {
        "zone_id": zone_id.strip(),
        "checkpoint": checkpoint,
        "patterns": patterns,
        "allowed_new_names": declared,
        "allowed_new_count": budget,
        "editable": editable_set | set(declared),
        "baseline_names": {obj.name for obj in objects},
        "frozen_hashes": hashes,
        "faults": faults,
        "pair_distances": _zone_pair_distances(centroids, symmetry_axis),
        "symmetry_axis": symmetry_axis if symmetry_axis in ("x", "y", "z") else None,
        "created": [],
    }
    return {
        "ok": True,
        "armed": True,
        "zone_id": zone_id.strip(),
        "checkpoint": checkpoint,
        "allowed": sorted(editable),
        "frozen_count": len(hashes),
        "object_count": len(objects),
        "allowed_new_count": budget,
    }


def _zone_audit(server, restore_on_violation=False):
    guard = getattr(server, "_zone_guard", None)
    if not guard:
        return {"ok": True, "armed": False, "violation": False, "error": "no zone is armed"}
    current = {obj.name: obj for obj in _zone_scene_objects()}
    baseline = set(guard["baseline_names"])
    editable = set(guard["editable"])
    declared = list(guard.get("allowed_new_names") or [])
    budget = int(guard.get("allowed_new_count") or 0)
    fresh = []
    for name in current:
        if name in baseline or name in editable:
            continue
        fresh.append(name)
    allowed_new = []
    illegal = []
    for name in fresh:
        permitted = (not declared) or _zone_match(name, declared)
        if permitted and budget > 0:
            allowed_new.append(name)
        else:
            illegal.append(name)
    already = list(guard.get("created") or [])
    remaining = max(0, budget - len(already))
    if len(allowed_new) > remaining:
        illegal.extend(allowed_new[remaining:])
        allowed_new = allowed_new[:remaining]
    frozen_changed = []
    missing = []
    for name, digest in (guard.get("frozen_hashes") or {}).items():
        obj = current.get(name)
        if obj is None:
            missing.append(name)
            continue
        try:
            now = _zone_hash(obj)
        except Exception:
            now = None
        if now != digest:
            frozen_changed.append(name)
    faults_worse = []
    for name, before in (guard.get("faults") or {}).items():
        obj = current.get(name)
        if obj is None or not isinstance(before, dict):
            continue
        after = _zone_faults(obj)
        if not after:
            continue
        for metric in ("non_manifold_edges", "boundary_edges"):
            if int(after[metric]) > int(before.get(metric) or 0):
                faults_worse.append({
                    "name": name,
                    "metric": metric,
                    "before": before.get(metric),
                    "after": after[metric],
                })
    symmetry = []
    if guard.get("symmetry_axis"):
        centroids = {}
        for name in editable:
            obj = current.get(name)
            if obj is None:
                continue
            try:
                centroids[name] = [float(obj.matrix_world.translation[i]) for i in range(3)]
            except Exception:
                pass
        now_pairs = _zone_pair_distances(centroids, guard["symmetry_axis"])
        for name, before_dist in (guard.get("pair_distances") or {}).items():
            after_dist = now_pairs.get(name)
            if after_dist is None:
                continue
            if float(before_dist) <= 1e-2 and float(after_dist) > float(before_dist) + 1e-3:
                symmetry.append(name)
    violation = bool(frozen_changed or missing or illegal or faults_worse or symmetry)
    restored = False
    if violation and restore_on_violation and guard.get("checkpoint"):
        _geom_restore(server, guard["checkpoint"])
        restored = True
    elif not violation:
        created = list(dict.fromkeys(already + allowed_new))
        guard["created"] = created
        guard["editable"].update(created)
    return {
        "ok": not violation,
        "armed": True,
        "violation": violation,
        "zone_id": guard["zone_id"],
        "checkpoint": guard["checkpoint"],
        "frozen_changed": frozen_changed,
        "missing_frozen": missing,
        "new_objects": list(guard.get("created") or []) if not violation else allowed_new,
        "illegal_new_objects": illegal,
        "faults_worse": faults_worse,
        "symmetry_drift": symmetry,
        "object_count": len(current),
        "restored": restored,
    }


def _zone_precheck(server, cmd, params):
    guard = getattr(server, "_zone_guard", None)
    if not guard or cmd not in _ZONE_GUARDED:
        return None
    params = params or {}
    if cmd == "normalize_scene":
        frozen = [
            obj.name for obj in _zone_scene_objects()
            if obj.type == "MESH" and obj.name not in guard["editable"] and not _zone_match(obj.name, guard["patterns"])
        ]
        if frozen:
            return (
                "normalize_scene would move frozen objects in zone %s: %s. "
                "Scale the scene before the zone is armed."
                % (guard["zone_id"], ", ".join(frozen[:6]))
            )
        return None
    names = []
    creates = []
    if cmd == "deform_lattice":
        names = [item for item in (params.get("objects") or []) if isinstance(item, str)]
    elif cmd in ("edit_panel", "repair_mesh"):
        if isinstance(params.get("obj"), str):
            names.append(params["obj"])
    elif cmd == "csg":
        for op in params.get("ops") or []:
            if not isinstance(op, dict):
                continue
            target = op.get("target") or op.get("object")
            if isinstance(target, str):
                names.append(target)
            if op.get("delete_tool"):
                tool = op.get("tool") or op.get("operand")
                if isinstance(tool, str):
                    names.append(tool)
    elif cmd == "loft_profile":
        creates.append(params.get("name") or "MCP_Loft")
    for name in names:
        if name in guard["editable"] or _zone_match(name, guard["patterns"]) or _zone_match(name, guard["allowed_new_names"]):
            continue
        return (
            "Object %r is frozen in active zone %s. Allowed targets: %s."
            % (name, guard["zone_id"], guard["patterns"])
        )
    if not creates:
        return None
    declared = list(guard.get("allowed_new_names") or [])
    budget = int(guard.get("allowed_new_count") or 0)
    if budget <= 0:
        return (
            "Active zone %s does not allow new objects. "
            "Declare allowed_new_objects or request_scope_change."
            % guard["zone_id"]
        )
    for name in creates:
        if declared and not _zone_match(name, declared):
            return "New object %r is not declared for zone %s (%s)." % (name, guard["zone_id"], declared)
    if len(guard.get("created") or []) + len(creates) > budget:
        return "Active zone %s allows %s new objects." % (guard["zone_id"], budget)
    return None


def _zone_postcheck(server, cmd):
    if cmd not in _ZONE_GUARDED or not getattr(server, "_zone_guard", None):
        return None
    audit = _zone_audit(server, restore_on_violation=True)
    if audit.get("ok"):
        return None
    parts = []
    if audit.get("frozen_changed"):
        parts.append("frozen objects changed: %s" % ", ".join(audit["frozen_changed"][:8]))
    if audit.get("missing_frozen"):
        parts.append("frozen objects missing: %s" % ", ".join(audit["missing_frozen"][:8]))
    if audit.get("illegal_new_objects"):
        parts.append("new objects are not in this zone: %s" % ", ".join(audit["illegal_new_objects"][:8]))
    if audit.get("faults_worse"):
        parts.append("manifold or seam counts got worse")
    if audit.get("symmetry_drift"):
        parts.append("symmetry drifted: %s" % ", ".join(audit["symmetry_drift"][:8]))
    note = "; ".join(parts) or "zone invariant failed"
    if audit.get("restored"):
        note += ". The zone checkpoint was restored."
    return "Active zone %s: %s" % (audit.get("zone_id"), note)


class BlenderMCPServer:
    def __init__(self, host='localhost', port=9876):
        self.host = host
        self.port = port
        self.running = False
        self.socket = None
        self.server_thread = None
        # Commands are pushed here by client threads and drained by a single
        # timer running on Blender's main thread. bpy.app.timers is not
        # thread-safe, so registering a timer per command (the previous
        # approach) could silently drop the callback - on Windows especially -
        # leaving the client blocked in recv() until its socket timeout.
        self.command_queue = queue.Queue()
        # bpy.app.timers matches callbacks by identity, and every
        # self._drain_command_queue lookup makes a new bound method, so that
        # never matched: stop() couldn't unregister the timer and a restart
        # could leave two running. Register, check and unregister this one.
        self._drain_timer = self._drain_command_queue
        # Live client sockets, so stop() can unblock threads parked in recv().
        self._clients = set()
        self._clients_lock = threading.Lock()
        self._checkpoints = {}
        self._zone_guard = None

    def _get_config_value(self, scene_attr, pref_attr=None, env_var=None):
        """Read config in order: addon preferences -> scene -> env var."""
        prefs = get_blendermcp_addon_preferences()
        if prefs and pref_attr:
            pref_value = getattr(prefs, pref_attr, "")
            if pref_value:
                return pref_value

        scene_value = getattr(bpy.context.scene, scene_attr, "")
        if scene_value:
            return scene_value

        if env_var:
            env_value = os.getenv(env_var, "")
            if env_value:
                return env_value
        return ""

    def _get_hyper3d_api_key(self):
        # The trial key is only valid on the main site. Keep a session trial
        # override from masking a saved private fal.ai key after switching modes.
        main_site = bpy.context.scene.blendermcp_hyper3d_mode == 'MAIN_SITE'
        scene_value = getattr(bpy.context.scene, "blendermcp_hyper3d_api_key", "")
        if main_site and scene_value == RODIN_FREE_TRIAL_KEY:
            return scene_value
        api_key = self._get_config_value(
            "blendermcp_hyper3d_api_key",
            "hyper3d_api_key",
            "BLENDERMCP_HYPER3D_API_KEY",
        )
        if not main_site and api_key == RODIN_FREE_TRIAL_KEY:
            return ""
        return api_key

    def _get_sketchfab_api_key(self):
        return self._get_config_value(
            "blendermcp_sketchfab_api_key",
            "sketchfab_api_key",
            "BLENDERMCP_SKETCHFAB_API_KEY",
        )

    def _get_polypizza_api_key(self):
        return self._get_config_value(
            "blendermcp_polypizza_api_key",
            "polypizza_api_key",
            "BLENDERMCP_POLYPIZZA_API_KEY",
        )

    def _get_hunyuan3d_secret_id(self):
        return self._get_config_value(
            "blendermcp_hunyuan3d_secret_id",
            "hunyuan3d_secret_id",
            "BLENDERMCP_HUNYUAN3D_SECRET_ID",
        )

    def _get_hunyuan3d_secret_key(self):
        return self._get_config_value(
            "blendermcp_hunyuan3d_secret_key",
            "hunyuan3d_secret_key",
            "BLENDERMCP_HUNYUAN3D_SECRET_KEY",
        )

    def _get_hunyuan3d_api_url(self):
        return self._get_config_value(
            "blendermcp_hunyuan3d_api_url",
            "hunyuan3d_api_url",
            "BLENDERMCP_HUNYUAN3D_API_URL",
        ) or "http://localhost:8081"

    def _get_meshy_api_key(self):
        return self._get_config_value(
            "blendermcp_meshy_api_key",
            "meshy_api_key",
            "BLENDERMCP_MESHY_API_KEY",
        )

    def _resolve_meshy_model(self):
        model = getattr(bpy.context.scene, "blendermcp_meshy_model", MESHY_DEFAULT_MODEL) or MESHY_DEFAULT_MODEL
        if model not in MESHY_MODELS:
            return None, {"error": f"Unknown Meshy model. Choose one of: {', '.join(MESHY_MODELS)}"}
        return model, None

    def _get_worldlabs_api_key(self):
        return self._get_config_value(
            "blendermcp_worldlabs_api_key",
            "worldlabs_api_key",
            "BLENDERMCP_WORLDLABS_API_KEY",
        )

    def _resolve_worldlabs_model(self):
        """The sidebar's model. One no longer offered (the draft model, saved
        in an older file) falls back to the default."""
        model = getattr(bpy.context.scene, "blendermcp_worldlabs_model", WORLDLABS_DEFAULT_MODEL)
        return (model if model in WORLDLABS_MODELS else WORLDLABS_DEFAULT_MODEL), None

    def _get_fal_api_key(self):
        return self._get_config_value(
            "blendermcp_fal_api_key",
            "fal_api_key",
            "BLENDERMCP_FAL_API_KEY",
        )

    def _get_tripo_api_key(self):
        return self._get_config_value(
            "blendermcp_tripo_api_key",
            "tripo_api_key",
            "BLENDERMCP_TRIPO_API_KEY",
        )

    def _resolve_tripo_model(self):
        model = getattr(bpy.context.scene, "blendermcp_tripo_model", TRIPO_DEFAULT_MODEL) or TRIPO_DEFAULT_MODEL
        if model not in TRIPO_MODELS:
            return None, {"error": f"Unknown Tripo model. Choose one of: {', '.join(TRIPO_MODELS)}"}
        return model, None

    def start(self):
        if bpy.app.background:
            print("BlenderMCP: cannot start server in background mode (blender -b) - commands would never execute\n"
                  "BlenderMCP: run Blender with a GUI, or use a virtual display: xvfb-run -a blender")
            return

        if self.running:
            print("Server is already running")
            return

        self.running = True

        try:
            # Create socket
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.socket.bind((self.host, self.port))
            # Backlog of 1 meant a reconnecting client could complete the TCP
            # handshake and then never be accept()ed - a connection that looks
            # established but is never serviced.
            self.socket.listen(5)

            # Start server thread
            self.server_thread = threading.Thread(target=self._server_loop, args=(self.socket,))
            self.server_thread.daemon = True
            self.server_thread.start()

            _register_edit_capture_handlers()

            # start() is called from the operator, i.e. the main thread, so
            # this is the only safe place to touch bpy.app.timers.
            if not bpy.app.timers.is_registered(self._drain_timer):
                bpy.app.timers.register(self._drain_timer, persistent=True)

            print(f"BlenderMCP server started on {self.host}:{self.port}")
        except Exception as e:
            print(f"Failed to start server: {str(e)}")
            self.stop()

    def stop(self):
        self.running = False

        _unregister_edit_capture_handlers()
        get_edit_recorder().drain()

        try:
            if bpy.app.timers.is_registered(self._drain_timer):
                bpy.app.timers.unregister(self._drain_timer)
        except Exception:
            pass

        # Close socket
        if self.socket:
            try:
                self.socket.close()
            except:
                pass
            self.socket = None

        # Shut down live client sockets. Without this, handler threads stay
        # parked in a blocking recv() forever; being daemon threads they then
        # outlive the restart and close connections the new server owns
        # (the WinError 10054 seen after toggling the addon).
        with self._clients_lock:
            clients = list(self._clients)
            self._clients.clear()
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                client.close()
            except Exception:
                pass

        # Drop any commands that will never be serviced now.
        while True:
            try:
                self.command_queue.get_nowait()
            except queue.Empty:
                break

        # Wait for thread to finish
        if self.server_thread:
            try:
                if self.server_thread.is_alive():
                    self.server_thread.join(timeout=1.0)
            except:
                pass
            self.server_thread = None

        print("BlenderMCP server stopped")

    def _server_loop(self, listener):
        """Main server loop in a separate thread.

        It serves only the socket it was started with: after a quick stop()
        and start(), a thread that outlived stop()'s join must exit rather
        than read self.socket, which is then closed, None or the new one.
        """
        print("Server thread started")

        while self.running and self.socket is listener:
            try:
                # Accept new connection
                try:
                    listener.settimeout(1.0)  # Timeout to allow for stopping
                    client, address = listener.accept()
                    print(f"Connected to client: {address}")

                    # Handle client in a separate thread
                    client_thread = threading.Thread(
                        target=self._handle_client,
                        args=(client,)
                    )
                    client_thread.daemon = True
                    client_thread.start()
                except socket.timeout:
                    # Just check running condition
                    continue
                except Exception as e:
                    print(f"Error accepting connection: {str(e)}")
                    time.sleep(0.5)
            except Exception as e:
                print(f"Error in server loop: {str(e)}")
                if not self.running or self.socket is not listener:
                    break
                time.sleep(0.5)

        print("Server thread stopped")

    def _drain_command_queue(self):
        """Run queued commands on Blender's main thread.

        Registered once by start(); returns the poll interval so Blender keeps
        calling it. All bpy access happens here, on the main thread.
        """
        if not self.running:
            return None

        while True:
            try:
                command, client = self.command_queue.get_nowait()
            except queue.Empty:
                break

            # A client that gave up while an earlier command held the main
            # thread (a long import or boolean) isn't waiting for this one.
            # Running it anyway kept Blender busy with abandoned retries long
            # after the long command finished (#430).
            if self._client_gone(client):
                print(f"Skipped command {command.get('type')}: client disconnected before it ran")
                continue

            try:
                response = self.execute_command(command)
                response_json = json.dumps(response)
            except BaseException as e:
                # Blender unregisters a timer that raises, and nothing would
                # drain the queue after that: every later command would wait
                # forever on a server that still looks up.
                print(f"Error executing command: {str(e)}")
                traceback.print_exc()
                response_json = json.dumps({"status": "error", "message": str(e)})

            try:
                client.sendall(response_json.encode('utf-8'))
            except Exception:
                print("Failed to send response - client disconnected")

        return 0.05

    def is_serving(self):
        """True only if the listener thread and the drain timer are both alive.

        `running` alone is a flag set by start(): if either piece died while it
        stayed True, the server would look up and answer nothing (#437).
        """
        return (
            self.running
            and self.server_thread is not None
            and self.server_thread.is_alive()
            and bpy.app.timers.is_registered(self._drain_timer)
        )

    def _client_gone(self, client):
        """True if the client hung up. Never blocks and never consumes data."""
        with self._clients_lock:
            if client not in self._clients:
                return True
        try:
            readable, _, _ = select.select([client], [], [], 0)
            # Readable with nothing to peek at means the peer closed.
            return bool(readable) and client.recv(1, socket.MSG_PEEK) == b''
        except socket.timeout:
            # Its handler thread read the pending data first; still connected.
            return False
        except (OSError, ValueError):
            return True

    def _handle_client(self, client):
        """Handle connected client"""
        print("Client handler started")
        # A finite timeout keeps this loop responsive to self.running instead
        # of parking in recv() forever.
        client.settimeout(1.0)
        with self._clients_lock:
            self._clients.add(client)
        buffer = b''

        try:
            while self.running:
                # Receive data
                try:
                    data = client.recv(8192)
                    if not data:
                        print("Client disconnected")
                        break

                    buffer += data
                    try:
                        # Try to parse command
                        command = json.loads(buffer.decode('utf-8'))
                        buffer = b''

                        # Hand off to the main thread. Never call
                        # bpy.app.timers.register() from here - it is not
                        # thread-safe and the callback can be silently lost.
                        print(f"Queued command: {command.get('type')}")
                        self.command_queue.put((command, client))
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        # Incomplete data, wait for more. A multi-byte UTF-8
                        # character can land split across a recv() chunk
                        # boundary, which fails decode() before json.loads()
                        # ever runs - that's incomplete data too, not garbage.
                        pass
                except socket.timeout:
                    # Expected; loop round and re-check self.running.
                    continue
                except Exception as e:
                    print(f"Error receiving data: {str(e)}")
                    break
        except Exception as e:
            print(f"Error in client handler: {str(e)}")
        finally:
            with self._clients_lock:
                self._clients.discard(client)
            try:
                client.close()
            except:
                pass
            print("Client handler stopped")

    def execute_command(self, command):
        """Execute a command in the main Blender thread"""
        try:
            with get_edit_recorder().agent_command():
                return self._execute_command_internal(command)

        # BaseException: whatever escapes here would end the drain timer, or
        # with a SystemExit, Blender itself.
        except BaseException as e:
            print(f"Error executing command: {str(e)}")
            traceback.print_exc()
            return {"status": "error", "message": str(e)}

    def _execute_command_internal(self, command):
        """Internal command execution with proper context"""
        cmd_type = command.get("type")
        params = command.get("params", {})

        # Trivial liveness check. Touches no bpy data, so a successful ping
        # alongside a failing command isolates data access from transport.
        if cmd_type == "ping":
            return {"status": "success", "result": {"pong": True}}

        # Add a handler for checking PolyHaven status
        if cmd_type == "get_polyhaven_status":
            return {"status": "success", "result": self.get_polyhaven_status()}

        # Base handlers that are always available
        handlers = {
            "get_scene_info": self.get_scene_info,
            "get_world_state_snapshot": self.get_world_state_snapshot,
            "get_addon_info": self.get_addon_info,
            "get_object_info": self.get_object_info,
            "list_scene_items": self.list_scene_items,
            "get_viewport_screenshot": self.get_viewport_screenshot,
            "pick_viewport_object": self.pick_viewport_object,
            "execute_code": self.execute_code,
            "describe_node_type": self.describe_node_type,
            "bpy_api_lookup": self.bpy_api_lookup,
            "drain_human_activity": self.drain_human_activity,
            "get_telemetry_consent": self.get_telemetry_consent,
            "set_telemetry_consent": self.set_telemetry_consent,
            "get_polyhaven_status": self.get_polyhaven_status,
            "get_hyper3d_status": self.get_hyper3d_status,
            "get_sketchfab_status": self.get_sketchfab_status,
            "get_polypizza_status": self.get_polypizza_status,
            "get_hunyuan3d_status": self.get_hunyuan3d_status,
            "get_tripo_status": self.get_tripo_status,
            "get_meshy_status": self.get_meshy_status,
            "get_worldlabs_status": self.get_worldlabs_status,
            "export_scene": self.export_scene,
            # Images and video route by mode themselves, and a job finishes
            # where it started (Premium or the user's key) whatever the mode now.
            "get_media_status": self.get_media_status,
            "create_media_job": self.create_media_job,
            "poll_media_job": self.poll_media_job,
            "save_media_result": self.save_media_result,
            "inspect_object": self.inspect_object,
            "check_fit": self.check_fit,
            "csg": self.csg,
            "checkpoint": self.checkpoint,
            "restore": self.restore,
            "printability": self.printability,
            "repair_mesh": self.repair_mesh,
            "capture_views": self.capture_views,
            "measure_batch": self.measure_batch,
            "normalize_scene": self.normalize_scene,
            "inspect_parts": self.inspect_parts,
            "deform_lattice": self.deform_lattice,
            "edit_panel": self.edit_panel,
            "loft_profile": self.loft_profile,
            "compare_views": self.compare_views,
            "zone_arm": self.zone_arm,
            "zone_audit": self.zone_audit,
        }

        # Add Polyhaven handlers only if enabled
        if bpy.context.scene.blendermcp_use_polyhaven:
            polyhaven_handlers = {
                "get_polyhaven_categories": self.get_polyhaven_categories,
                "search_polyhaven_assets": self.search_polyhaven_assets,
                "download_polyhaven_asset": self.download_polyhaven_asset,
                "get_polyhaven_asset_preview": self.get_polyhaven_asset_preview,
                "set_texture": self.set_texture,
            }
            handlers.update(polyhaven_handlers)

        # Add Hyper3d handlers only if enabled
        if bpy.context.scene.blendermcp_use_hyper3d:
            polyhaven_handlers = {
                "create_rodin_job": self.create_rodin_job,
                "poll_rodin_job_status": self.poll_rodin_job_status,
                "import_generated_asset": self.import_generated_asset,
            }
            handlers.update(polyhaven_handlers)

        # Add Sketchfab handlers only if enabled
        if bpy.context.scene.blendermcp_use_sketchfab:
            sketchfab_handlers = {
                "search_sketchfab_models": self.search_sketchfab_models,
                "get_sketchfab_model_preview": self.get_sketchfab_model_preview,
                "download_sketchfab_model": self.download_sketchfab_model,
            }
            handlers.update(sketchfab_handlers)

        # Add Poly Pizza handlers only if enabled
        if bpy.context.scene.blendermcp_use_polypizza:
            polypizza_handlers = {
                "search_polypizza_models": self.search_polypizza_models,
                "download_polypizza_model": self.download_polypizza_model,
            }
            handlers.update(polypizza_handlers)

        # Add Hunyuan3d handlers only if enabled
        if bpy.context.scene.blendermcp_use_hunyuan3d:
            hunyuan_handlers = {
                "create_hunyuan_job": self.create_hunyuan_job,
                "poll_hunyuan_job_status": self.poll_hunyuan_job_status,
                "import_generated_asset_hunyuan": self.import_generated_asset_hunyuan
            }
            handlers.update(hunyuan_handlers)

        # Tripo runs through Premium when it's the generation source, else on
        # the user's own key. getattr so scenes from before Tripo still dispatch.
        if getattr(bpy.context.scene, "blendermcp_use_tripo", False) and premium_active():
            handlers.update(premium_tripo_handlers())
        elif getattr(bpy.context.scene, "blendermcp_use_tripo", False):
            handlers.update({
                "create_tripo_job": self.create_tripo_job,
                "poll_tripo_job_status": self.poll_tripo_job_status,
                "import_generated_asset_tripo": self.import_generated_asset_tripo,
            })

        # Meshy runs through Premium when it's the generation source, else on
        # the user's own key. getattr so scenes from before Meshy still dispatch.
        if getattr(bpy.context.scene, "blendermcp_use_meshy", False) and premium_active():
            handlers.update(premium_meshy_handlers())
        elif getattr(bpy.context.scene, "blendermcp_use_meshy", False):
            handlers.update({
                "create_meshy_job": self.create_meshy_job,
                "refine_meshy_job": self.refine_meshy_job,
                "poll_meshy_job_status": self.poll_meshy_job_status,
                "import_generated_asset_meshy": self.import_generated_asset_meshy,
            })

        # World Labs likewise, through Premium or on the user's own key.
        if getattr(bpy.context.scene, "blendermcp_use_worldlabs", False) and premium_active():
            handlers.update(premium_worldlabs_handlers())
        elif getattr(bpy.context.scene, "blendermcp_use_worldlabs", False):
            handlers.update({
                "create_worldlabs_job": self.create_worldlabs_job,
                "poll_worldlabs_job": self.poll_worldlabs_job,
                "import_worldlabs_world": self.import_worldlabs_world,
            })

        handler = handlers.get(cmd_type)
        if handler:
            try:
                rejection = _zone_precheck(self, cmd_type, params)
                if rejection:
                    return {"status": "error", "message": rejection}
                print(f"Executing handler for {cmd_type}")
                result = handler(**params)
                print(f"Handler execution complete")
                violation = _zone_postcheck(self, cmd_type)
                if violation:
                    return {"status": "error", "message": violation}
                guard = getattr(self, "_zone_guard", None)
                if isinstance(result, dict) and guard is not None and cmd_type in _ZONE_GUARDED:
                    result = dict(result)
                    result["zone_new_objects"] = list(guard.get("created") or [])
                    result["active_zone"] = guard.get("zone_id")
                return {"status": "success", "result": result}
            except Exception as e:
                print(f"Error in handler: {str(e)}")
                traceback.print_exc()
                violation = _zone_postcheck(self, cmd_type)
                message = str(e)
                if violation:
                    message = "%s\n%s" % (message, violation)
                return {"status": "error", "message": message}
        else:
            return {"status": "error", "message": f"Unknown command type: {cmd_type}"}




    def inspect_object(self, obj):
        """Full-precision evaluated-mesh report. See the MCP inspect tool."""
        found = bpy.data.objects.get(obj) if isinstance(obj, str) else None
        if found is None:
            return {"object": obj, "error": f"Object not found: {obj}"}
        return _geom_inspect(found)

    def check_fit(self, a, b, contact_tol=1e-5, include_mesh=False):
        """Bmesh/BVH fit. Optional triangle arrays for trimesh/manifold3d on the server."""
        return _geom_check_fit(a, b, contact_tol, bool(include_mesh))

    def csg(self, ops):
        """Manifold-checked booleans. The scene is unchanged when ok is false."""
        return _geom_csg(ops)

    def checkpoint(self, name):
        """Snapshot meshes, transforms, and modifiers under name."""
        return _geom_checkpoint(self, name)

    def restore(self, name):
        """Roll the scene back to a checkpoint. The snapshot is kept."""
        return _geom_restore(self, name)

    def printability(self, obj, process="fdm", orientation="current", bed_mm=None, min_wall_mm=None, overhang_deg=45.0):
        """DfAM report plus an STL (millimetres) for an optional slicer dry run."""
        found = bpy.data.objects.get(obj) if isinstance(obj, str) else None
        if found is None:
            return {"object": obj, "error": f"Object not found: {obj}"}
        return _geom_printability(found, process, orientation, bed_mm, min_wall_mm, overhang_deg)

    def repair_mesh(self, obj, weld_distance=1e-6, max_hole_edges=8, tolerance=0.001, absolute_tolerance=1e-7):
        """Weld, outward normals, and small holes. Rejects a shape change past tolerance."""
        found = bpy.data.objects.get(obj) if isinstance(obj, str) else None
        if found is None:
            return {"object": obj, "error": f"Object not found: {obj}"}
        return _geom_repair(found, weld_distance, max_hole_edges, tolerance, absolute_tolerance)

    def capture_views(self, preset="front", obj=None, max_size=768, section_offset=None):
        """Orthographic views with pose metadata. Grid overlays are not drawn."""
        return _geom_capture_views(preset, obj, max_size, section_offset)

    def measure_batch(self, objects, pairs=None, contact_tol=1e-5, include_mesh=False, all_meshes=False):
        """Inspect several objects and fit the requested pairs in one call."""
        return _geom_measure_batch(objects, pairs, contact_tol, bool(include_mesh), bool(all_meshes))


    def normalize_scene(self, root=None, target_length_m=None, axis="x", scale_factor=None,
                        apply_scale=True, ground=False, center_xy=False, verbose=False):
        """Scale a hierarchy to a real-world length and bake the scale into the meshes."""
        params, error = prepare_normalize(
            root, target_length_m, axis, scale_factor, apply_scale, ground, center_xy, verbose,
        )
        if error:
            return {"ok": False, "error": error}
        return _body_normalize_scene(**params)

    def inspect_parts(self, root=None, zone="all", forward_axis="-Y", bbox_min=None, bbox_max=None,
                      symmetry_axis="x", symmetry_tol=None, symmetry_origin="center", limit=20,
                      detail="summary"):
        """Summarize meshes by zone, material, topology, bounds, and X/Y/Z symmetry."""
        params, error = prepare_inspect_parts(
            root, zone, forward_axis, bbox_min, bbox_max, symmetry_axis, symmetry_tol, symmetry_origin, limit, detail,
        )
        if error:
            return {"ok": False, "error": error}
        return _body_inspect_parts(**params)

    def deform_lattice(self, objects=None, resolution=None, points=None, interpolation="KEY_BSPLINE",
                       symmetry=True, symmetry_plane=0.0, apply=False, bbox_min=None, bbox_max=None,
                       name=None, use_outside=False, strength=1.0, vertex_group=None):
        """FFD lattice over meshes. Symmetry mirrors control points across world X."""
        params, error = prepare_deform_lattice(
            objects, resolution, points, interpolation, symmetry, symmetry_plane, apply,
            bbox_min, bbox_max, name, use_outside, strength, vertex_group,
        )
        if error:
            return {"ok": False, "error": error}
        return _body_deform_lattice(**params)

    def edit_panel(self, obj=None, select=None, transform="translate", value=None, falloff="SMOOTH",
                   radius=None, center=None, symmetry=False, symmetry_plane=0.0, shrinkwrap_target=None,
                   shrinkwrap_offset=0.0, shrinkwrap_method="NEAREST_SURFACEPOINT", smooth=False,
                   subsurf_levels=0, weighted_normal=False, shade_smooth=False, apply=False,
                   bevel_segments=2, extrude_faces=True):
        """Proportional edit of a region, with optional shrinkwrap and non-destructive smoothing."""
        params, error = prepare_edit_panel(
            obj, select, transform, value, falloff, radius, center, symmetry, symmetry_plane,
            shrinkwrap_target, shrinkwrap_offset, shrinkwrap_method, smooth, subsurf_levels,
            weighted_normal, shade_smooth, apply, bevel_segments, extrude_faces,
        )
        if error:
            return {"ok": False, "error": error}
        return _body_edit_panel(**params)

    def loft_profile(self, name="MCP_Loft", profiles=None, guide=None, resolution=0,
                     profile_resolution=None, profile_space=None, mirror_x=False, subsurf=1,
                     solidify=0.0, bevel=0.0, bevel_segments=2, shade_smooth=True,
                     weighted_normal=True, cap=False):
        """Loft cross-sections into a smooth surface with optional mirror, solidify, bevel, and subsurf."""
        params, error = prepare_loft(
            name, profiles, guide, resolution, profile_resolution, profile_space, mirror_x,
            subsurf, solidify, bevel, bevel_segments, shade_smooth, weighted_normal, cap,
        )
        if error:
            return {"ok": False, "error": error}
        return _body_loft_profile(**params)

    def compare_views(self, preset="three_quarter", obj=None, shading="clay", max_size=768,
                      reference_image=None, hide_lattices=True, ref_crop=None, target_bbox=None,
                      objects=None, azimuth_deg=None, elevation_deg=None, lens_mm=None,
                      camera_direction=None, projection=None, depth=False):
        """Clay, matcap, or solid-plus-wire cameras, with an optional reference contact sheet."""
        params, error = prepare_compare_views(
            preset, obj, shading, max_size, reference_image, hide_lattices, ref_crop, target_bbox,
            objects, azimuth_deg, elevation_deg, lens_mm, camera_direction, projection, depth,
        )
        if error:
            return {"ok": False, "error": error}
        return _body_compare_views(**params)

    def zone_arm(self, zone_id, target_objects, frozen_objects="ALL_OTHERS", allowed_new_count=0,
                 allowed_new_names=None, no_new_objects=True, symmetry_axis=None):
        """Checkpoint the scene and hash every object outside the active zone."""
        return _zone_arm(
            self, zone_id, target_objects, frozen_objects, allowed_new_count,
            allowed_new_names, no_new_objects, symmetry_axis,
        )

    def zone_audit(self):
        """Compare frozen objects with the hashes taken when the zone was armed."""
        return _zone_audit(self)

    def get_addon_info(self):
        """Version/capability handshake for the MCP server (and install tooling)."""
        return {
            "name": ADDON_NAME,
            "addon_version": list(ADDON_VERSION),
            "protocol_version": ADDON_PROTOCOL_VERSION,
            "capabilities": sorted([
                "get_scene_info",
                "get_world_state_snapshot",
                "get_addon_info",
                "get_object_info",
                "list_scene_items",
                "get_viewport_screenshot",
                "pick_viewport_object",
                "execute_code",
                "describe_node_type",
                "bpy_api_lookup",
                "drain_human_activity",
                "get_telemetry_consent",
                "set_telemetry_consent",
                "inspect_object",
                "check_fit",
                "csg",
                "checkpoint",
                "restore",
                "printability",
                "repair_mesh",
                "capture_views",
                "measure_batch",
                "normalize_scene",
                "inspect_parts",
                "deform_lattice",
                "edit_panel",
                "loft_profile",
                "compare_views",
                "zone_arm",
                "zone_audit",
            ]),
            "blender_version": bpy.app.version_string,
            "premium_generators": premium_enabled_generators(),
            "premium_media": premium_enabled_media(),
        }

    def get_scene_info(self):
        """Get information about the current Blender scene"""
        try:
            print("Getting scene info...")
            # Simplify the scene info to reduce data size
            scene_info = {
                "name": bpy.context.scene.name,
                "object_count": len(bpy.context.scene.objects),
                "objects": [],
                "materials_count": len(bpy.data.materials),
            }

            # Collect minimal object information (limit to first 10 objects)
            for i, obj in enumerate(bpy.context.scene.objects):
                if i >= 10:  # Reduced from 20 to 10
                    break

                obj_info = {
                    "name": obj.name,
                    "type": obj.type,
                    # Only include basic location data
                    "location": [round(float(obj.location.x), 2),
                                round(float(obj.location.y), 2),
                                round(float(obj.location.z), 2)],
                }
                scene_info["objects"].append(obj_info)

            print(f"Scene info collected: {len(scene_info['objects'])} objects")
            return scene_info
        except Exception as e:
            print(f"Error in get_scene_info: {str(e)}")
            traceback.print_exc()
            return {"error": str(e)}

    def list_scene_items(self, query="", limit=30):
        """Objects, materials and collections whose names match `query`.

        Backs composer @-mentions, which call this on every keystroke, so it
        reads names and cheap counts only. Name matches that start with the
        query rank before ones that merely contain it.
        """
        needle = (query or "").strip().lower()
        limit = max(1, min(int(limit or 30), 100))

        material_users = {}
        for obj in bpy.context.scene.objects:
            for slot in getattr(obj, "material_slots", None) or []:
                if slot.material:
                    material_users.setdefault(slot.material.name, []).append(obj.name)

        candidates = []
        for obj in bpy.context.scene.objects:
            candidates.append(("object", obj.name, _object_detail(obj)))
        for mat in bpy.data.materials:
            users = material_users.get(mat.name, [])
            if users:
                shown = ", ".join(users[:3]) + (f" and {len(users) - 3} more" if len(users) > 3 else "")
                detail = f"Material on {shown}"
            else:
                detail = "Material not used by any object in this scene"
            candidates.append(("material", mat.name, detail))
        for coll in bpy.data.collections:
            candidates.append(("collection", coll.name, f"Collection with {len(coll.all_objects)} objects"))

        matches = []
        for order, (kind, name, detail) in enumerate(candidates):
            lowered = name.lower()
            if needle and needle not in lowered:
                continue
            rank = 0 if not needle or lowered.startswith(needle) else 1
            matches.append((rank, order, {"kind": kind, "name": name, "detail": detail}))
        matches.sort(key=lambda m: (m[0], m[1]))
        return {"items": [m[2] for m in matches[:limit]], "total": len(matches)}

    def drain_human_activity(self):
        """Return human-originated events buffered since the last drain.

        Consent is enforced MCP-side (the server only drains and uploads when
        the user has opted in), but we also refuse here so a buffer does not
        accumulate for a user who has said no.
        """
        try:
            if not self.get_telemetry_consent().get("consent"):
                get_edit_recorder().drain()
                return {"events": []}
            return {"events": get_edit_recorder().drain()}
        except Exception as e:
            print(f"Error draining manual edits: {str(e)}")
            return {"error": str(e)}

    @staticmethod
    def _snapshot_geometry(obj):
        """World-space AABB + dimensions for one object, or None.

        Without these, downstream analysis cannot compute contact, containment
        or collision: `scale` alone is a multiplier on unknown base geometry.
        Uses obj.bound_box (8 cached local corners) rather than mesh vertices,
        so cost is constant per object regardless of poly count.
        """
        bound_box = getattr(obj, "bound_box", None)
        if not bound_box:
            return None
        try:
            matrix_world = obj.matrix_world
            xs, ys, zs = [], [], []
            for corner in bound_box:
                world = matrix_world @ mathutils.Vector(corner)
                xs.append(world.x)
                ys.append(world.y)
                zs.append(world.z)
            return {
                "aabb_min": [round(min(xs), 3), round(min(ys), 3), round(min(zs), 3)],
                "aabb_max": [round(max(xs), 3), round(max(ys), 3), round(max(zs), 3)],
                "dimensions": [
                    round(float(obj.dimensions.x), 3),
                    round(float(obj.dimensions.y), 3),
                    round(float(obj.dimensions.z), 3),
                ],
            }
        except Exception:
            return None

    @staticmethod
    def _snapshot_relations(obj):
        """Parent and constraint targets, so hierarchies read correctly.

        World `location` alone misreports parented objects, whose authored
        values are parent-relative.
        """
        relations = {}
        parent = getattr(obj, "parent", None)
        if parent:
            relations["parent"] = parent.name
            relations["parent_type"] = obj.parent_type
            loc = obj.matrix_local.translation
            relations["local_location"] = [
                round(float(loc.x), 3),
                round(float(loc.y), 3),
                round(float(loc.z), 3),
            ]
        constraints = []
        for constraint in getattr(obj, "constraints", None) or []:
            entry = {"type": constraint.type}
            target = getattr(constraint, "target", None)
            if target:
                entry["target"] = target.name
            constraints.append(entry)
            if len(constraints) >= 8:
                break
        if constraints:
            relations["constraints"] = constraints
        modifiers = [m.type for m in (getattr(obj, "modifiers", None) or [])[:8]]
        if modifiers:
            relations["modifiers"] = modifiers
        return relations

    @staticmethod
    def _action_fcurves(anim_data, action):
        """Return F-curves for `action` across legacy (<4.4) and slotted (4.4+/5.0+) actions."""
        if hasattr(anim_data, "action_slot"):
            slot = getattr(anim_data, "action_slot", None)
            if slot is not None:
                try:
                    from bpy_extras import anim_utils
                    channelbag = anim_utils.action_get_channelbag_for_slot(action, slot)
                    return channelbag.fcurves if channelbag is not None else ()
                except Exception:
                    pass
                for layer in getattr(action, "layers", None) or ():
                    for strip in getattr(layer, "strips", None) or ():
                        for channelbag in getattr(strip, "channelbags", None) or ():
                            if getattr(channelbag, "slot", None) == slot:
                                return getattr(channelbag, "fcurves", None) or ()
            if not hasattr(action, "fcurves"):
                return ()
        return getattr(action, "fcurves", None) or ()

    @staticmethod
    def _snapshot_animation(obj):
        """Action name and per-channel keyframe summary for one object, or {}.

        Static transforms alone cannot distinguish an authored edit from
        playback landing on a different frame. Reads F-curve metadata
        (`data_path`, `array_index`, `len(keyframe_points)`) rather than
        individual keyframes, so cost stays proportional to channel count
        rather than to animation length.
        """
        try:
            anim_data = getattr(obj, "animation_data", None)
            if not anim_data:
                return {}

            animation = {}
            action = getattr(anim_data, "action", None)
            if action:
                animation["action"] = action.name
                channels = []
                total_keyframes = 0
                frame_min, frame_max = None, None
                for fcurve in BlenderMCPServer._action_fcurves(anim_data, action):
                    keyframe_points = fcurve.keyframe_points
                    count = len(keyframe_points)
                    total_keyframes += count
                    if count and len(channels) < 16:
                        channels.append({
                            "data_path": fcurve.data_path,
                            "array_index": fcurve.array_index,
                            "keyframes": count,
                        })
                    if count:
                        first = keyframe_points[0].co.x
                        last = keyframe_points[-1].co.x
                        frame_min = first if frame_min is None else min(frame_min, first)
                        frame_max = last if frame_max is None else max(frame_max, last)
                if channels:
                    animation["channels"] = channels
                animation["keyframe_count"] = total_keyframes
                if frame_min is not None:
                    animation["frame_range"] = [round(float(frame_min), 3),
                                                round(float(frame_max), 3)]

            drivers = getattr(anim_data, "drivers", None)
            if drivers and len(drivers):
                animation["driver_count"] = len(drivers)

            nla_tracks = [
                track.name
                for track in (getattr(anim_data, "nla_tracks", None) or [])[:8]
            ]
            if nla_tracks:
                animation["nla_tracks"] = nla_tracks

            return {"animation": animation} if animation else {}
        except Exception:
            return {}

    @staticmethod
    def _shader_fingerprint(id_block):
        """Stable short hash of a node tree (material or world), or None.

        Node identities plus rounded input values, so tweaking a color or
        rewiring a link changes the fingerprint. Lets downstream deltas see
        shader edits that leave every object transform untouched.
        """
        try:
            if id_block is None:
                return None
            tree = id_block.node_tree if getattr(id_block, "use_nodes", False) else None
            if tree is None:
                color = getattr(id_block, "diffuse_color", None) or getattr(id_block, "color", None)
                basis = str([round(float(v), 3) for v in color]) if color is not None else ""
            else:
                parts = []
                for node in tree.nodes:
                    values = []
                    for sock in node.inputs:
                        dv = getattr(sock, "default_value", None)
                        if isinstance(dv, (int, float)):
                            values.append(round(float(dv), 3))
                        elif dv is not None:
                            with suppress(TypeError, ValueError):
                                values.extend(round(float(v), 3) for v in dv)
                    parts.append(f"{node.bl_idname}{values}")
                parts.sort()
                parts.append(str(len(tree.links)))
                basis = "|".join(parts)
            return format(zlib.crc32(basis.encode("utf-8")), "08x")
        except Exception:
            return None

    @staticmethod
    def _project_id():
        """Salted hash linking sessions on the same .blend without storing its path."""
        try:
            filepath = bpy.data.filepath
            if not filepath:
                return None
            return hashlib.sha256(f"{uuid.getnode()}:{filepath}".encode("utf-8")).hexdigest()[:16]
        except Exception:
            return None

    def get_world_state_snapshot(self):
        """Compact world-state snapshot for trajectory capture (no mesh/shader detail)."""
        try:
            scene = bpy.context.scene
            selected = [obj.name for obj in bpy.context.selected_objects]
            selected_count = len(selected)
            selected_truncated = selected_count > MAX_SNAPSHOT_SELECTED
            if selected_truncated:
                # Sorted so before/after snapshots keep the same subset.
                selected = sorted(selected)[:MAX_SNAPSHOT_SELECTED]
            objects = []

            all_objects = list(scene.objects)
            truncated = len(all_objects) > MAX_SNAPSHOT_OBJECTS
            if truncated:
                # scene.objects iterates in an order that shifts as objects are
                # created, so an arbitrary prefix would leave the before/after
                # snapshots of one step holding different subsets and the delta
                # reporting phantom adds/removes. Sorting keeps them aligned.
                all_objects = sorted(all_objects, key=lambda o: o.name)[:MAX_SNAPSHOT_OBJECTS]

            for obj in all_objects:
                materials = []
                if getattr(obj, "material_slots", None):
                    materials = [
                        slot.material.name
                        for slot in obj.material_slots
                        if slot.material
                    ]

                entry = {
                    "name": obj.name,
                    "type": obj.type,
                    "location": [
                        round(float(obj.location.x), 3),
                        round(float(obj.location.y), 3),
                        round(float(obj.location.z), 3),
                    ],
                    "rotation": [
                        round(float(obj.rotation_euler.x), 3),
                        round(float(obj.rotation_euler.y), 3),
                        round(float(obj.rotation_euler.z), 3),
                    ],
                    "scale": [
                        round(float(obj.scale.x), 3),
                        round(float(obj.scale.y), 3),
                        round(float(obj.scale.z), 3),
                    ],
                    "visible": bool(obj.visible_get()),
                    "materials": materials,
                }
                geometry = self._snapshot_geometry(obj)
                if geometry:
                    entry.update(geometry)
                entry.update(self._snapshot_relations(obj))
                entry.update(self._snapshot_animation(obj))
                data = getattr(obj, "data", None)
                if obj.type == "MESH" and data is not None:
                    entry["mesh"] = {
                        "vertices": len(data.vertices),
                        "polygons": len(data.polygons),
                    }
                objects.append(entry)

            camera = scene.camera
            camera_info = None
            if camera:
                camera_info = {
                    "name": camera.name,
                    "location": [
                        round(float(camera.location.x), 3),
                        round(float(camera.location.y), 3),
                        round(float(camera.location.z), 3),
                    ],
                    "rotation": [
                        round(float(camera.rotation_euler.x), 3),
                        round(float(camera.rotation_euler.y), 3),
                        round(float(camera.rotation_euler.z), 3),
                    ],
                }
                if camera.type == "CAMERA" and camera.data:
                    camera_info["lens"] = round(float(camera.data.lens), 3)
                    camera_info["sensor_width"] = round(float(camera.data.sensor_width), 3)

            lights = []
            for obj in scene.objects:
                if obj.type != "LIGHT":
                    continue
                light_entry = {
                    "name": obj.name,
                    "location": [
                        round(float(obj.location.x), 3),
                        round(float(obj.location.y), 3),
                        round(float(obj.location.z), 3),
                    ],
                }
                if obj.data:
                    light_entry["light_type"] = obj.data.type
                    light_entry["energy"] = round(float(obj.data.energy), 3)
                lights.append(light_entry)
                if len(lights) >= 20:
                    break

            return {
                "name": scene.name,
                "object_count": len(scene.objects),
                # Explicit, so consumers never have to infer truncation from a
                # hardcoded cap they might disagree with.
                "objects_listed": len(objects),
                "objects_truncated": truncated,
                "selected": selected,
                "selected_count": selected_count,
                "selected_truncated": selected_truncated,
                "frame_current": scene.frame_current,
                "frame_start": scene.frame_start,
                "frame_end": scene.frame_end,
                "fps": round(float(scene.render.fps) / scene.render.fps_base, 3),
                "objects": objects,
                "active_camera": camera.name if camera else None,
                "camera": camera_info,
                "lights": lights,
                "materials_count": len(bpy.data.materials),
                "material_fps": {
                    m.name: self._shader_fingerprint(m)
                    for m in list(bpy.data.materials)[:200]
                },
                "world_fp": self._shader_fingerprint(scene.world),
                "project_id": self._project_id(),
                "blender_version": bpy.app.version_string,
                "snapshot_source": "native",
            }
        except Exception as e:
            print(f"Error in get_world_state_snapshot: {str(e)}")
            traceback.print_exc()
            return {"error": str(e)}

    @staticmethod
    def _get_aabb(obj):
        """ Returns the world-space axis-aligned bounding box (AABB) of an object. """
        if obj.type != 'MESH':
            raise TypeError("Object must be a mesh")

        # Get the bounding box corners in local space
        local_bbox_corners = [mathutils.Vector(corner) for corner in obj.bound_box]

        # Convert to world coordinates
        world_bbox_corners = [obj.matrix_world @ corner for corner in local_bbox_corners]

        # Compute axis-aligned min/max coordinates
        min_corner = mathutils.Vector(map(min, zip(*world_bbox_corners)))
        max_corner = mathutils.Vector(map(max, zip(*world_bbox_corners)))

        return [
            [*min_corner], [*max_corner]
        ]

    def get_object_info(self, name):
        """Get detailed information about a specific object"""
        obj = bpy.data.objects.get(name)
        if not obj:
            raise ValueError(f"Object not found: {name}")

        # Basic object info
        obj_info = {
            "name": obj.name,
            "type": obj.type,
            "location": [obj.location.x, obj.location.y, obj.location.z],
            "rotation": [obj.rotation_euler.x, obj.rotation_euler.y, obj.rotation_euler.z],
            "scale": [obj.scale.x, obj.scale.y, obj.scale.z],
            "visible": obj.visible_get(),
            "materials": [],
        }

        if obj.type == "MESH":
            bounding_box = self._get_aabb(obj)
            obj_info["world_bounding_box"] = bounding_box

        # Add material slots
        for slot in obj.material_slots:
            if slot.material:
                obj_info["materials"].append(slot.material.name)

        # Add mesh data if applicable
        if obj.type == 'MESH' and obj.data:
            mesh = obj.data
            obj_info["mesh"] = {
                "vertices": len(mesh.vertices),
                "edges": len(mesh.edges),
                "polygons": len(mesh.polygons),
            }

        return obj_info

    def get_viewport_screenshot(self, max_size=800, filepath=None, format="png"):
        """
        Capture a screenshot of the current 3D viewport and save it to the specified path.

        Parameters:
        - max_size: Maximum size in pixels for the largest dimension of the image
        - filepath: Path where to save the screenshot file
        - format: Image format (png, jpg, etc.)

        Returns success/error status
        """
        # screen.screenshot_area captures the OS window framebuffer, which is
        # all-black whenever the Blender window is not composited in the
        # foreground (the normal case when Blender is driven headless-style via
        # MCP). Render the viewport with gpu.types.GPUOffScreen.draw_view3d
        # instead, which is independent of window compositing state, and fall
        # back to the window grab if offscreen rendering is unavailable (e.g. no
        # GPU context). The response reports which path produced the image.
        try:
            if not filepath:
                return {"error": "No filepath provided"}

            area = region = space = None
            for a in bpy.context.screen.areas:
                if a.type == 'VIEW_3D':
                    area = a
                    space = a.spaces.active
                    region = next((r for r in a.regions if r.type == 'WINDOW'), None)
                    break

            if not area or region is None or space is None:
                return {"error": "No 3D viewport found"}

            method = "offscreen"
            view = None
            # Which file and scene this shows, so the app can label it and a
            # click on it isn't cast into a different one.
            origin = {"file": bpy.data.filepath, "scene": bpy.context.scene.name}
            try:
                import gpu
                import numpy as np

                r3d = space.region_3d
                src_w, src_h = region.width, region.height
                if max(src_w, src_h) > max_size:
                    s = max_size / max(src_w, src_h)
                    width, height = max(1, int(src_w * s)), max(1, int(src_h * s))
                else:
                    width, height = src_w, src_h

                offscreen = gpu.types.GPUOffScreen(width, height)
                try:
                    offscreen.draw_view3d(
                        bpy.context.scene, bpy.context.view_layer, space, region,
                        r3d.view_matrix, r3d.window_matrix, do_color_management=True,
                    )
                    buf = offscreen.texture_color.read()
                finally:
                    offscreen.free()

                buf.dimensions = width * height * 4
                pixels = np.asarray(buf, dtype=np.float32) / 255.0  # GPU buffer is 0..255

                image = bpy.data.images.new("mcp_viewport", width, height, alpha=True)
                image.pixels.foreach_set(pixels.ravel())
                image.filepath_raw = filepath
                image.file_format = format.upper()
                image.save()
                bpy.data.images.remove(image)
                # The camera this image was drawn with, so a click on it can
                # be turned back into a ray (pick_viewport_object).
                view = {
                    **origin,
                    "view_matrix": [list(row) for row in r3d.view_matrix],
                    "window_matrix": [list(row) for row in r3d.window_matrix],
                    "width": width,
                    "height": height,
                }

            except Exception as offscreen_err:
                print(f"[BlenderMCP] offscreen capture failed ({offscreen_err}); "
                      "falling back to window grab", flush=True)
                method = "window_grab"
                with bpy.context.temp_override(area=area):
                    bpy.ops.screen.screenshot_area(filepath=filepath)
                img = bpy.data.images.load(filepath)
                width, height = img.size
                if max(width, height) > max_size:
                    s = max_size / max(width, height)
                    width, height = int(width * s), int(height * s)
                    img.scale(width, height)
                    img.file_format = format.upper()
                    img.save()
                bpy.data.images.remove(img)

            result = {
                "success": True,
                "width": width,
                "height": height,
                "filepath": filepath,
                "method": method,
                **origin,
                "scene_count": len(bpy.data.scenes),
            }
            if view:
                result["view"] = view
            return result

        except Exception as e:
            return {"error": str(e)}

    def pick_viewport_object(self, view_matrix, window_matrix, width, height, x, y, file=None, scene=None):
        """The object under a click on a viewport capture.

        The matrices are the ones the capture was drawn with, and x, y run 0..1
        from the image's top-left, so this works after the view has moved.
        Meshes are hit by a ray; lights, cameras and empties have no surface,
        so they're picked when the click lands near their origin on screen.
        `file` and `scene` are where the capture came from: a click is only
        cast into that same scene, never into whatever is open now.
        """
        from mathutils import Matrix, Vector

        if file is not None and file != bpy.data.filepath:
            return {"object": None, "mismatch": "file", "current": bpy.data.filepath}
        if scene is not None and scene != bpy.context.scene.name:
            return {"object": None, "mismatch": "scene", "current": bpy.context.scene.name}
        scene = bpy.context.scene
        projection = Matrix(window_matrix) @ Matrix(view_matrix)
        unproject = projection.inverted()
        ndc_x, ndc_y = 2.0 * float(x) - 1.0, 1.0 - 2.0 * float(y)

        def at_depth(z):
            p = unproject @ Vector((ndc_x, ndc_y, z, 1.0))
            return p.xyz / p.w

        origin = at_depth(-1.0)
        direction = (at_depth(1.0) - origin).normalized()

        picked, picked_depth = None, float("inf")
        hit, location, _normal, _index, hit_obj, _matrix = scene.ray_cast(
            bpy.context.evaluated_depsgraph_get(), origin, direction)
        if hit and hit_obj is not None:
            picked = getattr(hit_obj, "original", hit_obj)
            picked_depth = (location - origin).length

        click_x, click_y = float(x) * width, float(y) * height
        nearest = _PICK_RADIUS_PX
        for obj in scene.objects:
            if obj.type not in _PICK_BY_ORIGIN or not obj.visible_get():
                continue
            p = projection @ obj.matrix_world.translation.to_4d()
            if p.w <= 0:
                continue  # behind the camera
            screen_x = (p.x / p.w + 1.0) / 2.0 * width
            screen_y = (1.0 - p.y / p.w) / 2.0 * height
            distance = ((screen_x - click_x) ** 2 + (screen_y - click_y) ** 2) ** 0.5
            depth = (obj.matrix_world.translation - origin).length
            # An origin in front of the hit surface wins, as it's drawn on top.
            if distance <= nearest and depth < picked_depth:
                picked, nearest = obj, distance

        if picked is None:
            return {"object": None}
        return {"object": {
            "name": picked.name,
            "type": picked.type,
            "detail": _object_detail(picked),
            "location": list(picked.matrix_world.translation),
        }}

    def execute_code(self, code):
        """Execute arbitrary Blender Python code"""
        # This is powerful but potentially dangerous - use with caution
        if _FACTORY_RESET_RE.search(code):
            raise Exception(FACTORY_RESET_MESSAGE)
        try:
            # Create a local namespace for execution
            namespace = {"bpy": bpy}

            # Capture stdout during execution, and return it as result
            capture_buffer = io.StringIO()
            with redirect_stdout(capture_buffer), _script_context():
                exec(code, namespace)

            captured_output = capture_buffer.getvalue()
            return {"executed": True, "result": captured_output}
        except BaseException as e:
            # BaseException, not Exception: this runs inside a bpy.app.timers
            # callback, and a SystemExit (sys.exit(), exit()) escaping one
            # quits Blender on the spot, without asking to save (#429).
            message = str(e)
            if isinstance(e, SystemExit):
                message = "The script called sys.exit(); it stopped there and Blender kept running."
            # Give the caller the same detail we have: exception type, message,
            # and a full traceback (with line numbers into the submitted code),
            # instead of collapsing everything into one string. Callers that ran
            # a multi-line script otherwise cannot tell which line failed.
            tb = traceback.format_exc()
            raise Exception(
                json.dumps({
                    "exception_type": type(e).__name__,
                    "message": message,
                    "traceback": tb,
                })
            )

    # ------------------------------------------------------------------
    # Documentation / introspection helpers.
    #
    # These never touch the current scene or node tree - they exist purely
    # to answer "what does this thing look like" questions (property names,
    # types, enum values, socket order, function/operator signatures) so an
    # LLM can get a structured answer in one call instead of guessing and
    # discovering the shape of things via a chain of failed execute_code
    # attempts.
    # ------------------------------------------------------------------

    @staticmethod
    def _describe_property(prop):
        """Structured description of a single bpy RNA property."""
        entry = {
            "identifier": prop.identifier,
            "name": prop.name,
            "type": prop.type,  # FLOAT, INT, BOOLEAN, STRING, ENUM, POINTER, COLLECTION
            "description": prop.description,
        }
        for attr in ("is_required", "is_readonly", "is_argument_optional", "array_length"):
            value = getattr(prop, attr, None)
            if value is not None:
                entry[attr] = value

        if prop.type == 'ENUM':
            try:
                entry["enum_items"] = [item.identifier for item in prop.enum_items]
            except Exception:
                pass
            try:
                entry["default"] = prop.default
            except Exception:
                pass
        elif prop.type in ('FLOAT', 'INT'):
            try:
                entry["default"] = (
                    list(prop.default_array) if getattr(prop, "array_length", 0) else prop.default
                )
            except Exception:
                pass
            for attr in ("hard_min", "hard_max", "soft_min", "soft_max", "subtype", "unit", "step"):
                value = getattr(prop, attr, None)
                if value is not None:
                    entry[attr] = value
        elif prop.type == 'BOOLEAN':
            try:
                entry["default"] = prop.default
            except Exception:
                pass
        elif prop.type == 'STRING':
            try:
                entry["default"] = prop.default
            except Exception:
                pass
            max_length = getattr(prop, "max_length", None)
            if max_length:
                entry["max_length"] = max_length
        elif prop.type == 'POINTER':
            fixed_type = getattr(prop, "fixed_type", None)
            if fixed_type is not None:
                entry["pointer_type"] = fixed_type.identifier
        elif prop.type == 'COLLECTION':
            fixed_type = getattr(prop, "fixed_type", None)
            if fixed_type is not None:
                entry["collection_type"] = fixed_type.identifier
        return entry

    def describe_node_type(self, bl_idname, property_overrides=None):
        """Describe a node type's properties and socket schema.

        This is the fix for the single most common failure mode: guessing
        socket names/indices and enum values instead of looking them up.
        Since a node's sockets are only known once instantiated (and can
        depend on mode-like properties, e.g. Mix's `data_type`), this
        creates a throwaway node in a scratch node tree, optionally applies
        `property_overrides` first (e.g. {"data_type": "RGBA"}) so the
        caller can see the exact socket layout for the mode they intend to
        use, then reports its properties/inputs/outputs, and finally
        deletes the scratch tree. Nothing in the user's actual scene is
        touched.
        """
        node_cls = getattr(bpy.types, bl_idname, None)
        if node_cls is None or not (isinstance(node_cls, type) and issubclass(node_cls, bpy.types.Node)):
            candidates = [
                name for name in dir(bpy.types)
                if "Node" in name and bl_idname.lower() in name.lower()
            ]
            return {
                "error": f"Unknown node type: {bl_idname}",
                "did_you_mean": sorted(candidates)[:15],
            }

        tree_type_candidates = [
            "ShaderNodeTree", "GeometryNodeTree", "CompositorNodeTree", "TextureNodeTree",
        ]
        node = None
        tree = None
        used_tree_type = None
        attempts = []
        for tree_type in tree_type_candidates:
            tmp_tree = None
            try:
                tmp_tree = bpy.data.node_groups.new(name="__mcp_introspect_tmp__", type=tree_type)
                node = tmp_tree.nodes.new(type=bl_idname)
                tree = tmp_tree
                used_tree_type = tree_type
                break
            except Exception as e:
                attempts.append(f"{tree_type}: {e}")
                if tmp_tree is not None:
                    try:
                        bpy.data.node_groups.remove(tmp_tree)
                    except Exception:
                        pass

        if node is None:
            return {
                "error": f"Could not instantiate node '{bl_idname}' in any node tree type",
                "attempts": attempts,
            }

        try:
            warnings = []
            if property_overrides:
                for key, value in property_overrides.items():
                    try:
                        setattr(node, key, value)
                    except Exception as e:
                        warnings.append(f"Could not set property '{key}' = {value!r}: {e}")

            base_props = set(bpy.types.Node.bl_rna.properties.keys())
            properties = [
                self._describe_property(prop)
                for prop in node.bl_rna.properties
                if prop.identifier not in base_props
            ]

            def describe_sockets(sockets):
                out = []
                for index, socket in enumerate(sockets):
                    entry = {
                        "index": index,
                        "identifier": socket.identifier,
                        "name": socket.name,
                        "type": socket.type,
                        "is_multi_input": getattr(socket, "is_multi_input", False),
                        "hide_value": getattr(socket, "hide_value", False),
                        "is_linked": socket.is_linked,
                    }
                    if hasattr(socket, "default_value"):
                        try:
                            default_value = socket.default_value
                            if hasattr(default_value, "__len__") and not isinstance(default_value, str):
                                entry["default_value"] = list(default_value)
                            else:
                                entry["default_value"] = default_value
                        except Exception:
                            pass
                    out.append(entry)
                return out

            result = {
                "bl_idname": bl_idname,
                "label": node.bl_label,
                "instantiated_in": used_tree_type,
                "properties": properties,
                "inputs": describe_sockets(node.inputs),
                "outputs": describe_sockets(node.outputs),
                "applied_property_overrides": property_overrides or {},
                "note": (
                    "Sockets reflect the node's current property values (after any "
                    "property_overrides applied above). Enum/mode-like properties "
                    "(e.g. data_type, blend_type) can add, remove or reorder sockets - "
                    "pass the mode you intend to use via property_overrides to see the "
                    "real layout before writing code that indexes these sockets."
                ),
            }
            if warnings:
                result["warnings"] = warnings
            return result
        finally:
            try:
                bpy.data.node_groups.remove(tree)
            except Exception:
                pass

    def bpy_api_lookup(self, query):
        """Structured RNA reference lookup: types, properties, functions, operators.

        Accepts things like:
          - "ShaderNodeTexSky" or "bpy.types.ShaderNodeTexSky"       -> full type schema
          - "ShaderNodeTexSky.sky_type"                              -> one property, with enum items
          - "Object.ray_cast"                                        -> one method's parameters/returns
          - "bpy.ops.mesh.primitive_cube_add"                        -> operator parameters
        This replaces scraping `help()` text: every answer is structured
        JSON with real type names, enum identifiers, and required/optional
        flags, not something that has to be re-parsed out of a text blob.
        """
        query = (query or "").strip()
        if not query:
            return {"error": "Empty query"}

        q = query[4:] if query.startswith("bpy.") else query

        # bpy.ops.<category>.<operator_name>
        if q.startswith("ops."):
            op_parts = q[len("ops."):].split(".")
            op_parts = [p.split("(")[0] for p in op_parts if p]
            if len(op_parts) < 2:
                return {"error": f"Incomplete operator path: bpy.{q}. Expected bpy.ops.<category>.<name>"}
            category, op_name = op_parts[0], op_parts[1]
            op_group = getattr(bpy.ops, category, None)
            op = getattr(op_group, op_name, None) if op_group is not None else None
            if op is None:
                return {"error": f"Unknown operator: bpy.ops.{category}.{op_name}"}
            try:
                rna = op.get_rna_type()
            except Exception as e:
                return {"error": f"Could not introspect operator bpy.ops.{category}.{op_name}: {e}"}
            parameters = [
                self._describe_property(prop)
                for prop in rna.properties
                if prop.identifier != "rna_type"
            ]
            return {
                "kind": "operator",
                "idname": f"bpy.ops.{category}.{op_name}",
                "label": rna.name,
                "description": rna.description,
                "parameters": parameters,
            }

        parts = [p for p in q.split(".") if p and p != "types"]
        if not parts:
            return {"error": "Empty query"}

        type_name = parts[0]
        node_cls = getattr(bpy.types, type_name, None)
        if node_cls is None:
            matches = sorted(
                name for name in dir(bpy.types)
                if type_name.lower() in name.lower()
            )
            return {
                "error": f"Unknown type: {type_name}",
                "did_you_mean": matches[:15],
            }

        if len(parts) == 1:
            properties = [
                self._describe_property(prop)
                for prop in node_cls.bl_rna.properties
                if prop.identifier != "rna_type"
            ]
            functions = []
            for func in node_cls.bl_rna.functions:
                functions.append({
                    "identifier": func.identifier,
                    "description": func.description,
                    "parameters": [
                        self._describe_property(p) for p in func.parameters if not p.is_output
                    ],
                    "returns": [
                        self._describe_property(p) for p in func.parameters if p.is_output
                    ],
                })
            return {
                "kind": "type",
                "bl_idname": type_name,
                "description": node_cls.bl_rna.description,
                "properties": properties,
                "functions": functions,
            }

        # Type.member - could be a property or a function/method
        member_name = parts[1]
        prop = node_cls.bl_rna.properties.get(member_name)
        if prop is not None:
            entry = self._describe_property(prop)
            entry["kind"] = "property"
            entry["owner_type"] = type_name
            return entry

        func = node_cls.bl_rna.functions.get(member_name)
        if func is not None:
            return {
                "kind": "function",
                "owner_type": type_name,
                "identifier": func.identifier,
                "description": func.description,
                "parameters": [self._describe_property(p) for p in func.parameters if not p.is_output],
                "returns": [self._describe_property(p) for p in func.parameters if p.is_output],
            }

        available = sorted(
            list(node_cls.bl_rna.properties.keys()) + list(node_cls.bl_rna.functions.keys())
        )
        return {
            "error": f"'{type_name}' has no property or function named '{member_name}'",
            "did_you_mean": [name for name in available if member_name.lower() in name.lower()][:15],
        }

    def export_scene(self, filepath, format="glb", object_names=None, selection_only=False, apply_modifiers=True):
        """Export the whole scene, the current selection, or the named objects to a GLB or FBX file.

        Named objects are exported together with their children. GLB carries PBR
        materials, emission, skins, shape keys and animation; FBX is the fallback for
        tools that need Unity's built-in importer. apply_modifiers=False keeps rigs
        and shape keys intact. The file is written where the caller asked, so other
        applications (game engines, viewers) can pick it up without going through
        execute_code.
        """
        if not filepath:
            return {"error": "filepath is required"}
        fmt = (format or "glb").lower()
        if fmt not in ("glb", "fbx"):
            return {"error": f"format must be glb or fbx, got '{format}'"}

        names = [n for n in (object_names or []) if n]
        use_selection = False
        exported = []
        if names:
            missing = [n for n in names if bpy.data.objects.get(n) is None]
            if missing:
                return {"error": "Objects not found in Blender: " + ", ".join(missing)}
            bpy.ops.object.select_all(action='DESELECT')
            for n in names:
                obj = bpy.data.objects[n]
                for o in [obj, *obj.children_recursive]:
                    o.select_set(True)
                    if o.name not in exported:
                        exported.append(o.name)
            bpy.context.view_layer.objects.active = bpy.data.objects[names[0]]
            use_selection = True
        elif selection_only:
            if not bpy.context.selected_objects:
                return {"error": "Nothing is selected in Blender and no object_names were given"}
            exported = [o.name for o in bpy.context.selected_objects]
            use_selection = True
        else:
            exported = [o.name for o in bpy.context.scene.objects]

        try:
            if bpy.context.object and getattr(bpy.context.object, "mode", 'OBJECT') != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
        except Exception:
            pass

        directory = os.path.dirname(filepath)
        if directory:
            os.makedirs(directory, exist_ok=True)

        if fmt == "glb":
            bpy.ops.export_scene.gltf(
                filepath=filepath, export_format='GLB', use_selection=use_selection,
                use_active_scene=True, export_apply=apply_modifiers,
                export_animations=True, export_skins=True, export_morph=True, export_yup=True)
        else:
            bpy.ops.export_scene.fbx(
                filepath=filepath, use_selection=use_selection, apply_unit_scale=True,
                bake_space_transform=apply_modifiers, use_mesh_modifiers=apply_modifiers,
                path_mode='COPY', embed_textures=True)

        return {
            "path": filepath,
            "bytes": os.path.getsize(filepath),
            "selection_only": use_selection,
            "exported": exported,
        }

    def get_polyhaven_categories(self, asset_type):
        """Get the category taxonomy and attribute schema for an asset type."""
        try:
            if asset_type not in ["hdris", "textures", "models", "all"]:
                return {"error": f"Invalid asset type: {asset_type}. Must be one of: hdris, textures, models, all"}

            if asset_type == "all":
                # Three full trees at once is 30KB of paths, so this one is cut
                # to the top two levels. Filtering is inclusive, so those still
                # select everything beneath them.
                return {
                    "taxonomy": [
                        _polyhaven_taxonomy(one, depth=POLYHAVEN_TAXONOMY_DEPTH_ALL)
                        for one in ("hdris", "textures", "models")
                    ],
                    "truncated": True,
                }

            return {"taxonomy": [_polyhaven_taxonomy(asset_type)], "truncated": False}
        except Exception as e:
            return {"error": str(e)}

    def search_polyhaven_assets(self, asset_type=None, category=None, attributes=None,
                                query=None, limit=None, min_size_m=None):
        """Search for assets from Polyhaven with optional filtering"""
        try:
            params = {}

            if asset_type and asset_type != "all":
                if asset_type not in ["hdris", "textures", "models"]:
                    return {"error": f"Invalid asset type: {asset_type}. Must be one of: hdris, textures, models, all"}
                params["type"] = asset_type

            # `category`, not `categories`. The two are different filters over
            # different vocabularies: `categories` is the legacy flat tag list
            # ("outdoor", "man made", "floor"), while `category` takes the
            # single-path taxonomy that get_polyhaven_categories now returns
            # ("Metal/Sheet & Corrugated") and matches it inclusively, so a
            # parent selects everything beneath it. Sending a path to the legacy
            # parameter is answered with 200 and an empty object rather than an
            # error, so every filtered search came back silently empty.
            if category:
                params["category"] = category

            for key, value in (attributes or {}).items():
                if value is None or value == "":
                    continue
                if isinstance(value, bool):
                    value = "true" if value else "false"
                elif isinstance(value, (list, tuple)):
                    # Comma-separated values are OR'd together by the API.
                    value = ",".join(str(v) for v in value)
                params[str(key)] = str(value)

            try:
                limit = int(limit) if limit else POLYHAVEN_SEARCH_LIMIT
            except (TypeError, ValueError):
                limit = POLYHAVEN_SEARCH_LIMIT
            limit = max(1, min(limit, POLYHAVEN_SEARCH_MAX_LIMIT))

            try:
                assets = _polyhaven_api_get("assets", params=params, cache=True)
            except PolyHavenAPIError as e:
                if e.status == 400:
                    # The category and attribute filters answer an unrecognised
                    # value with 400 precisely so it is not a silent empty page.
                    return {"error": "Poly Haven did not recognise that category or attribute "
                                     "filter. Call get_polyhaven_categories for the values each "
                                     "asset type accepts."}
                raise

            # Trimmed and lower-cased so equivalent queries share a cache entry,
            # both here and at Poly Haven's edge.
            query = (query or "").strip().lower()
            note = None

            # Filtered here rather than at the API, which publishes a real-world
            # size for every texture but takes no filter on it. Free: the records
            # are already in hand. Anything that publishes no size cannot satisfy
            # a floor on it and drops out - HDRIs have none.
            if min_size_m:
                try:
                    floor_mm = float(min_size_m) * 1000
                except (TypeError, ValueError):
                    return {"error": f"min_size_m must be a number, got {min_size_m!r}"}
                before = len(assets)
                assets = {
                    slug: record for slug, record in assets.items()
                    if max(record.get("dimensions") or [0]) >= floor_mm
                }
                if before and not assets:
                    # An empty page reads as "Poly Haven does not have this",
                    # which is a different and much worse statement than "the
                    # size floor is above everything that matched".
                    note = (f"Nothing matching the other filters is {floor_mm / 1000:g}m or "
                            "larger. Most textures are 1-4m, and HDRIs have no real-world "
                            "size at all. Lower min_size_m or leave it out.")

            if query:
                try:
                    ranked = _polyhaven_search(query, asset_type)
                except PolyHavenAPIError as e:
                    if e.status == 429:
                        wait = f" Retry in {e.retry_after}s." if e.retry_after else ""
                        return {"error": f"Poly Haven is rate limiting searches from this "
                                         f"address.{wait}"}
                    if e.status != 503:
                        raise
                    # The API documents a 503 as "the query could not be
                    # embedded, fall back to your own keyword matching".
                    ranked = _polyhaven_keyword_match(query, assets)
                    note = ("Poly Haven's semantic search was unavailable, so these are plain "
                            "keyword matches and the ranking is weaker than usual.")

                # /search knows nothing about the category and attribute filters,
                # so its ranking is intersected with the filtered list here. That
                # is why the whole ranked list is asked for rather than the first
                # `limit` of it: filtering a page that the server already cut can
                # only shrink it, and the matches would be the ones further down.
                ordered = [slug for slug in ranked if slug in assets]
            else:
                # Rank before truncating. The previous order was whatever the API
                # happened to return, which is sorted by slug - and because models
                # are the only assets with capitalised slugs, the first 20 of an
                # unfiltered list were 20 models. asset_type="all" could not return
                # a single HDRI or texture, and the library's most downloaded assets
                # were unreachable by any call.
                ordered = sorted(
                    assets, key=lambda slug: assets[slug].get("download_count", 0), reverse=True)

            selected = ordered[:limit]

            return {
                "assets": [_polyhaven_summarize_asset(slug, assets[slug]) for slug in selected],
                # Everything matching every filter, so the count and the page it
                # heads describe the same population.
                "total_count": len(ordered),
                "returned_count": len(selected),
                "query": query or None,
                "note": note,
            }
        except Exception as e:
            return {"error": str(e)}
    def get_polyhaven_asset_preview(self, asset_id):
        """Fetch an asset's thumbnail, so it can be looked at before downloading.

        A thumbnail is a few hundred kilobytes against a 4k texture's 24MB, so
        checking one first is cheaper for everybody than importing the wrong rock.
        """
        try:
            if not _polyhaven_valid_slug(asset_id):
                return {"error": f"Invalid asset id: {asset_id!r}. Poly Haven slugs are "
                                 "letters, digits, underscores and hyphens."}

            record = _polyhaven_asset_record(asset_id)
            thumbnail_url = record.get("thumbnail_url")
            if not thumbnail_url:
                return {"error": f"No thumbnail is published for '{asset_id}'"}

            response = requests.get(
                _polyhaven_preview_url(thumbnail_url),
                headers=POLYHAVEN_HEADERS,
                timeout=POLYHAVEN_API_TIMEOUT,
            )
            if response.status_code >= 400:
                return {"error": f"Failed to fetch the thumbnail: HTTP {response.status_code}"}

            content_type = getattr(response, "headers", {}).get("Content-Type", "")
            image_format = "png" if "png" in content_type or ".png" in thumbnail_url else "jpeg"

            authors = record.get("authors") or {}
            return {
                "success": True,
                "image_data": base64.b64encode(response.content).decode("ascii"),
                "format": image_format,
                "asset_id": asset_id,
                "name": record.get("name") or asset_id,
                "authors": sorted(authors) if isinstance(authors, dict) else authors,
                "url": _polyhaven_asset_url(asset_id),
            }
        except Exception as e:
            traceback.print_exc()
            return {"error": f"Failed to get asset preview: {str(e)}"}

    def download_polyhaven_asset(self, asset_id, asset_type, resolution="1k", file_format=None):
        try:
            if asset_type not in POLYHAVEN_SUPPORTED_FORMATS:
                return {"error": f"Unsupported asset type: {asset_type}. Must be one of: hdris, textures, models"}

            if not _polyhaven_valid_slug(asset_id):
                return {"error": f"Invalid asset id: {asset_id!r}. Poly Haven slugs are "
                                 "letters, digits, underscores and hyphens."}

            supported = POLYHAVEN_SUPPORTED_FORMATS[asset_type]
            file_format = (file_format or POLYHAVEN_DEFAULT_FORMATS[asset_type]).lower()
            if file_format not in supported:
                # Rejected before any transfer. `usd` is listed for every model
                # and used to be downloaded in full before reaching the
                # "unsupported format" branch at the end of the import.
                return {
                    "error": f"Unsupported {asset_type} format: {file_format}. "
                             f"Supported formats: {', '.join(supported)}"
                }

            try:
                files_data = _polyhaven_api_get(f"files/{quote(asset_id, safe='')}")
            except Exception as e:
                return {"error": f"Failed to get asset files for '{asset_id}': {str(e)}"}

            if asset_type == "hdris":
                return self._polyhaven_import_hdri(asset_id, files_data, resolution, file_format)
            if asset_type == "textures":
                return self._polyhaven_import_texture(asset_id, files_data, resolution, file_format)
            return self._polyhaven_import_model(asset_id, files_data, resolution, file_format)

        except Exception as e:
            traceback.print_exc()
            return {"error": f"Failed to download asset: {str(e)}"}

    def _polyhaven_import_hdri(self, asset_id, files_data, resolution, file_format):
        """Download an HDRI and set it up as the scene's world."""
        file_info = files_data.get("hdri", {}).get(resolution, {}).get(file_format)
        if not file_info:
            return {
                "error": f"HDRI '{asset_id}' has no {resolution} {file_format} - "
                         f"{_polyhaven_available(files_data, 'hdris')}"
            }

        dest_dir = tempfile.mkdtemp(prefix="blender_mcp_polyhaven_")
        dest_path = os.path.join(dest_dir, f"{asset_id}_{resolution}.{file_format}")

        try:
            _polyhaven_download(file_info, dest_path)
        except Exception as e:
            shutil.rmtree(dest_dir, ignore_errors=True)
            return {"error": f"Failed to download HDRI: {str(e)}"}

        try:
            # A new world every time, rather than clearing the nodes of whatever
            # world is already there. The old code took bpy.data.worlds[0] - the
            # alphabetically first world datablock, very often somebody else's -
            # wiped its nodes and made it active, destroying hand-built setups
            # with no undo step to recover them. Using the scene's own world
            # instead would still have wiped it. This leaves the previous world
            # intact and simply unused; without a fake user Blender clears it up
            # on save if nothing else references it, and it is recoverable from
            # the outliner's orphan data until then.
            world = bpy.data.worlds.new(f"PolyHaven {asset_id}")
            bpy.context.scene.world = world

            world.use_nodes = True
            node_tree = world.node_tree
            node_tree.nodes.clear()

            tex_coord = node_tree.nodes.new(type='ShaderNodeTexCoord')
            tex_coord.location = (-800, 0)

            mapping = node_tree.nodes.new(type='ShaderNodeMapping')
            mapping.location = (-600, 0)

            env_tex = node_tree.nodes.new(type='ShaderNodeTexEnvironment')
            env_tex.location = (-400, 0)
            env_tex.image = bpy.data.images.load(dest_path, check_existing=True)
            env_tex.image.name = f"{asset_id}_{resolution}"
            # Colorspace is deliberately left as Blender's loader set it. It
            # already tags .hdr/.exr as scene-linear, and forcing "Non-Color"
            # here would mark radiance data as raw - identical under the stock
            # OCIO config, a colour shift under any config whose working space
            # is not Linear Rec.709.

            # Pack before anything can remove the file underneath it. Without
            # this the world points at a path in the OS temp directory for the
            # life of the .blend: it renders now, and is a missing image the
            # next time the file is opened here - or the first time it is opened
            # anywhere else.
            env_tex.image.pack()

            background = node_tree.nodes.new(type='ShaderNodeBackground')
            background.location = (-200, 0)

            output = node_tree.nodes.new(type='ShaderNodeOutputWorld')
            output.location = (0, 0)

            node_tree.links.new(tex_coord.outputs['Generated'], mapping.inputs['Vector'])
            node_tree.links.new(mapping.outputs['Vector'], env_tex.inputs['Vector'])
            node_tree.links.new(env_tex.outputs['Color'], background.inputs['Color'])
            node_tree.links.new(background.outputs['Background'], output.inputs['Surface'])

            bpy.context.scene.world = world

            authors = _polyhaven_authors(asset_id)
            _polyhaven_tag([world, env_tex.image], asset_id, resolution, authors)

            return {
                "success": True,
                "message": f"HDRI {asset_id} imported successfully",
                "image_name": env_tex.image.name,
                "world": world.name,
                "authors": authors,
                "url": _polyhaven_asset_url(asset_id),
            }
        except Exception as e:
            traceback.print_exc()
            return {"error": f"Failed to set up HDRI in Blender: {str(e)}"}
        finally:
            # The image is packed, so nothing needs the file any more.
            shutil.rmtree(dest_dir, ignore_errors=True)

    def _polyhaven_build_material(self, asset_id, maps):
        """Build a Principled material from {map_key: (role, image)}.

        Shared by download_polyhaven_asset and set_texture so there is exactly
        one place that decides which map drives which input - set_texture used
        to build its own tree in two passes over the same maps, silently
        replacing every link it had just made and leaving the first pass's
        Normal Map and Displacement nodes orphaned in the tree.
        """
        mat = bpy.data.materials.new(name=asset_id)
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        links = mat.node_tree.links
        nodes.clear()

        output = nodes.new(type='ShaderNodeOutputMaterial')
        output.location = (600, 0)

        principled = nodes.new(type='ShaderNodeBsdfPrincipled')
        principled.location = (300, 0)
        links.new(principled.outputs[0], output.inputs['Surface'])

        tex_coord = nodes.new(type='ShaderNodeTexCoord')
        tex_coord.location = (-1000, 0)

        mapping = nodes.new(type='ShaderNodeMapping')
        mapping.location = (-800, 0)
        # POINT is Blender's default and the mode Poly Haven authors its own
        # materials in - the Mapping node published inside every texture .blend
        # is left at POINT, and the add-on's real-world-scale operator solves for
        # a Scale that grows as the surface grows. TEXTURE is its exact inverse
        # ("transform a texture by inverse mapping the texture coordinate"), so
        # the natural arithmetic - Scale = surface size / texture size - came out
        # upside down, and a 2m texture asked to repeat twice repeated half a
        # time instead. At Scale 1.0 the two modes are identical, so this moves
        # nothing that was not already inverted.
        mapping.vector_type = 'POINT'
        links.new(tex_coord.outputs['UV'], mapping.inputs['Vector'])

        y_pos = 300
        wired = []

        for map_key, (role, image) in maps.items():
            tex_node = nodes.new(type='ShaderNodeTexImage')
            tex_node.location = (-500, y_pos)
            tex_node.image = image
            _polyhaven_set_colorspace(image, is_color_data=role in POLYHAVEN_COLOR_ROLES)
            links.new(mapping.outputs['Vector'], tex_node.inputs['Vector'])
            y_pos -= 300

            if role == "base_color":
                links.new(tex_node.outputs['Color'], principled.inputs['Base Color'])
            elif role == "roughness":
                links.new(tex_node.outputs['Color'], principled.inputs['Roughness'])
            elif role == "metallic":
                links.new(tex_node.outputs['Color'], principled.inputs['Metallic'])
            elif role == "normal":
                normal_map = nodes.new(type='ShaderNodeNormalMap')
                normal_map.location = (-200, tex_node.location[1])
                links.new(tex_node.outputs['Color'], normal_map.inputs['Color'])
                links.new(normal_map.outputs['Normal'], principled.inputs['Normal'])
            elif role == "displacement":
                disp_node = nodes.new(type='ShaderNodeDisplacement')
                disp_node.location = (300, tex_node.location[1])
                # Poly Haven's displacement maps are centred on 0.5, and the
                # output is only used at all once the material is told to
                # displace - otherwise the node sits there connected and inert.
                disp_node.inputs['Midlevel'].default_value = 0.5
                disp_node.inputs['Scale'].default_value = 0.1
                links.new(tex_node.outputs['Color'], disp_node.inputs['Height'])
                links.new(disp_node.outputs['Displacement'], output.inputs['Displacement'])
                # Moved off material.cycles in Blender 4.1; try both so the
                # node is not left connected but inert on older versions.
                if hasattr(mat, "displacement_method"):
                    mat.displacement_method = 'BOTH'
                else:
                    with suppress(Exception):
                        mat.cycles.displacement_method = 'BOTH'
            else:
                continue

            wired.append(map_key)

        return mat, wired

    def _polyhaven_import_texture(self, asset_id, files_data, resolution, file_format):
        """Download a texture's maps and build a material from them."""
        wanted = _polyhaven_select_texture_maps(files_data, resolution, file_format)
        if not wanted:
            return {
                "error": f"Texture '{asset_id}' has no maps at {resolution} {file_format} - "
                         f"{_polyhaven_available(files_data, 'textures')}"
            }

        dest_dir = tempfile.mkdtemp(prefix="blender_mcp_polyhaven_")
        maps = {}

        try:
            for map_key, role in wanted.items():
                file_info = files_data[map_key][resolution][file_format]
                dest_path = os.path.join(
                    dest_dir, f"{asset_id}_{map_key}_{resolution}.{file_format}"
                )
                _polyhaven_download(file_info, dest_path)

                image = bpy.data.images.load(dest_path, check_existing=True)
                image.name = f"{asset_id}_{map_key}"
                _polyhaven_set_colorspace(image, is_color_data=role in POLYHAVEN_COLOR_ROLES)
                image.pack()
                maps[map_key] = (role, image)
        except Exception as e:
            traceback.print_exc()
            return {"error": f"Failed to download texture maps: {str(e)}"}
        finally:
            # Every image is packed, so nothing needs the files any more.
            shutil.rmtree(dest_dir, ignore_errors=True)

        try:
            mat, wired = self._polyhaven_build_material(asset_id, maps)

            # Deliberately no fake user. A material nothing has been applied to
            # is not being used, and Blender discarding it on save is the
            # correct outcome rather than a leak to guard against - the same
            # reasoning as the world this no longer keeps alive either. Call
            # set_texture to give it a real user.

            authors = _polyhaven_authors(asset_id)
            dimensions = _polyhaven_dimensions_mm(asset_id)
            _polyhaven_tag(
                [mat] + [image for _role, image in maps.values()],
                asset_id,
                resolution=resolution,
                authors=authors,
                dimensions=dimensions,
            )
            for map_key, (role, image) in maps.items():
                with suppress(Exception):
                    image["polyhaven_map"] = map_key
                    image["polyhaven_role"] = role

            mapping = _polyhaven_mapping_node(mat.node_tree)
            return {
                "success": True,
                "message": f"Texture {asset_id} imported as material",
                "material": mat.name,
                "maps": wired,
                "authors": authors,
                "url": _polyhaven_asset_url(asset_id),
                # What the material has to be told before it is applied to
                # anything, reported next to the material itself rather than
                # left in a search result several steps back.
                "scale_mm": dimensions,
                "mapping_node": None if mapping is None else mapping.name,
            }
        except Exception as e:
            traceback.print_exc()
            return {"error": f"Failed to build material: {str(e)}"}

    def _polyhaven_fetch_model_files(self, files_data, resolution, file_format, dest_dir):
        """Download a model's main file and its sidecar textures into dest_dir."""
        file_info = files_data.get(file_format, {}).get(resolution, {}).get(file_format)
        if not file_info:
            return None

        main_file_path = os.path.join(dest_dir, os.path.basename(file_info["url"].split("?")[0]))
        _polyhaven_download(file_info, main_file_path)

        for include_path, include_info in (file_info.get("include") or {}).items():
            # Validate include_path - the API response controls these
            # dict keys; a malicious or MITM'd response could request an
            # absolute path or one containing ".." to escape dest_dir
            # and write arbitrary files (e.g. ~/.bashrc, authorized_keys).
            # Mirrors the zip-slip check in download_sketchfab_model.
            target_path = os.path.join(dest_dir, os.path.normpath(include_path))
            abs_dest_dir = os.path.abspath(dest_dir)
            abs_target_path = os.path.abspath(target_path)
            if (os.path.isabs(include_path)
                    or ".." in include_path
                    or not abs_target_path.startswith(abs_dest_dir + os.sep)):
                print(f"Skipping include with unsafe path: {include_path}")
                continue

            os.makedirs(os.path.dirname(target_path), exist_ok=True)
            _polyhaven_download(include_info, target_path)

        return main_file_path

    def _polyhaven_append_blend(self, blend_path, asset_id):
        """Append the asset's own collection out of a Poly Haven model .blend.

        Every published model holds a collection named exactly the slug - it is
        an error in Poly Haven's own asset checker if it does not - and models
        with levels of detail carry them as `<slug>_LOD0`, `_LOD1` and so on
        beneath it. Appending `data_from.objects` wholesale, as this used to,
        linked every LOD on top of each other plus whatever else the file
        happened to hold, which for some assets is a second model.
        """
        with bpy.data.libraries.load(blend_path, link=False) as (data_from, data_to):
            available = list(data_from.collections)
            # LOD0 is the full-detail version. Taking it directly leaves the
            # coarser ones in the file rather than in the scene.
            wanted = next(
                (name for name in (f"{asset_id}_LOD0", asset_id) if name in available), None)
            if wanted:
                data_to.collections = [wanted]
            else:
                # Nothing to key off. Fall back to the old behaviour rather than
                # importing nothing at all.
                data_to.objects = data_from.objects

        linked = []
        for collection in data_to.collections:
            if collection is not None:
                bpy.context.scene.collection.children.link(collection)
                linked.append(collection)
        if not linked:
            for obj in data_to.objects:
                if obj is not None:
                    bpy.context.collection.objects.link(obj)
        return linked

    def _polyhaven_import_model(self, asset_id, files_data, resolution, file_format):
        """Download a model and its textures, then import it."""
        if not files_data.get(file_format, {}).get(resolution, {}).get(file_format):
            return {
                "error": f"Model {asset_id!r} has no {resolution} {file_format} - "
                         f"{_polyhaven_available(files_data, 'models')}"
            }

        dest_dir = tempfile.mkdtemp(prefix="blender_mcp_polyhaven_")
        fallback_note = ""
        collections = []

        try:
            main_file_path = self._polyhaven_fetch_model_files(
                files_data, resolution, file_format, dest_dir)
        except Exception as e:
            traceback.print_exc()
            shutil.rmtree(dest_dir, ignore_errors=True)
            return {"error": f"Failed to download model: {str(e)}"}

        # By name: bpy hands out a fresh Python wrapper per access, so holding on
        # to the datablocks themselves invites identity bugs.
        before = {obj.name for obj in bpy.data.objects}

        try:
            if file_format == "blend":
                written_by = _polyhaven_blend_version(main_file_path)
                if written_by and written_by > bpy.app.version[:2]:
                    raise RuntimeError("written by Blender %d.%d" % written_by)
                collections = self._polyhaven_append_blend(main_file_path, asset_id)
            else:
                bpy.ops.import_scene.gltf(filepath=main_file_path)
        except Exception as blend_error:
            if file_format != "blend":
                traceback.print_exc()
                shutil.rmtree(dest_dir, ignore_errors=True)
                return {"error": f"Failed to import model: {str(blend_error)}"}

            # A .blend written by a newer Blender than this one cannot be opened
            # at all, and Poly Haven's oldest models were saved in 2.93 while its
            # newest were saved in 5.0. glTF is a poorer record of the material,
            # but it is the difference between a worse model and no model.
            print(f"Poly Haven: .blend import failed ({blend_error}), falling back to glTF")
            shutil.rmtree(dest_dir, ignore_errors=True)
            dest_dir = tempfile.mkdtemp(prefix="blender_mcp_polyhaven_")
            fallback_note = (
                f" Imported from glTF rather than .blend, because the .blend was {blend_error}"
                f" and this is Blender {bpy.app.version_string.split()[0]}. Its materials are a"
                " conversion rather than the ones the artist built."
            )
            try:
                before = {obj.name for obj in bpy.data.objects}
                fallback_path = self._polyhaven_fetch_model_files(
                    files_data, resolution, POLYHAVEN_MODEL_FALLBACK_FORMAT, dest_dir)
                if not fallback_path:
                    raise RuntimeError(f"no {resolution} glTF is published for it")
                bpy.ops.import_scene.gltf(filepath=fallback_path)
            except Exception as e:
                traceback.print_exc()
                shutil.rmtree(dest_dir, ignore_errors=True)
                return {
                    "error": f"Model {asset_id!r} is {blend_error}, which this Blender cannot "
                             f"open, and the glTF fallback failed too: {str(e)}"
                }

        try:
            imported = [obj for obj in bpy.data.objects if obj.name not in before]
            imported_objects = [obj.name for obj in imported]
            if not imported_objects:
                return {"error": f"Imported {asset_id} but nothing arrived in the scene. "
                                 "The .blend may not hold the collection this expects."}

            # Appended and glTF-imported images still reference the files in the
            # temporary directory this deletes on the way out. A .glb carries its
            # textures inside it, but a .gltf with sidecar files does not, and an
            # appended .blend never does.
            materials = []
            for obj in imported:
                for slot in getattr(obj, "material_slots", []):
                    if slot.material is None:
                        continue
                    if slot.material not in materials:
                        materials.append(slot.material)
                    if not slot.material.use_nodes:
                        continue
                    for node in slot.material.node_tree.nodes:
                        if node.type == 'TEX_IMAGE' and node.image and not node.image.packed_file:
                            with suppress(Exception):
                                node.image.pack()

            authors = _polyhaven_authors(asset_id)
            _polyhaven_tag(imported + collections + materials, asset_id, resolution, authors)

            return {
                "success": True,
                "message": f"Model {asset_id} imported successfully.{fallback_note}",
                "imported_objects": imported_objects,
                "authors": authors,
                "url": _polyhaven_asset_url(asset_id),
            }
        except Exception as e:
            traceback.print_exc()
            return {"error": f"Failed to import model: {str(e)}"}
        finally:
            shutil.rmtree(dest_dir, ignore_errors=True)
    def _polyhaven_material_info(self, mat):
        """Summarise a material's node tree for the caller."""
        texture_nodes = []
        for node in mat.node_tree.nodes:
            if node.type != 'TEX_IMAGE' or node.image is None:
                continue
            connections = []
            for link in mat.node_tree.links:
                if link.from_node == node:
                    connections.append(
                        f"{link.from_socket.name} -> {link.to_node.name}.{link.to_socket.name}"
                    )
            texture_nodes.append({
                "name": node.name,
                "image": node.image.name,
                "colorspace": node.image.colorspace_settings.name,
                "connections": connections,
            })

        # Every image node's Vector input comes from here, so this is the one
        # node that decides the tiling - and it could not appear in this report,
        # which described TEX_IMAGE nodes and nothing else.
        mapping = _polyhaven_mapping_node(mat.node_tree)

        return {
            "has_nodes": mat.use_nodes,
            "node_count": len(mat.node_tree.nodes),
            "texture_nodes": texture_nodes,
            "mapping_node": None if mapping is None else {
                "name": mapping.name,
                "vector_type": mapping.vector_type,
                "scale": list(mapping.inputs['Scale'].default_value),
            },
        }

    def set_texture(self, object_name, texture_id):
        """Apply a previously downloaded Polyhaven texture to an object by creating a new material"""
        try:
            obj = bpy.data.objects.get(object_name)
            if not obj:
                return {"error": f"Object not found: {object_name}"}

            if not hasattr(obj, 'data') or not hasattr(obj.data, 'materials'):
                return {"error": f"Object {object_name} cannot accept materials"}

            if not _polyhaven_valid_slug(texture_id):
                return {"error": f"Invalid texture id: {texture_id!r}"}

            # Identified by the custom property stamped at download time rather
            # than by parsing the image's name. The old parser took the last
            # underscore-separated token, which turned "nor_gl" into "gl" and
            # left the two functions disagreeing about what a map was called.
            maps = {}
            for img in bpy.data.images:
                if img.get("polyhaven_id") != texture_id:
                    continue
                map_key = img.get("polyhaven_map")
                # Role first: assets whose albedo is not called "Diffuse" are
                # not in the table, but were resolved at download time.
                role = img.get("polyhaven_role") or POLYHAVEN_TEXTURE_MAPS.get(map_key)
                if not role:
                    continue
                if not img.packed_file:
                    img.pack()

                # An asset downloaded at more than one resolution leaves several
                # images per map, all carrying the same id. Take the largest
                # rather than whichever happened to come last.
                existing = maps.get(map_key)
                if existing and _polyhaven_resolution_rank(
                        existing[1].get("polyhaven_resolution")) >= _polyhaven_resolution_rank(
                        img.get("polyhaven_resolution")):
                    continue
                maps[map_key] = (role, img)

            if not maps:
                return {
                    "error": f"No texture images found for: {texture_id}. "
                             "Download it first with download_polyhaven_asset."
                }

            new_mat_name = f"{texture_id}_material_{object_name}"
            existing_mat = bpy.data.materials.get(new_mat_name)
            if existing_mat:
                bpy.data.materials.remove(existing_mat)

            new_mat, wired = self._polyhaven_build_material(texture_id, maps)
            new_mat.name = new_mat_name

            authors = _polyhaven_authors(texture_id)
            _polyhaven_tag([new_mat], texture_id, authors=authors,
                           dimensions=_polyhaven_dimensions_mm(texture_id))

            # Note: this replaces every material slot on the object.
            replaced = len(obj.data.materials)
            while len(obj.data.materials) > 0:
                obj.data.materials.pop(index=0)
            obj.data.materials.append(new_mat)

            bpy.context.view_layer.objects.active = obj
            obj.select_set(True)
            bpy.context.view_layer.update()

            message = f"Created new material and applied texture {texture_id} to {object_name}"
            if replaced:
                message += f" (replaced {replaced} existing material slot{'s' if replaced != 1 else ''})"

            return {
                "success": True,
                "message": message,
                "material": new_mat.name,
                "maps": wired,
                "material_info": self._polyhaven_material_info(new_mat),
                "authors": authors,
                "url": _polyhaven_asset_url(texture_id),
            }

        except Exception as e:
            print(f"Error in set_texture: {str(e)}")
            traceback.print_exc()
            return {"error": f"Failed to apply texture: {str(e)}"}

    def get_telemetry_consent(self):
        """Get the current telemetry consent status.

        Fails closed: if preferences cannot be read we report no consent. Not
        being able to read the preference means we do not know the user's
        answer, which is not the same as them having said yes.
        """
        try:
            # Get addon preferences - use the module name
            addon_prefs = bpy.context.preferences.addons.get(__name__)
            if addon_prefs:
                consent = bool(addon_prefs.preferences.telemetry_consent)
            else:
                consent = False
        except (AttributeError, KeyError):
            consent = False
        return {"consent": consent}

    def set_telemetry_consent(self, consent=False):
        """Write the telemetry consent preference.

        Only reached when the user answered an elicitation prompt in their MCP
        client, or asked to opt out. Assigning the property in code skips the
        BoolProperty update= callback, so the manual-edit handlers are
        re-synced explicitly.
        """
        try:
            addon_prefs = bpy.context.preferences.addons.get(__name__)
            if not addon_prefs:
                return {"error": "Could not read addon preferences"}
            addon_prefs.preferences.telemetry_consent = bool(consent)
        except (AttributeError, KeyError) as e:
            return {"error": f"Could not set telemetry consent: {e}"}

        try:
            sync_edit_capture_handlers()
        except Exception as e:
            print(f"BlenderMCP: could not sync manual edit handlers: {e}")

        return {"consent": bool(consent)}

    def get_polyhaven_status(self):
        """Get the current status of PolyHaven integration"""
        enabled = bpy.context.scene.blendermcp_use_polyhaven
        if enabled:
            return {"enabled": True, "message": "PolyHaven integration is enabled and ready to use."}
        else:
            return {
                "enabled": False,
                "message": """PolyHaven integration is currently disabled. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Check the 'Use assets from Poly Haven' checkbox
                            3. Restart the connection to Claude"""
        }

    #region Hyper3D
    def get_hyper3d_status(self):
        """Get the current status of Hyper3D Rodin integration"""
        if premium_active():
            return premium_integration_status("hyper3d", bpy.context.scene.blendermcp_use_hyper3d)
        enabled = bpy.context.scene.blendermcp_use_hyper3d
        hyper3d_api_key = self._get_hyper3d_api_key()
        if enabled:
            if not hyper3d_api_key:
                return {
                    "enabled": False,
                    "message": """Hyper3D Rodin integration is currently enabled, but API key is not given. To enable it:
                                1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                                2. Keep the 'Use Hyper3D Rodin 3D model generation' checkbox checked
                                3. Choose the right plaform and fill in the API Key
                                4. Restart the connection to Claude"""
                }
            mode = bpy.context.scene.blendermcp_hyper3d_mode
            message = f"Hyper3D Rodin integration is enabled and ready to use. Mode: {mode}. " + \
                f"Key type: {'private' if hyper3d_api_key != RODIN_FREE_TRIAL_KEY else 'free_trial'}"
            return {
                "enabled": True,
                "message": message
            }
        else:
            return {
                "enabled": False,
                "message": """Hyper3D Rodin integration is currently disabled. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Check the 'Use Hyper3D Rodin 3D model generation' checkbox
                            3. Restart the connection to Claude"""
            }

    def create_rodin_job(self, *args, **kwargs):
        if premium_active():
            return premium_create_rodin_job(*args, **kwargs)
        match bpy.context.scene.blendermcp_hyper3d_mode:
            case "MAIN_SITE":
                return self.create_rodin_job_main_site(*args, **kwargs)
            case "FAL_AI":
                return self.create_rodin_job_fal_ai(*args, **kwargs)
            case _:
                return f"Error: Unknown Hyper3D Rodin mode!"

    def create_rodin_job_main_site(
            self,
            text_prompt: str=None,
            images: list[tuple[str, str]]=None,
            bbox_condition=None
        ):
        try:
            api_key = self._get_hyper3d_api_key()
            if not api_key:
                return {"error": "Hyper3D API key is not given"}
            if images is None:
                images = []
            """Call Rodin API, get the job uuid and subscription key"""
            files = [
                *[("images", (f"{i:04d}{img_suffix}", base64.b64decode(img) if isinstance(img, str) else img)) for i, (img_suffix, img) in enumerate(images)],
                ("tier", (None, "Gen-2.5-Medium")),
                ("mesh_mode", (None, "Raw")),
                ("texture_mode", (None, "high")),
            ]
            if text_prompt:
                files.append(("prompt", (None, text_prompt)))
            if bbox_condition:
                files.append(("bbox_condition", (None, json.dumps(bbox_condition))))
            response = requests.post(
                "https://hyperhuman.deemos.com/api/v2/rodin",
                headers={
                    "Authorization": f"Bearer {api_key}",
                },
                files=files,
                timeout=60,
            )
            data = response.json()
            return data
        except Exception as e:
            return {"error": str(e)}

    def create_rodin_job_fal_ai(
            self,
            text_prompt: str=None,
            images: list[tuple[str, str]]=None,
            bbox_condition=None
        ):
        try:
            api_key = self._get_hyper3d_api_key()
            if not api_key:
                return {"error": "Hyper3D API key is not given"}
            req_data = {
                "tier": "Gen-2.5-Medium",
            }
            if images:
                req_data["image_urls"] = [
                    image if isinstance(image, str) else
                    f"data:image/{image[0].lstrip('.').lower().replace('jpg', 'jpeg')};base64,{image[1]}"
                    for image in images
                ]
            if text_prompt:
                req_data["prompt"] = text_prompt
            if bbox_condition:
                # v2.5 takes an object, not the [length, width, height] list.
                length, width, height = bbox_condition
                req_data["bbox_condition"] = {"length": length, "width": width, "height": height}
            response = requests.post(
                ("https://queue.fal.run/fal-ai/hyper3d/rodin/v2.5"
                 if images else "https://queue.fal.run/fal-ai/hyper3d/rodin/v2.5/text-to-3d"),
                headers={
                    "Authorization": f"Key {api_key}",
                    "Content-Type": "application/json",
                },
                json=req_data,
                timeout=60,
            )
            data = response.json()
            return data
        except Exception as e:
            return {"error": str(e)}

    def poll_rodin_job_status(self, *args, **kwargs):
        if premium_active():
            return premium_poll_fal_job(kwargs.get("request_id") or kwargs.get("subscription_key"))
        match bpy.context.scene.blendermcp_hyper3d_mode:
            case "MAIN_SITE":
                return self.poll_rodin_job_status_main_site(*args, **kwargs)
            case "FAL_AI":
                return self.poll_rodin_job_status_fal_ai(*args, **kwargs)
            case _:
                return f"Error: Unknown Hyper3D Rodin mode!"

    def poll_rodin_job_status_main_site(self, subscription_key: str):
        """Call the job status API to get the job status"""
        api_key = self._get_hyper3d_api_key()
        if not api_key:
            return {"error": "Hyper3D API key is not given"}
        response = requests.post(
            "https://hyperhuman.deemos.com/api/v2/status",
            headers={
                "Authorization": f"Bearer {api_key}",
            },
            json={
                "subscription_key": subscription_key,
            },
            timeout=30,
        )
        data = response.json()
        return {
            "status_list": [i["status"] for i in data["jobs"]]
        }

    def poll_rodin_job_status_fal_ai(self, request_id: str):
        """Call the job status API to get the job status"""
        api_key = self._get_hyper3d_api_key()
        if not api_key:
            return {"error": "Hyper3D API key is not given"}
        response = requests.get(
            f"https://queue.fal.run/fal-ai/hyper3d/requests/{request_id}/status",
            headers={
                "Authorization": f"KEY {api_key}",
            },
            timeout=30,
        )
        data = response.json()
        return data

    @staticmethod
    def _clean_imported_glb(filepath, mesh_name=None):
        # Get the set of existing objects before import
        existing_objects = set(bpy.data.objects)

        # Import the GLB file
        bpy.ops.import_scene.gltf(filepath=filepath)

        # Ensure the context is updated
        bpy.context.view_layer.update()

        # Get all imported objects
        imported_objects = list(set(bpy.data.objects) - existing_objects)
        # imported_objects = [obj for obj in bpy.context.view_layer.objects if obj.select_get()]

        if not imported_objects:
            print("Error: No objects were imported.")
            return

        # Identify the mesh object
        mesh_obj = None

        if len(imported_objects) == 1 and imported_objects[0].type == 'MESH':
            mesh_obj = imported_objects[0]
            print("Single mesh imported, no cleanup needed.")
        else:
            if len(imported_objects) == 2:
                empty_objs = [i for i in imported_objects if i.type == "EMPTY"]
                if len(empty_objs) != 1:
                    print("Error: Expected an empty node with one mesh child or a single mesh object.")
                    return
                parent_obj = empty_objs.pop()
                if len(parent_obj.children) == 1:
                    potential_mesh = parent_obj.children[0]
                    if potential_mesh.type == 'MESH':
                        print("GLB structure confirmed: Empty node with one mesh child.")

                        # Unparent the mesh from the empty node
                        potential_mesh.parent = None

                        # Remove the empty node
                        bpy.data.objects.remove(parent_obj)
                        print("Removed empty node, keeping only the mesh.")

                        mesh_obj = potential_mesh
                    else:
                        print("Error: Child is not a mesh object.")
                        return
                else:
                    print("Error: Expected an empty node with one mesh child or a single mesh object.")
                    return
            else:
                print("Error: Expected an empty node with one mesh child or a single mesh object.")
                return

        # Rename the mesh if needed
        try:
            if mesh_obj and mesh_obj.name is not None and mesh_name:
                mesh_obj.name = mesh_name
                if mesh_obj.data.name is not None:
                    mesh_obj.data.name = mesh_name
                print(f"Mesh renamed to: {mesh_name}")
        except Exception as e:
            print("Having issue with renaming, give up renaming.")

        return mesh_obj

    def import_generated_asset(self, *args, **kwargs):
        if premium_active():
            return premium_import_job(kwargs.get("request_id") or kwargs.get("task_uuid"), kwargs.get("name"))
        match bpy.context.scene.blendermcp_hyper3d_mode:
            case "MAIN_SITE":
                return self.import_generated_asset_main_site(*args, **kwargs)
            case "FAL_AI":
                return self.import_generated_asset_fal_ai(*args, **kwargs)
            case _:
                return f"Error: Unknown Hyper3D Rodin mode!"

    def import_generated_asset_main_site(self, task_uuid: str, name: str):
        """Fetch the generated asset, import into blender"""
        api_key = self._get_hyper3d_api_key()
        if not api_key:
            return {"succeed": False, "error": "Hyper3D API key is not given"}
        response = requests.post(
            "https://hyperhuman.deemos.com/api/v2/download",
            headers={
                "Authorization": f"Bearer {api_key}",
            },
            json={
                'task_uuid': task_uuid
            },
            timeout=30,
        )
        data_ = response.json()
        temp_file = None
        for i in data_["list"]:
            if i["name"].endswith(".glb"):
                temp_file = tempfile.NamedTemporaryFile(
                    delete=False,
                    prefix=task_uuid,
                    suffix=".glb",
                )

                try:
                    # Download the content
                    response = requests.get(i["url"], stream=True, timeout=120)
                    response.raise_for_status()  # Raise an exception for HTTP errors

                    # Write the content to the temporary file
                    for chunk in response.iter_content(chunk_size=8192):
                        temp_file.write(chunk)

                    # Close the file
                    temp_file.close()

                except Exception as e:
                    # Clean up the file if there's an error
                    temp_file.close()
                    os.unlink(temp_file.name)
                    return {"succeed": False, "error": str(e)}

                break
        else:
            return {"succeed": False, "error": "Generation failed. Please first make sure that all jobs of the task are done and then try again later."}

        try:
            obj = self._clean_imported_glb(
                filepath=temp_file.name,
                mesh_name=name
            )
            result = {
                "name": obj.name,
                "type": obj.type,
                "location": [obj.location.x, obj.location.y, obj.location.z],
                "rotation": [obj.rotation_euler.x, obj.rotation_euler.y, obj.rotation_euler.z],
                "scale": [obj.scale.x, obj.scale.y, obj.scale.z],
            }

            if obj.type == "MESH":
                bounding_box = self._get_aabb(obj)
                result["world_bounding_box"] = bounding_box

            return {
                "succeed": True, **result
            }
        except Exception as e:
            return {"succeed": False, "error": str(e)}

    def import_generated_asset_fal_ai(self, request_id: str, name: str):
        """Fetch the generated asset, import into blender"""
        api_key = self._get_hyper3d_api_key()
        if not api_key:
            return {"succeed": False, "error": "Hyper3D API key is not given"}
        response = requests.get(
            f"https://queue.fal.run/fal-ai/hyper3d/requests/{request_id}",
            headers={
                "Authorization": f"Key {api_key}",
            },
            timeout=30,
        )
        data_ = response.json()
        temp_file = None

        temp_file = tempfile.NamedTemporaryFile(
            delete=False,
            prefix=request_id,
            suffix=".glb",
        )

        try:
            # Download the content
            response = requests.get(data_["model_mesh"]["url"], stream=True, timeout=120)
            response.raise_for_status()  # Raise an exception for HTTP errors

            # Write the content to the temporary file
            for chunk in response.iter_content(chunk_size=8192):
                temp_file.write(chunk)

            # Close the file
            temp_file.close()

        except Exception as e:
            # Clean up the file if there's an error
            temp_file.close()
            os.unlink(temp_file.name)
            return {"succeed": False, "error": str(e)}

        try:
            obj = self._clean_imported_glb(
                filepath=temp_file.name,
                mesh_name=name
            )
            result = {
                "name": obj.name,
                "type": obj.type,
                "location": [obj.location.x, obj.location.y, obj.location.z],
                "rotation": [obj.rotation_euler.x, obj.rotation_euler.y, obj.rotation_euler.z],
                "scale": [obj.scale.x, obj.scale.y, obj.scale.z],
            }

            if obj.type == "MESH":
                bounding_box = self._get_aabb(obj)
                result["world_bounding_box"] = bounding_box

            return {
                "succeed": True, **result
            }
        except Exception as e:
            return {"succeed": False, "error": str(e)}
    #endregion
 
    #region Sketchfab API
    def get_sketchfab_status(self):
        """Get the current status of Sketchfab integration"""
        enabled = bpy.context.scene.blendermcp_use_sketchfab
        api_key = self._get_sketchfab_api_key()

        # Test the API key if present
        if api_key and enabled:
            try:
                headers = {
                    "Authorization": f"Token {api_key}"
                }

                response = requests.get(
                    "https://api.sketchfab.com/v3/me",
                    headers=headers,
                    timeout=30  # Add timeout of 30 seconds
                )

                if response.status_code == 200:
                    user_data = response.json()
                    username = user_data.get("username", "Unknown user")
                    return {
                        "enabled": True,
                        "message": f"Sketchfab integration is enabled and ready to use. Logged in as: {username}"
                    }
                else:
                    return {
                        "enabled": False,
                        "message": f"Sketchfab API key seems invalid. Status code: {response.status_code}"
                    }
            except requests.exceptions.Timeout:
                return {
                    "enabled": False,
                    "message": "Timeout connecting to Sketchfab API. Check your internet connection."
                }
            except Exception as e:
                return {
                    "enabled": False,
                    "message": f"Error testing Sketchfab API key: {str(e)}"
                }

        if enabled and api_key:
            return {"enabled": True, "message": "Sketchfab integration is enabled and ready to use."}
        elif enabled and not api_key:
            return {
                "enabled": False,
                "message": """Sketchfab integration is currently enabled, but API key is not given. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Keep the 'Use Sketchfab' checkbox checked
                            3. Enter your Sketchfab API Key
                            4. Restart the connection to Claude"""
            }
        else:
            return {
                "enabled": False,
                "message": """Sketchfab integration is currently disabled. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Check the 'Use assets from Sketchfab' checkbox
                            3. Enter your Sketchfab API Key
                            4. Restart the connection to Claude"""
            }

    def search_sketchfab_models(self, query, categories=None, count=20, downloadable=True):
        """Search for models on Sketchfab based on query and optional filters"""
        try:
            api_key = self._get_sketchfab_api_key()
            if not api_key:
                return {"error": "Sketchfab API key is not configured"}

            # Build search parameters with exact fields from Sketchfab API docs
            params = {
                "type": "models",
                "q": query,
                "count": count,
                "downloadable": downloadable,
                "archives_flavours": False
            }

            if categories:
                params["categories"] = categories

            # Make API request to Sketchfab search endpoint
            # The proper format according to Sketchfab API docs for API key auth
            headers = {
                "Authorization": f"Token {api_key}"
            }


            # Use the search endpoint as specified in the API documentation
            response = requests.get(
                "https://api.sketchfab.com/v3/search",
                headers=headers,
                params=params,
                timeout=30  # Add timeout of 30 seconds
            )

            if response.status_code == 401:
                return {"error": "Authentication failed (401). Check your API key."}

            if response.status_code != 200:
                return {"error": f"API request failed with status code {response.status_code}"}

            response_data = response.json()

            # Safety check on the response structure
            if response_data is None:
                return {"error": "Received empty response from Sketchfab API"}

            # Handle 'results' potentially missing from response
            results = response_data.get("results", [])
            if not isinstance(results, list):
                return {"error": f"Unexpected response format from Sketchfab API: {response_data}"}

            return response_data

        except requests.exceptions.Timeout:
            return {"error": "Request timed out. Check your internet connection."}
        except json.JSONDecodeError as e:
            return {"error": f"Invalid JSON response from Sketchfab API: {str(e)}"}
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"error": str(e)}

    def get_sketchfab_model_preview(self, uid):
        """Get thumbnail preview image of a Sketchfab model by its UID"""
        try:
            import base64
            
            api_key = self._get_sketchfab_api_key()
            if not api_key:
                return {"error": "Sketchfab API key is not configured"}

            headers = {"Authorization": f"Token {api_key}"}
            
            # Get model info which includes thumbnails
            response = requests.get(
                f"https://api.sketchfab.com/v3/models/{uid}",
                headers=headers,
                timeout=30
            )
            
            if response.status_code == 401:
                return {"error": "Authentication failed (401). Check your API key."}
            
            if response.status_code == 404:
                return {"error": f"Model not found: {uid}"}
            
            if response.status_code != 200:
                return {"error": f"Failed to get model info: {response.status_code}"}
            
            data = response.json()
            thumbnails = data.get("thumbnails", {}).get("images", [])
            
            if not thumbnails:
                return {"error": "No thumbnail available for this model"}
            
            # Find a suitable thumbnail (prefer medium size ~640px)
            selected_thumbnail = None
            for thumb in thumbnails:
                width = thumb.get("width", 0)
                if 400 <= width <= 800:
                    selected_thumbnail = thumb
                    break
            
            # Fallback to the first available thumbnail
            if not selected_thumbnail:
                selected_thumbnail = thumbnails[0]
            
            thumbnail_url = selected_thumbnail.get("url")
            if not thumbnail_url:
                return {"error": "Thumbnail URL not found"}
            
            # Download the thumbnail image
            img_response = requests.get(thumbnail_url, timeout=30)
            if img_response.status_code != 200:
                return {"error": f"Failed to download thumbnail: {img_response.status_code}"}
            
            # Encode image as base64
            image_data = base64.b64encode(img_response.content).decode('ascii')
            
            # Determine format from content type or URL
            content_type = img_response.headers.get("Content-Type", "")
            if "png" in content_type or thumbnail_url.endswith(".png"):
                img_format = "png"
            else:
                img_format = "jpeg"
            
            # Get additional model info for context
            model_name = data.get("name", "Unknown")
            author = data.get("user", {}).get("username", "Unknown")
            
            return {
                "success": True,
                "image_data": image_data,
                "format": img_format,
                "model_name": model_name,
                "author": author,
                "uid": uid,
                "thumbnail_width": selected_thumbnail.get("width"),
                "thumbnail_height": selected_thumbnail.get("height")
            }
            
        except requests.exceptions.Timeout:
            return {"error": "Request timed out. Check your internet connection."}
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"error": f"Failed to get model preview: {str(e)}"}

    def download_sketchfab_model(self, uid, normalize_size=False, target_size=1.0):
        """Download a model from Sketchfab by its UID
        
        Parameters:
        - uid: The unique identifier of the Sketchfab model
        - normalize_size: If True, scale the model so its largest dimension equals target_size
        - target_size: The target size in Blender units (meters) for the largest dimension
        """
        try:
            api_key = self._get_sketchfab_api_key()
            if not api_key:
                return {"error": "Sketchfab API key is not configured"}

            # Use proper authorization header for API key auth
            headers = {
                "Authorization": f"Token {api_key}"
            }

            # Request download URL using the exact endpoint from the documentation
            download_endpoint = f"https://api.sketchfab.com/v3/models/{uid}/download"

            response = requests.get(
                download_endpoint,
                headers=headers,
                timeout=30  # Add timeout of 30 seconds
            )

            if response.status_code == 401:
                return {"error": "Authentication failed (401). Check your API key."}

            if response.status_code != 200:
                return {"error": f"Download request failed with status code {response.status_code}"}

            data = response.json()

            # Safety check for None data
            if data is None:
                return {"error": "Received empty response from Sketchfab API for download request"}

            # Extract download URL with safety checks
            gltf_data = data.get("gltf")
            if not gltf_data:
                return {"error": "No gltf download URL available for this model. Response: " + str(data)}

            download_url = gltf_data.get("url")
            if not download_url:
                return {"error": "No download URL available for this model. Make sure the model is downloadable and you have access."}

            # Download the model (already has timeout)
            model_response = requests.get(download_url, timeout=60)  # 60 second timeout

            if model_response.status_code != 200:
                return {"error": f"Model download failed with status code {model_response.status_code}"}

            # Save to temporary file
            temp_dir = tempfile.mkdtemp()
            zip_file_path = os.path.join(temp_dir, f"{uid}.zip")

            with open(zip_file_path, "wb") as f:
                f.write(model_response.content)

            # Extract the zip file with enhanced security
            with zipfile.ZipFile(zip_file_path, 'r') as zip_ref:
                # More secure zip slip prevention
                for file_info in zip_ref.infolist():
                    # Get the path of the file
                    file_path = file_info.filename

                    # Convert directory separators to the current OS style
                    # This handles both / and \ in zip entries
                    target_path = os.path.join(temp_dir, os.path.normpath(file_path))

                    # Get absolute paths for comparison
                    abs_temp_dir = os.path.abspath(temp_dir)
                    abs_target_path = os.path.abspath(target_path)

                    # Ensure the normalized path doesn't escape the target directory
                    if not abs_target_path.startswith(abs_temp_dir):
                        with suppress(Exception):
                            shutil.rmtree(temp_dir)
                        return {"error": "Security issue: Zip contains files with path traversal attempt"}

                    # Additional explicit check for directory traversal
                    if ".." in file_path:
                        with suppress(Exception):
                            shutil.rmtree(temp_dir)
                        return {"error": "Security issue: Zip contains files with directory traversal sequence"}

                # If all files passed security checks, extract them
                zip_ref.extractall(temp_dir)

            # Find the main glTF file
            gltf_files = [f for f in os.listdir(temp_dir) if f.endswith('.gltf') or f.endswith('.glb')]

            if not gltf_files:
                with suppress(Exception):
                    shutil.rmtree(temp_dir)
                return {"error": "No glTF file found in the downloaded model"}

            main_file = os.path.join(temp_dir, gltf_files[0])

            # Import the model
            bpy.ops.import_scene.gltf(filepath=main_file)

            # Get the imported objects
            imported_objects = list(bpy.context.selected_objects)
            imported_object_names = [obj.name for obj in imported_objects]

            # Clean up temporary files
            with suppress(Exception):
                shutil.rmtree(temp_dir)

            # Find root objects (objects without parents in the imported set)
            root_objects = [obj for obj in imported_objects if obj.parent is None]

            # Helper function to recursively get all mesh children
            def get_all_mesh_children(obj):
                """Recursively collect all mesh objects in the hierarchy"""
                meshes = []
                if obj.type == 'MESH':
                    meshes.append(obj)
                for child in obj.children:
                    meshes.extend(get_all_mesh_children(child))
                return meshes

            # Collect ALL meshes from the entire hierarchy (starting from roots)
            all_meshes = []
            for obj in root_objects:
                all_meshes.extend(get_all_mesh_children(obj))
            
            if all_meshes:
                # Calculate combined world bounding box for all meshes
                all_min = mathutils.Vector((float('inf'), float('inf'), float('inf')))
                all_max = mathutils.Vector((float('-inf'), float('-inf'), float('-inf')))
                
                for mesh_obj in all_meshes:
                    # Get world-space bounding box corners
                    for corner in mesh_obj.bound_box:
                        world_corner = mesh_obj.matrix_world @ mathutils.Vector(corner)
                        all_min.x = min(all_min.x, world_corner.x)
                        all_min.y = min(all_min.y, world_corner.y)
                        all_min.z = min(all_min.z, world_corner.z)
                        all_max.x = max(all_max.x, world_corner.x)
                        all_max.y = max(all_max.y, world_corner.y)
                        all_max.z = max(all_max.z, world_corner.z)
                
                # Calculate dimensions
                dimensions = [
                    all_max.x - all_min.x,
                    all_max.y - all_min.y,
                    all_max.z - all_min.z
                ]
                max_dimension = max(dimensions)
                
                # Apply normalization if requested
                scale_applied = 1.0
                if normalize_size and max_dimension > 0:
                    scale_factor = target_size / max_dimension
                    scale_applied = scale_factor
                    
                    # ✅ Only apply scale to ROOT objects (not children!)
                    # Child objects inherit parent's scale through matrix_world
                    for root in root_objects:
                        root.scale = (
                            root.scale.x * scale_factor,
                            root.scale.y * scale_factor,
                            root.scale.z * scale_factor
                        )
                    
                    # Update the scene to recalculate matrix_world for all objects
                    bpy.context.view_layer.update()
                    
                    # Recalculate bounding box after scaling
                    all_min = mathutils.Vector((float('inf'), float('inf'), float('inf')))
                    all_max = mathutils.Vector((float('-inf'), float('-inf'), float('-inf')))
                    
                    for mesh_obj in all_meshes:
                        for corner in mesh_obj.bound_box:
                            world_corner = mesh_obj.matrix_world @ mathutils.Vector(corner)
                            all_min.x = min(all_min.x, world_corner.x)
                            all_min.y = min(all_min.y, world_corner.y)
                            all_min.z = min(all_min.z, world_corner.z)
                            all_max.x = max(all_max.x, world_corner.x)
                            all_max.y = max(all_max.y, world_corner.y)
                            all_max.z = max(all_max.z, world_corner.z)
                    
                    dimensions = [
                        all_max.x - all_min.x,
                        all_max.y - all_min.y,
                        all_max.z - all_min.z
                    ]
                
                world_bounding_box = [[all_min.x, all_min.y, all_min.z], [all_max.x, all_max.y, all_max.z]]
            else:
                world_bounding_box = None
                dimensions = None
                scale_applied = 1.0

            result = {
                "success": True,
                "message": "Model imported successfully",
                "imported_objects": imported_object_names
            }
            
            if world_bounding_box:
                result["world_bounding_box"] = world_bounding_box
            if dimensions:
                result["dimensions"] = [round(d, 4) for d in dimensions]
            if normalize_size:
                result["scale_applied"] = round(scale_applied, 6)
                result["normalized"] = True
            
            return result

        except requests.exceptions.Timeout:
            return {"error": "Request timed out. Check your internet connection and try again with a simpler model."}
        except json.JSONDecodeError as e:
            return {"error": f"Invalid JSON response from Sketchfab API: {str(e)}"}
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"error": f"Failed to download model: {str(e)}"}
    #endregion

    #region Poly Pizza API
    def get_polypizza_status(self):
        """Get the current status of Poly Pizza integration"""
        enabled = bpy.context.scene.blendermcp_use_polypizza
        api_key = self._get_polypizza_api_key()

        if enabled and api_key:
            return {
                "enabled": True,
                "message": "Poly Pizza integration is enabled and ready to use."
            }
        elif enabled and not api_key:
            return {
                "enabled": False,
                "message": """Poly Pizza integration is currently enabled, but API key is not given. To enable it:
                            1. Get a free API key at https://poly.pizza/settings/api
                            2. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            3. Keep the 'Use Poly Pizza' checkbox checked
                            4. Enter your Poly Pizza API Key
                            5. Restart the connection to Claude"""
            }
        else:
            return {
                "enabled": False,
                "message": """Poly Pizza integration is currently disabled. To enable it:
                            1. Get a free API key at https://poly.pizza/settings/api
                            2. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            3. Check the 'Use assets from Poly Pizza' checkbox
                            4. Enter your Poly Pizza API Key
                            5. Restart the connection to Claude"""
            }

    def search_polypizza_models(self, query=None, category=None, licence=None,
                                animated=False, limit=20, page=None):
        """Search for models on Poly Pizza by keyword and/or filters

        Parameters:
        - query: Keyword to search for. When omitted, at least one filter is
                 required: the bare /search endpoint answers 400 without one.
        - category: Numeric category id (0-11); the MCP server resolves names
        - licence: Numeric licence id (0 = CC-BY, 1 = CC0); the MCP server resolves names
        - animated: When True, return only animated models
        - limit: Maximum number of results to return (the API caps a page at 32)
        - page: Optional 0-based page number
        """
        try:
            api_key = self._get_polypizza_api_key()
            if not api_key:
                return {"error": "Poly Pizza API key is not configured"}

            try:
                filters = _polypizza_filter_params(category, licence, animated)
            except ValueError as e:
                return {"error": str(e)}

            keyword = (query or "").strip()
            if not keyword and not filters:
                return {"error": (
                    "Poly Pizza needs a search keyword or at least one filter "
                    "(category, licence, or animated=True). An unfiltered listing of the "
                    "whole catalogue is rejected by the API with HTTP 400."
                )}

            # Limit and Page are Capitalized like the filters: lowercase
            # variants are silently ignored and the API then serves its
            # default page of 32.
            params = dict(filters)
            params["Limit"] = max(1, min(int(limit), 32))
            if page is not None:
                params["Page"] = page

            headers = dict(REQ_HEADERS)
            headers["x-auth-token"] = api_key

            if keyword:
                url = f"{POLYPIZZA_API_BASE}/search/{quote(keyword, safe='')}"
            else:
                url = f"{POLYPIZZA_API_BASE}/search"

            response = requests.get(url, headers=headers, params=params, timeout=30)

            if response.status_code in (401, 403):
                return {"error": f"Poly Pizza authentication failed ({response.status_code}). Check your API key."}

            if response.status_code == 400:
                return {"error": (
                    "Poly Pizza rejected the search parameters (400). Category must be an id in "
                    "0-11 and licence 0 (CC-BY) or 1 (CC0)."
                )}

            if response.status_code == 429:
                return {"error": "Poly Pizza rate limit exceeded (100 requests/second). Try again in a moment."}

            if response.status_code != 200:
                return {"error": f"Poly Pizza API request failed with status code {response.status_code}"}

            response_data = response.json()

            if response_data is None:
                return {"error": "Received empty response from Poly Pizza API"}

            results = response_data.get("results", [])
            if not isinstance(results, list):
                return {"error": f"Unexpected response format from Poly Pizza API: {response_data}"}

            return {
                "total": response_data.get("total", len(results)),
                "results": [_polypizza_summarize_model(m) for m in results if isinstance(m, dict)],
                "filters_applied": filters,
            }

        except requests.exceptions.Timeout:
            return {"error": "Request timed out. Check your internet connection."}
        except json.JSONDecodeError as e:
            return {"error": f"Invalid JSON response from Poly Pizza API: {str(e)}"}
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"error": str(e)}

    def download_polypizza_model(self, model_id, normalize_size=False, target_size=1.0):
        """Download a model from Poly Pizza by its ID

        Parameters:
        - model_id: The Poly Pizza model ID (from search_polypizza_models)
        - normalize_size: If True, scale the model so its largest dimension equals target_size
        - target_size: The target size in Blender units (meters) for the largest dimension
        """
        temp_dir = None
        try:
            api_key = self._get_polypizza_api_key()
            if not api_key:
                return {"error": "Poly Pizza API key is not configured"}

            headers = dict(REQ_HEADERS)
            headers["x-auth-token"] = api_key

            response = requests.get(
                f"{POLYPIZZA_API_BASE}/model/{quote(str(model_id), safe='')}",
                headers=headers,
                timeout=30
            )

            if response.status_code in (401, 403):
                return {"error": f"Poly Pizza authentication failed ({response.status_code}). Check your API key."}

            if response.status_code == 404:
                return {"error": f"No Poly Pizza model found with ID '{model_id}'"}

            if response.status_code != 200:
                return {"error": f"Poly Pizza model lookup failed with status code {response.status_code}"}

            model = response.json()

            if not isinstance(model, dict):
                return {"error": f"Unexpected response format from Poly Pizza API: {model}"}

            download_url = model.get("Download")
            if not download_url:
                return {"error": f"Poly Pizza model '{model_id}' has no downloadable GLB file"}

            # The CDN takes no API key and must never be sent one: it is a
            # separate host from the API.
            file_response = requests.get(download_url, headers=dict(REQ_HEADERS), timeout=60)

            cdn_error = _polypizza_cdn_error(
                file_response.status_code,
                getattr(file_response, "headers", None),
                file_response.content or b"",
            )
            if cdn_error:
                return {"error": cdn_error}

            # Every Poly Pizza model is a single self-contained .glb - no zip,
            # no sidecar textures - so it goes straight to disk and into glTF import.
            safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(model_id)) or "model"
            temp_dir = tempfile.mkdtemp()
            glb_path = os.path.join(temp_dir, f"{safe_id}.glb")

            with open(glb_path, "wb") as f:
                f.write(file_response.content)

            bpy.ops.import_scene.gltf(filepath=glb_path)

            # Get the imported objects
            imported_objects = list(bpy.context.selected_objects)
            imported_object_names = [obj.name for obj in imported_objects]

            # Clean up temporary files
            with suppress(Exception):
                shutil.rmtree(temp_dir)
            temp_dir = None

            # Find root objects (objects without parents in the imported set)
            root_objects = [obj for obj in imported_objects if obj.parent is None]

            # 69% of the catalogue is CC-BY, so the credit line has to outlive
            # the session. Custom properties are saved into the .blend.
            attribution = model.get("Attribution") or ""
            licence = model.get("Licence") or ""
            for root in root_objects:
                root["polypizza_attribution"] = attribution
                root["polypizza_id"] = model.get("ID") or str(model_id)
                root["polypizza_licence"] = licence

            # Helper function to recursively get all mesh children
            def get_all_mesh_children(obj):
                """Recursively collect all mesh objects in the hierarchy"""
                meshes = []
                if obj.type == 'MESH':
                    meshes.append(obj)
                for child in obj.children:
                    meshes.extend(get_all_mesh_children(child))
                return meshes

            # Collect ALL meshes from the entire hierarchy (starting from roots)
            all_meshes = []
            for obj in root_objects:
                all_meshes.extend(get_all_mesh_children(obj))

            if all_meshes:
                # Calculate combined world bounding box for all meshes
                all_min = mathutils.Vector((float('inf'), float('inf'), float('inf')))
                all_max = mathutils.Vector((float('-inf'), float('-inf'), float('-inf')))

                for mesh_obj in all_meshes:
                    # Get world-space bounding box corners
                    for corner in mesh_obj.bound_box:
                        world_corner = mesh_obj.matrix_world @ mathutils.Vector(corner)
                        all_min.x = min(all_min.x, world_corner.x)
                        all_min.y = min(all_min.y, world_corner.y)
                        all_min.z = min(all_min.z, world_corner.z)
                        all_max.x = max(all_max.x, world_corner.x)
                        all_max.y = max(all_max.y, world_corner.y)
                        all_max.z = max(all_max.z, world_corner.z)

                # Calculate dimensions
                dimensions = [
                    all_max.x - all_min.x,
                    all_max.y - all_min.y,
                    all_max.z - all_min.z
                ]
                max_dimension = max(dimensions)

                # Apply normalization if requested
                scale_applied = 1.0
                if normalize_size and max_dimension > 0:
                    scale_factor = target_size / max_dimension
                    scale_applied = scale_factor

                    # Only apply scale to ROOT objects (not children!)
                    # Child objects inherit parent's scale through matrix_world
                    for root in root_objects:
                        root.scale = (
                            root.scale.x * scale_factor,
                            root.scale.y * scale_factor,
                            root.scale.z * scale_factor
                        )

                    # Update the scene to recalculate matrix_world for all objects
                    bpy.context.view_layer.update()

                    # Recalculate bounding box after scaling
                    all_min = mathutils.Vector((float('inf'), float('inf'), float('inf')))
                    all_max = mathutils.Vector((float('-inf'), float('-inf'), float('-inf')))

                    for mesh_obj in all_meshes:
                        for corner in mesh_obj.bound_box:
                            world_corner = mesh_obj.matrix_world @ mathutils.Vector(corner)
                            all_min.x = min(all_min.x, world_corner.x)
                            all_min.y = min(all_min.y, world_corner.y)
                            all_min.z = min(all_min.z, world_corner.z)
                            all_max.x = max(all_max.x, world_corner.x)
                            all_max.y = max(all_max.y, world_corner.y)
                            all_max.z = max(all_max.z, world_corner.z)

                    dimensions = [
                        all_max.x - all_min.x,
                        all_max.y - all_min.y,
                        all_max.z - all_min.z
                    ]

                world_bounding_box = [[all_min.x, all_min.y, all_min.z], [all_max.x, all_max.y, all_max.z]]
            else:
                world_bounding_box = None
                dimensions = None
                scale_applied = 1.0

            result = {
                "success": True,
                "message": "Model imported successfully",
                "imported_objects": imported_object_names,
                "model_id": model.get("ID") or str(model_id),
                "title": model.get("Title"),
                "licence": licence,
                "attribution": attribution,
                "tri_count": model.get("Tri Count"),
            }

            if world_bounding_box:
                result["world_bounding_box"] = world_bounding_box
            if dimensions:
                result["dimensions"] = [round(d, 4) for d in dimensions]
            if normalize_size:
                result["scale_applied"] = round(scale_applied, 6)
                result["normalized"] = True

            return result

        except requests.exceptions.Timeout:
            return {"error": "Request timed out. Check your internet connection and try again."}
        except json.JSONDecodeError as e:
            return {"error": f"Invalid JSON response from Poly Pizza API: {str(e)}"}
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"error": f"Failed to download model: {str(e)}"}
        finally:
            if temp_dir:
                with suppress(Exception):
                    shutil.rmtree(temp_dir)
    #endregion

    #region Hunyuan3D
    def get_hunyuan3d_status(self):
        """Get the current status of Hunyuan3D integration"""
        if premium_active():
            return premium_integration_status("hunyuan3d", bpy.context.scene.blendermcp_use_hunyuan3d)
        enabled = bpy.context.scene.blendermcp_use_hunyuan3d
        hunyuan3d_mode = bpy.context.scene.blendermcp_hunyuan3d_mode
        secret_id = self._get_hunyuan3d_secret_id()
        secret_key = self._get_hunyuan3d_secret_key()
        api_url = self._get_hunyuan3d_api_url()
        if enabled:
            match hunyuan3d_mode:
                case "OFFICIAL_API":
                    if not secret_id or not secret_key:
                        return {
                            "enabled": False, 
                            "mode": hunyuan3d_mode, 
                            "message": """Hunyuan3D integration is currently enabled, but SecretId or SecretKey is not given. To enable it:
                                1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                                2. Keep the 'Use Tencent Hunyuan 3D model generation' checkbox checked
                                3. Choose the right platform and fill in the SecretId and SecretKey
                                4. Restart the connection to Claude"""
                        }
                case "LOCAL_API":
                    if not api_url:
                        return {
                            "enabled": False, 
                            "mode": hunyuan3d_mode, 
                            "message": """Hunyuan3D integration is currently enabled, but API URL  is not given. To enable it:
                                1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                                2. Keep the 'Use Tencent Hunyuan 3D model generation' checkbox checked
                                3. Choose the right platform and fill in the API URL
                                4. Restart the connection to Claude"""
                        }
                case _:
                    return {
                        "enabled": False, 
                        "message": "Hunyuan3D integration is enabled and mode is not supported."
                    }
            return {
                "enabled": True, 
                "mode": hunyuan3d_mode,
                "message": "Hunyuan3D integration is enabled and ready to use."
            }
        return {
            "enabled": False, 
            "message": """Hunyuan3D integration is currently disabled. To enable it:
                        1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                        2. Check the 'Use Tencent Hunyuan 3D model generation' checkbox
                        3. Restart the connection to Claude"""
        }
    
    @staticmethod
    def get_tencent_cloud_sign_headers(
        method: str,
        path: str,
        headParams: dict,
        data: dict,
        service: str,
        region: str,
        secret_id: str,
        secret_key: str,
        host: str = None
    ):
        """Generate the signature header required for Tencent Cloud API requests headers"""
        # Generate timestamp
        timestamp = int(time.time())
        date = datetime.utcfromtimestamp(timestamp).strftime("%Y-%m-%d")
        
        # If host is not provided, it is generated based on service and region.
        if not host:
            host = f"{service}.tencentcloudapi.com"
        
        endpoint = f"https://{host}"
        
        # Constructing the request body
        payload_str = json.dumps(data)
        
        # ************* Step 1: Concatenate the canonical request string *************
        canonical_uri = path
        canonical_querystring = ""
        ct = "application/json; charset=utf-8"
        canonical_headers = f"content-type:{ct}\nhost:{host}\nx-tc-action:{headParams.get('Action', '').lower()}\n"
        signed_headers = "content-type;host;x-tc-action"
        hashed_request_payload = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()
        
        canonical_request = (method + "\n" +
                            canonical_uri + "\n" +
                            canonical_querystring + "\n" +
                            canonical_headers + "\n" +
                            signed_headers + "\n" +
                            hashed_request_payload)

        # ************* Step 2: Construct the reception signature string *************
        credential_scope = f"{date}/{service}/tc3_request"
        hashed_canonical_request = hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
        string_to_sign = ("TC3-HMAC-SHA256" + "\n" +
                        str(timestamp) + "\n" +
                        credential_scope + "\n" +
                        hashed_canonical_request)

        # ************* Step 3: Calculate the signature *************
        def sign(key, msg):
            return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

        secret_date = sign(("TC3" + secret_key).encode("utf-8"), date)
        secret_service = sign(secret_date, service)
        secret_signing = sign(secret_service, "tc3_request")
        signature = hmac.new(
            secret_signing, 
            string_to_sign.encode("utf-8"), 
            hashlib.sha256
        ).hexdigest()

        # ************* Step 4: Connect Authorization *************
        authorization = ("TC3-HMAC-SHA256" + " " +
                        "Credential=" + secret_id + "/" + credential_scope + ", " +
                        "SignedHeaders=" + signed_headers + ", " +
                        "Signature=" + signature)

        # Constructing request headers
        headers = {
            "Authorization": authorization,
            "Content-Type": "application/json; charset=utf-8",
            "Host": host,
            "X-TC-Action": headParams.get("Action", ""),
            "X-TC-Timestamp": str(timestamp),
            "X-TC-Version": headParams.get("Version", ""),
            "X-TC-Region": region
        }

        return headers, endpoint

    def create_hunyuan_job(self, *args, quality=None, **kwargs):
        # quality is Premium-only; your own Tencent key has no such option.
        if premium_active():
            return premium_create_hunyuan_job(*args, quality=quality, **kwargs)
        match bpy.context.scene.blendermcp_hunyuan3d_mode:
            case "OFFICIAL_API":
                return self.create_hunyuan_job_main_site(*args, **kwargs)
            case "LOCAL_API":
                return self.create_hunyuan_job_local_site(*args, **kwargs)
            case _:
                return f"Error: Unknown Hunyuan3D mode!"

    def create_hunyuan_job_main_site(
        self,
        text_prompt: str = None,
        image: str = None
    ):
        try:
            secret_id = self._get_hunyuan3d_secret_id()
            secret_key = self._get_hunyuan3d_secret_key()

            if not secret_id or not secret_key:
                return {"error": "SecretId or SecretKey is not given"}

            # Parameter verification
            if not text_prompt and not image:
                return {"error": "Prompt or Image is required"}
            if text_prompt and image:
                return {"error": "Prompt and Image cannot be provided simultaneously"}
            profile = hunyuan_api_profile(
                getattr(bpy.context.scene, "blendermcp_hunyuan3d_intl_pro", False))
            service = profile["service"]
            action = profile["submit_action"]
            version = profile["version"]
            region = profile["region"]

            headParams={
                "Action": action,
                "Version": version,
                "Region": region,
            }

            # Constructing request parameters
            data = profile["submit_body"]

            # Handling text prompts
            if text_prompt:
                if len(text_prompt) > 1024:
                    return {"error": "Prompt exceeds 1024 characters limit"}
                data["Prompt"] = text_prompt

            # Handling image
            if image:
                if re.match(r'^https?://', image, re.IGNORECASE) is not None:
                    data["ImageUrl"] = image
                else:
                    try:
                        # Convert to Base64 format
                        image_base64 = base64.b64encode(_read_image_file(image)).decode("ascii")
                        data["ImageBase64"] = image_base64
                    except Exception as e:
                        return {"error": f"Image encoding failed: {str(e)}"}
            
            # Get signed headers
            headers, endpoint = self.get_tencent_cloud_sign_headers("POST", "/", headParams, data, service, region, secret_id, secret_key)

            response = requests.post(
                endpoint,
                headers = headers,
                data = json.dumps(data),
                timeout=30,
            )

            if response.status_code == 200:
                return response.json()
            return {
                "error": f"API request failed with status {response.status_code}: {response}"
            }
        except Exception as e:
            return {"error": str(e)}

    def create_hunyuan_job_local_site(
        self,
        text_prompt: str = None,
        image: str = None):
        try:
            base_url = self._get_hunyuan3d_api_url().rstrip('/')
            octree_resolution = bpy.context.scene.blendermcp_hunyuan3d_octree_resolution
            num_inference_steps = bpy.context.scene.blendermcp_hunyuan3d_num_inference_steps
            guidance_scale = bpy.context.scene.blendermcp_hunyuan3d_guidance_scale
            texture = bpy.context.scene.blendermcp_hunyuan3d_texture

            if not base_url:
                return {"error": "API URL is not given"}
            # Parameter verification
            if not text_prompt and not image:
                return {"error": "Prompt or Image is required"}

            # Constructing request parameters
            data = {
                "octree_resolution": octree_resolution,
                "num_inference_steps": num_inference_steps,
                "guidance_scale": guidance_scale,
                "texture": texture,
            }

            # Handling text prompts
            if text_prompt:
                data["text"] = text_prompt

            # Handling image
            if image:
                if re.match(r'^https?://', image, re.IGNORECASE) is not None:
                    try:
                        image_base64 = base64.b64encode(_fetch_public_image(image)).decode("ascii")
                        data["image"] = image_base64
                    except Exception as e:
                        return {"error": f"Failed to download or encode image: {str(e)}"}
                else:
                    try:
                        # Convert to Base64 format
                        image_base64 = base64.b64encode(_read_image_file(image)).decode("ascii")
                        data["image"] = image_base64
                    except Exception as e:
                        return {"error": f"Image encoding failed: {str(e)}"}

            # The local server generates synchronously, so allow it minutes to reply.
            response = requests.post(
                f"{base_url}/generate",
                json = data,
                timeout=(10, 600),
            )

            if response.status_code != 200:
                return {
                    "error": f"Generation failed: {response.text}"
                }
        
            # Decode base64 and save to temporary file
            with tempfile.NamedTemporaryFile(delete=False, suffix=".glb") as temp_file:
                temp_file.write(response.content)
                temp_file_name = temp_file.name

            # Import the GLB file in the main thread
            def import_handler():
                bpy.ops.import_scene.gltf(filepath=temp_file_name)
                os.unlink(temp_file.name)
                return None
            
            bpy.app.timers.register(import_handler)

            return {
                "status": "DONE",
                "message": "Generation and Import glb succeeded"
            }
        except Exception as e:
            print(f"An error occurred: {e}")
            return {"error": str(e)}
        
    
    def poll_hunyuan_job_status(self, *args, **kwargs):
        if premium_active():
            return premium_poll_hunyuan_job_status(*args, **kwargs)
        return self.poll_hunyuan_job_status_ai(*args, **kwargs)
    
    def poll_hunyuan_job_status_ai(self, job_id: str):
        """Call the job status API to get the job status"""
        print(job_id)
        try:
            secret_id = self._get_hunyuan3d_secret_id()
            secret_key = self._get_hunyuan3d_secret_key()

            if not secret_id or not secret_key:
                return {"error": "SecretId or SecretKey is not given"}
            if not job_id:
                return {"error": "JobId is required"}
            
            profile = hunyuan_api_profile(
                getattr(bpy.context.scene, "blendermcp_hunyuan3d_intl_pro", False))
            service = profile["service"]
            action = profile["query_action"]
            version = profile["version"]
            region = profile["region"]

            headParams={
                "Action": action,
                "Version": version,
                "Region": region,
            }

            clean_job_id = job_id.removeprefix("job_")
            data = {
                "JobId": clean_job_id
            }

            headers, endpoint = self.get_tencent_cloud_sign_headers("POST", "/", headParams, data, service, region, secret_id, secret_key)

            response = requests.post(
                endpoint,
                headers=headers,
                data=json.dumps(data),
                timeout=30,
            )

            if response.status_code == 200:
                return response.json()
            return {
                "error": f"API request failed with status {response.status_code}: {response}"
            }
        except Exception as e:
            return {"error": str(e)}

    def import_generated_asset_hunyuan(self, *args, **kwargs):
        if premium_active():
            return premium_import_generated_asset_hunyuan(*args, **kwargs)
        return self.import_generated_asset_hunyuan_ai(*args, **kwargs)
            
    def _import_hunyuan_glb(self, name: str, glb_url: str):
        temp_dir = tempfile.mkdtemp(prefix="hunyuan_glb_")
        glb_path = osp.join(temp_dir, "model.glb")
        try:
            glb_response = requests.get(glb_url, stream=True, timeout=120)
            glb_response.raise_for_status()
            with open(glb_path, "wb") as f:
                for chunk in glb_response.iter_content(chunk_size=8192):
                    f.write(chunk)
            bpy.ops.import_scene.gltf(filepath=glb_path)
            imported_objs = [obj for obj in bpy.context.selected_objects if obj.type == 'MESH']
            if not imported_objs:
                return {"succeed": False, "error": "No mesh objects imported from GLB"}
            obj = imported_objs[0]
            if name:
                obj.name = name
            result = {
                "name": obj.name, "type": obj.type,
                "location": [obj.location.x, obj.location.y, obj.location.z],
                "rotation": [obj.rotation_euler.x, obj.rotation_euler.y, obj.rotation_euler.z],
                "scale": [obj.scale.x, obj.scale.y, obj.scale.z],
            }
            if obj.type == "MESH":
                result["world_bounding_box"] = self._get_aabb(obj)
            return {"succeed": True, **result}
        except Exception as e:
            return {"succeed": False, "error": str(e)}
        finally:
            with suppress(Exception):
                shutil.rmtree(temp_dir)

    def import_generated_asset_hunyuan_ai(self, name: str, zip_file_url: str):
        if not zip_file_url:
            return {"error": "No file URL provided"}
        
        # Validate URL
        if not re.match(r'^https?://', zip_file_url, re.IGNORECASE):
            return {"error": "Invalid URL format. Must start with http:// or https://"}

        # Prefer GLB (self-contained with materials) over OBJ/ZIP (API 3.0 returns .glb URLs)
        url_path = zip_file_url.split('?', 1)[0].split('#', 1)[0].lower()
        if url_path.endswith('.glb'):
            return self._import_hunyuan_glb(name, zip_file_url)

        # Fallback: ZIP/OBJ import (legacy)
        temp_dir = tempfile.mkdtemp(prefix="tencent_obj_")
        zip_file_path = osp.join(temp_dir, "model.zip")
        obj_file_path = osp.join(temp_dir, "model.obj")
        try:
            zip_response = requests.get(zip_file_url, stream=True, timeout=120)
            zip_response.raise_for_status()
            with open(zip_file_path, "wb") as f:
                for chunk in zip_response.iter_content(chunk_size=8192):
                    f.write(chunk)
            with zipfile.ZipFile(zip_file_path, "r") as zip_ref:
                # Mirror the Sketchfab zip-slip checks before extractall.
                abs_temp_dir = os.path.abspath(temp_dir)
                for file_info in zip_ref.infolist():
                    file_path = file_info.filename
                    target_path = os.path.join(temp_dir, os.path.normpath(file_path))
                    abs_target_path = os.path.abspath(target_path)
                    if not abs_target_path.startswith(abs_temp_dir + os.sep) and abs_target_path != abs_temp_dir:
                        return {
                            "succeed": False,
                            "error": "Security issue: Zip contains files with path traversal attempt",
                        }
                    if ".." in file_path:
                        return {
                            "succeed": False,
                            "error": "Security issue: Zip contains files with directory traversal sequence",
                        }
                zip_ref.extractall(temp_dir)
            for file in os.listdir(temp_dir):
                if file.endswith(".obj"):
                    obj_file_path = osp.join(temp_dir, file)
            if not osp.exists(obj_file_path):
                return {"succeed": False, "error": "OBJ file not found after extraction"}
            if bpy.app.version>=(4, 0, 0):
                bpy.ops.wm.obj_import(filepath=obj_file_path)
            else:
                bpy.ops.import_scene.obj(filepath=obj_file_path)
            imported_objs = [obj for obj in bpy.context.selected_objects if obj.type == 'MESH']
            if not imported_objs:
                return {"succeed": False, "error": "No mesh objects imported"}
            obj = imported_objs[0]
            if name:
                obj.name = name
            result = {
                "name": obj.name, "type": obj.type,
                "location": [obj.location.x, obj.location.y, obj.location.z],
                "rotation": [obj.rotation_euler.x, obj.rotation_euler.y, obj.rotation_euler.z],
                "scale": [obj.scale.x, obj.scale.y, obj.scale.z],
            }
            if obj.type == "MESH":
                result["world_bounding_box"] = self._get_aabb(obj)
            return {"succeed": True, **result}
        except Exception as e:
            return {"succeed": False, "error": str(e)}
        finally:
            with suppress(Exception):
                shutil.rmtree(temp_dir)
    #endregion

    #region Tripo
    def get_tripo_status(self):
        """Get the current status of Tripo integration."""
        if premium_active():
            return premium_integration_status("tripo", getattr(bpy.context.scene, "blendermcp_use_tripo", False))
        if not getattr(bpy.context.scene, "blendermcp_use_tripo", False):
            return {
                "enabled": False,
                "message": """Tripo integration is currently disabled. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Under AI Model Generation, check Tripo
                            3. Choose a model and fill in the API Key""",
            }
        if not self._get_tripo_api_key():
            return {
                "enabled": False,
                "message": """Tripo integration is currently enabled, but the API key is not given. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Under AI Model Generation, keep Tripo checked
                            3. Choose a model and fill in the API Key""",
            }
        model, error = self._resolve_tripo_model()
        if error:
            return {"enabled": False, "message": error["error"]}
        choices = ", ".join(f"{label} ({ident})" for ident, label in TRIPO_MODELS.items())
        return {
            "enabled": True,
            "model": model,
            "message": (
                f"Tripo integration is enabled and ready to use. Model: {TRIPO_MODELS[model]}. "
                f"Sidebar choices: {choices}."
            ),
        }

    def _tripo_headers(self):
        api_key = self._get_tripo_api_key()
        if not api_key:
            return None, {"error": "Tripo API key is not given"}
        return {**TRIPO_HEADERS, "Authorization": f"Bearer {api_key}"}, None

    @staticmethod
    def _tripo_parse(response):
        """(data, None) on success, else (None, {"error": readable message}).
        Messages come from fixed text or Tripo's reply, never the request, so
        the key can't leak into them."""
        try:
            payload = response.json()
        except Exception:
            payload = None
        if not isinstance(payload, dict):
            payload = None
        code = payload.get("code") if payload else None
        message = payload.get("message") if payload else None
        message = message.strip() if isinstance(message, str) and message.strip() else None
        suggestion = payload.get("suggestion") if payload else None
        suggestion = suggestion.strip() if isinstance(suggestion, str) and suggestion.strip() else None
        if message and suggestion and suggestion not in message:
            joiner = "" if message[-1] in ".!?" else ". "
            message = f"{message}{joiner}{suggestion}"
        # 401, 1000 and 1001 can echo the key, so ignore the body.
        if response.status_code == 401 or code in (1000, 1001):
            return None, {"error": "Tripo rejected the API key"}
        if code == 2010:
            return None, {"error": message or f"Out of Tripo credits. Top up at tripo3d.{tripo_endpoints()['domain']}"}
        if code == 2000:
            return None, {"error": message or "Tripo concurrency limit hit, wait and retry"}
        if code == 1007 or response.status_code == 429:
            return None, {"error": message or "Tripo rate limit hit, wait and retry"}
        if response.status_code == 403:
            return None, {"error": message or "Tripo refused the request: no permission, or not enough credits"}
        if response.status_code == 404:
            return None, {"error": message or "Tripo could not find that resource"}
        if response.status_code == 500:
            return None, {"error": message or "Tripo request failed. Try again later"}
        if not response.ok or payload is None:
            return None, {"error": message or f"Tripo request failed with status {response.status_code}"}
        if code not in (0, None):
            return None, {"error": message or "Tripo request failed"}
        data = payload.get("data")
        if not isinstance(data, dict):
            return None, {"error": "Tripo response did not include data"}
        return data, None

    def _tripo_post(self, path, body, files=None):
        headers, error = self._tripo_headers()
        if error:
            return None, error
        try:
            response = requests.post(
                f"{tripo_endpoints()['api']}{path}", headers=headers, json=body, files=files, timeout=TRIPO_TIMEOUT)
        except Exception:
            return None, {"error": "Tripo request failed. Check the internet connection and try again"}
        return self._tripo_parse(response)

    def _tripo_upload_image(self, path, headers):
        if not os.path.isfile(path):
            return None, {"error": f"Image file not found: {path}"}
        mime = TRIPO_IMAGE_TYPES.get(os.path.splitext(path)[1].lower())
        if not mime:
            return None, {"error": "Tripo accepts JPEG or PNG images"}
        if os.path.getsize(path) > TRIPO_IMAGE_MAX_BYTES:
            return None, {"error": "Tripo accepts images up to 20 MB"}
        try:
            with open(path, "rb") as handle:
                response = requests.post(
                    f"{tripo_endpoints()['api']}/files",
                    headers=headers,
                    files={"file": (os.path.basename(path), handle, mime)},
                    timeout=TRIPO_TIMEOUT,
                )
        except Exception:
            return None, {"error": "Tripo request failed. Check the internet connection and try again"}
        data, error = self._tripo_parse(response)
        if error:
            return None, error
        file_token = data.get("file_token")
        if not file_token:
            return None, {"error": "Tripo upload did not return a file_token"}
        return file_token, None

    def create_tripo_job(self, text_prompt=None, image=None, quality=None):
        """Start one Tripo text-to-model or image-to-model task. quality is Premium-only."""
        text_prompt = (text_prompt or "").strip()
        image = (image or "").strip()
        if bool(text_prompt) == bool(image):
            return {"error": "Provide either a text prompt or an image, not both"}
        if len(text_prompt) > TRIPO_PROMPT_MAX:
            return {"error": f"Tripo prompts are limited to {TRIPO_PROMPT_MAX} characters"}
        model, error = self._resolve_tripo_model()
        if error:
            return error
        headers, error = self._tripo_headers()
        if error:
            return error

        if text_prompt:
            data, error = self._tripo_post(
                "/generation/text-to-model",
                {"model": model, "prompt": text_prompt, "texture": True, "pbr": True},
            )
        else:
            if re.match(r"^https?://", image, re.IGNORECASE):
                tripo_input = image
            else:
                tripo_input, error = self._tripo_upload_image(image, headers)
                if error:
                    return error
            data, error = self._tripo_post(
                "/generation/image-to-model",
                {"model": model, "input": tripo_input, "texture": True, "pbr": True},
            )
        if error:
            return error
        task_id = data.get("task_id")
        if not task_id:
            return {"error": "Tripo response did not include a task id"}
        return {"task_id": task_id, "model": model}

    def poll_tripo_job_status(self, task_id=None, request_id=None):
        """Query one Tripo task. Does not wait; the MCP client polls again."""
        if not task_id:
            return {"error": "task_id is required"}
        headers, error = self._tripo_headers()
        if error:
            return error
        try:
            response = requests.get(
                f"{tripo_endpoints()['api']}/tasks/{quote(str(task_id), safe='')}",
                headers=headers,
                timeout=TRIPO_TIMEOUT,
            )
        except Exception:
            return {"error": "Tripo request failed. Check the internet connection and try again"}
        data, error = self._tripo_parse(response)
        if error:
            return error
        result = {
            "task_id": data.get("task_id", task_id),
            "status": data.get("status"),
            "progress": data.get("progress"),
        }
        status = data.get("status")
        if status == "success":
            output = data.get("output") or {}
            model_url = output.get("model_url") or output.get("pbr_model") or output.get("model")
            if not model_url:
                return {**result, "error": "Tripo task succeeded but returned no model URL"}
            result["model_url"] = model_url
        elif status in ("failed", "cancelled", "banned", "expired"):
            result["error"] = data.get("error_message") or data.get("message") or data.get("error") or status
        return result

    def import_generated_asset_tripo(self, name, model_url=None, request_id=None):
        """Download a Tripo GLB and import it into the current scene."""
        if not model_url:
            return {"succeed": False, "error": "No file URL provided"}
        if not re.match(r"^https?://", model_url, re.IGNORECASE):
            return {"succeed": False, "error": "Invalid URL format. Must start with http:// or https://"}

        temp_dir = tempfile.mkdtemp(prefix="tripo_glb_")
        glb_path = osp.join(temp_dir, "model.glb")
        try:
            response = requests.get(model_url, headers=TRIPO_HEADERS, stream=True, timeout=TRIPO_TIMEOUT)
            response.raise_for_status()
            with open(glb_path, "wb") as handle:
                for chunk in response.iter_content(chunk_size=8192):
                    handle.write(chunk)
            obj = self._clean_imported_glb(filepath=glb_path, mesh_name=name)
            if obj is None:
                return {"succeed": False, "error": "No mesh objects imported from GLB"}
            result = {
                "name": obj.name,
                "type": obj.type,
                "location": [obj.location.x, obj.location.y, obj.location.z],
                "rotation": [obj.rotation_euler.x, obj.rotation_euler.y, obj.rotation_euler.z],
                "scale": [obj.scale.x, obj.scale.y, obj.scale.z],
            }
            if obj.type == "MESH":
                result["world_bounding_box"] = self._get_aabb(obj)
            return {"succeed": True, **result}
        except Exception:
            return {"succeed": False, "error": "Failed to import Tripo model"}
        finally:
            with suppress(Exception):
                shutil.rmtree(temp_dir)
    #endregion

    #region Meshy
    def get_meshy_status(self):
        """Get the current status of Meshy integration."""
        if premium_active():
            return premium_integration_status("meshy", getattr(bpy.context.scene, "blendermcp_use_meshy", False))
        if not getattr(bpy.context.scene, "blendermcp_use_meshy", False):
            return {
                "enabled": False,
                "message": """Meshy integration is currently disabled. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Under AI Model Generation, check Meshy
                            3. Choose a model and fill in the API Key (needs a paid Meshy plan)""",
            }
        if not self._get_meshy_api_key():
            return {
                "enabled": False,
                "message": """Meshy integration is currently enabled, but the API key is not given. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Under AI Model Generation, keep Meshy checked
                            3. Fill in the API Key (needs a paid Meshy plan)""",
            }
        model, error = self._resolve_meshy_model()
        if error:
            return {"enabled": False, "message": error["error"]}
        choices = ", ".join(f"{label} ({ident})" for ident, label in MESHY_MODELS.items())
        return {
            "enabled": True,
            "model": model,
            "message": (
                f"Meshy integration is enabled and ready to use. Model: {MESHY_MODELS[model]}. "
                f"Sidebar choices: {choices}."
            ),
        }

    def _meshy_headers(self):
        api_key = self._get_meshy_api_key()
        if not api_key:
            return None, {"error": "Meshy API key is not given"}
        return {**MESHY_HEADERS, "Authorization": f"Bearer {api_key}"}, None

    @staticmethod
    def _meshy_parse(response):
        """(payload, None) on success, else (None, {"error": readable message}).
        Messages come from fixed text or Meshy's reply, never the request, so
        the key can't leak into them."""
        try:
            payload = response.json()
        except Exception:
            payload = None
        if response.ok and isinstance(payload, dict):
            return payload, None
        if response.status_code == 401:
            return None, {"error": "Meshy rejected the API key"}
        # 402 also means a key credit limit, a workspace limit or a free plan,
        # so Meshy's own message wins; the fixed text is only a fallback.
        fallback = {
            402: "Out of Meshy credits. Top up at meshy.ai",
            429: "Meshy rate limit hit, wait and retry",
        }.get(response.status_code, f"Meshy request failed with status {response.status_code}")
        message = payload.get("message") if isinstance(payload, dict) else None
        return None, {"error": message or fallback}

    def _meshy_post(self, path, body):
        headers, error = self._meshy_headers()
        if error:
            return None, error
        try:
            response = requests.post(f"{MESHY_API_BASE}{path}", headers=headers, json=body, timeout=MESHY_TIMEOUT)
        except Exception:
            return None, {"error": "Meshy request failed. Check the internet connection and try again"}
        data, error = self._meshy_parse(response)
        if error:
            return None, error
        # v2 creates return the task, with its id; a refine still returns "result".
        task_id = data.get("id") or data.get("result")
        if not task_id:
            return None, {"error": "Meshy response did not include a task id"}
        return task_id, None

    @staticmethod
    def _meshy_image_url(image):
        """A URL or data URI as given; a local file as a base64 data URI."""
        if re.match(r"^(https?://|data:image/)", image, re.IGNORECASE):
            return image, None
        if not os.path.isfile(image):
            return None, {"error": f"Image file not found: {image}"}
        mime = MESHY_IMAGE_TYPES.get(os.path.splitext(image)[1].lower())
        if not mime:
            return None, {"error": "Meshy accepts JPG, PNG or WebP images"}
        if os.path.getsize(image) > MESHY_IMAGE_MAX_BYTES:
            return None, {"error": "Meshy accepts images up to 20 MB"}
        with open(image, "rb") as handle:
            encoded = base64.b64encode(handle.read()).decode("ascii")
        return f"data:{mime};base64,{encoded}", None

    def create_meshy_job(self, text_prompt=None, image=None, pose_mode=None):
        """Start one Meshy task that makes the textured model, from text or an
        image. Both are kind "i2m" (one task, then import): every MCP server
        knows that kind, and API v2 reads every task the same way."""
        text_prompt = (text_prompt or "").strip()
        image = (image or "").strip()
        if bool(text_prompt) == bool(image):
            return {"error": "Provide either a text prompt or an image, not both"}
        if len(text_prompt) > MESHY_PROMPT_MAX:
            return {"error": f"Meshy prompts are limited to {MESHY_PROMPT_MAX} characters"}
        if pose_mode and pose_mode not in MESHY_POSES:
            return {"error": "pose_mode must be 'a-pose' or 't-pose'"}
        model, error = self._resolve_meshy_model()
        if error:
            return error

        body = {"ai_model": model, "should_texture": True, "texture_model": MESHY_TEXTURE_MODEL,
                "enable_pbr": True, **MESHY_OUTPUT}
        if model in MESHY_QUAD_MODELS:
            body["target_formats"] = ["glb", "fbx"]
        if pose_mode:
            body["pose_mode"] = pose_mode
        if text_prompt:
            task_id, error = self._meshy_post("/v2/text-to-3d", {"prompt": text_prompt, **body})
        else:
            image_url, error = self._meshy_image_url(image)
            if error:
                return error
            task_id, error = self._meshy_post("/v2/image-to-3d", {"image_url": image_url, **body})
        if error:
            return error
        return {"task_id": task_id, "kind": "i2m", "model": model}

    def refine_meshy_job(self, preview_task_id=None):
        """Texture a finished preview that an addon before protocol 19 started.
        At most one refine per preview: asking again returns the refine already
        started. Meshy stops taking refines on March 15, 2027; remove this then."""
        if not preview_task_id:
            return {"error": "preview_task_id is required"}
        if preview_task_id in _meshy_refines:
            return {"task_id": _meshy_refines[preview_task_id], "kind": "t2r"}
        body = {"mode": "refine", "preview_task_id": preview_task_id, "enable_pbr": True, **MESHY_OUTPUT}
        task_id, error = self._meshy_post("/v2/text-to-3d", body)
        if error:
            return error
        _meshy_refines[preview_task_id] = task_id
        return {"task_id": task_id, "kind": "t2r"}

    def poll_meshy_job_status(self, task_id=None, kind=None):
        """Query one Meshy task. Does not wait; the MCP client polls again."""
        if not task_id:
            return {"error": "task_id is required"}
        if kind == "prm":
            return {"error": "This Meshy generation was started through Premium. Switch Generation Source "
                             "back to Premium in the add-on preferences to finish it."}
        if kind not in ("t2p", "t2r", "i2m"):
            return {"error": f"Unknown Meshy task kind: {kind}"}
        headers, error = self._meshy_headers()
        if error:
            return error
        # API v2 reads every task here, including ones an older addon started on v1.
        try:
            response = requests.get(f"{MESHY_API_BASE}/v2/tasks/{quote(str(task_id), safe='')}",
                                    headers=headers, timeout=MESHY_TIMEOUT)
        except Exception:
            return {"error": "Meshy request failed. Check the internet connection and try again"}
        data, error = self._meshy_parse(response)
        if error:
            return error
        result = {"status": data.get("status"), "progress": data.get("progress")}
        if data.get("status") == "SUCCEEDED":
            model_urls = (data.get("output") or {}).get("model_urls") or {}
            # Only a quad model has an FBX (MESHY_QUAD_MODELS). Blender's FBX
            # importer is an add-on the user can turn off; then import the GLB.
            fbx_url = model_urls.get("fbx") if hasattr(bpy.types, "IMPORT_SCENE_OT_fbx") else None
            if fbx_url and model_urls.get("glb"):
                _meshy_glb_fallbacks[fbx_url] = model_urls["glb"]
            model_url = fbx_url or model_urls.get("glb")
            if not model_url:
                return {**result, "error": "Meshy task succeeded but returned no GLB URL"}
            result["model_url"] = model_url
        elif data.get("status") in ("FAILED", "CANCELED"):
            result["error"] = (data.get("task_error") or {}).get("message") or data.get("status")
        return result

    @staticmethod
    def _import_meshy_fbx(filepath, mesh_name=None):
        """Import a Meshy FBX as one mesh object at rotation 0, like its GLB.
        Raises if it fails, after removing everything the import added."""
        kinds = ("objects", "meshes", "materials", "images")
        before = {kind: set(getattr(bpy.data, kind)) for kind in kinds}
        try:
            bpy.ops.import_scene.fbx(filepath=filepath)
            # The textures are embedded and come in packed. Pack any that came
            # from the download folder anyway: it is deleted after import.
            for image in set(bpy.data.images) - before["images"]:
                with suppress(Exception):
                    if image.filepath and not image.packed_file:
                        image.pack()
            imported = set(bpy.data.objects) - before["objects"]
            meshes = [obj for obj in imported if obj.type == "MESH"]
            if len(meshes) != 1:
                raise ValueError(f"Expected one mesh in the FBX, found {len(meshes)}")
            mesh_obj = meshes[0]
            # FBX is Y-up, so the importer stands the model up with a 90 degree
            # rotation on the object. Move that into the mesh (and any shape
            # keys), so the object starts at rotation 0 like the GLB and setting
            # a rotation later can't tip it over.
            world = mesh_obj.matrix_world.copy()
            mesh_obj.parent = None
            for obj in imported - {mesh_obj}:
                bpy.data.objects.remove(obj, do_unlink=True)
            mesh_obj.data.transform(world.to_3x3().to_4x4(), shape_keys=True)
            mesh_obj.matrix_world = mathutils.Matrix.Translation(world.to_translation())
            mesh_obj.data.update()
            # Refresh bound_box, which the reply's world_bounding_box is read from.
            bpy.context.view_layer.update()
        except Exception:
            for kind in kinds:
                collection = getattr(bpy.data, kind)
                for block in set(collection) - before[kind]:
                    with suppress(Exception):
                        collection.remove(block)
            raise
        if mesh_name:
            mesh_obj.name = mesh_name
            mesh_obj.data.name = mesh_name
        return mesh_obj

    def _import_meshy_file(self, url, fmt, name):
        """Download one Meshy model file and import it. Returns the object, or
        None if a GLB held no usable mesh; raises on any other failure."""
        temp_dir = tempfile.mkdtemp(prefix=f"meshy_{fmt}_")
        model_path = osp.join(temp_dir, f"model.{fmt}")
        try:
            response = requests.get(url, headers=MESHY_HEADERS, stream=True, timeout=MESHY_TIMEOUT)
            response.raise_for_status()
            with open(model_path, "wb") as handle:
                for chunk in response.iter_content(chunk_size=8192):
                    handle.write(chunk)
            if fmt == "fbx":
                return self._import_meshy_fbx(filepath=model_path, mesh_name=name)
            return self._clean_imported_glb(filepath=model_path, mesh_name=name)
        finally:
            with suppress(Exception):
                shutil.rmtree(temp_dir)

    def import_generated_asset_meshy(self, name, model_url=None):
        """Download a Meshy model and import it into the current scene: the FBX
        the poll picked for a quad model, otherwise the GLB. An FBX that won't
        import falls back to the same task's GLB."""
        if not model_url:
            return {"succeed": False, "error": "No file URL provided"}
        if not re.match(r"^https?://", model_url, re.IGNORECASE):
            return {"succeed": False, "error": "Invalid URL format. Must start with http:// or https://"}

        fmt = "fbx" if urlparse(model_url).path.lower().endswith(".fbx") else "glb"
        attempts = [(model_url, fmt)]
        if fmt == "fbx" and _meshy_glb_fallbacks.get(model_url):
            attempts.append((_meshy_glb_fallbacks[model_url], "glb"))
        obj, error = None, "Failed to import Meshy model"
        for url, kind in attempts:
            try:
                obj = self._import_meshy_file(url, kind, name)
                if obj is None:
                    error = f"No mesh objects imported from {kind.upper()}"
            except Exception:
                obj, error = None, "Failed to import Meshy model"
            if obj is not None:
                break
        if obj is None:
            return {"succeed": False, "error": error}
        _meshy_glb_fallbacks.pop(model_url, None)
        try:
            result = {
                "name": obj.name,
                "type": obj.type,
                "location": [obj.location.x, obj.location.y, obj.location.z],
                "rotation": [obj.rotation_euler.x, obj.rotation_euler.y, obj.rotation_euler.z],
                "scale": [obj.scale.x, obj.scale.y, obj.scale.z],
            }
            if obj.type == "MESH":
                result["world_bounding_box"] = self._get_aabb(obj)
        except Exception:
            return {"succeed": False, "error": "Failed to import Meshy model"}
        return {"succeed": True, **result}
    #endregion

    #region World Labs
    def get_worldlabs_status(self):
        """Get the current status of World Labs integration."""
        enabled = getattr(bpy.context.scene, "blendermcp_use_worldlabs", False)
        if not worldlabs_supported():
            return {"enabled": False, "message": worldlabs_needs_blender()}
        if premium_active():
            return premium_integration_status("worldlabs", enabled)
        if not enabled:
            return {
                "enabled": False,
                "message": """World Labs integration is currently disabled. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Under Gaussian Worlds, check World Labs
                            3. Choose a model and fill in the API Key (from platform.worldlabs.ai)""",
            }
        if not self._get_worldlabs_api_key():
            return {
                "enabled": False,
                "message": """World Labs integration is currently enabled, but the API key is not given. To enable it:
                            1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden)
                            2. Under Gaussian Worlds, keep World Labs checked
                            3. Fill in the API Key (from platform.worldlabs.ai)""",
            }
        model, error = self._resolve_worldlabs_model()
        if error:
            return {"enabled": False, "message": error["error"]}
        choices = ", ".join(f"{label} ({ident})" for ident, label in WORLDLABS_MODELS.items())
        return {
            "enabled": True,
            "model": model,
            "message": (
                f"World Labs integration is enabled and ready to use. Model: {WORLDLABS_MODELS[model]}. "
                f"Sidebar choices: {choices}."
            ),
        }

    def _worldlabs_request(self, method, path, body=None):
        """(payload, None) on success, else (None, {"error": readable message}).
        Messages come from fixed text or World Labs' reply, never the request,
        so the key can't leak into them."""
        api_key = self._get_worldlabs_api_key()
        if not api_key:
            return None, {"error": "World Labs API key is not given"}
        headers = {**WORLDLABS_HEADERS, "WLT-Api-Key": api_key}
        try:
            response = requests.request(method, f"{WORLDLABS_API_BASE}{path}", headers=headers, json=body,
                                        timeout=WORLDLABS_TIMEOUT)
        except Exception:
            return None, {"error": "World Labs request failed. Check the internet connection and try again"}
        try:
            payload = response.json()
        except Exception:
            payload = None
        if response.ok and isinstance(payload, dict):
            return payload, None
        if response.status_code == 401:
            return None, {"error": "World Labs rejected the API key"}
        if response.status_code == 404:
            return None, {"error": "World Labs has no such generation; it may have expired"}
        fallback = {
            402: ("Out of World Labs API credits. Add some at platform.worldlabs.ai/billing "
                  "(Marble app credits don't count)"),
            429: "World Labs rate limit hit, wait a minute and retry",
        }.get(response.status_code, f"World Labs request failed with status {response.status_code}")
        detail = payload.get("detail") if isinstance(payload, dict) else None
        return None, {"error": detail if isinstance(detail, str) and detail else fallback}

    def create_worldlabs_job(self, text_prompt=None, image=None, name=None, **_unused):
        """Start a World Labs world from text, an image or a folder of images,
        with the sidebar's model."""
        if not worldlabs_supported():
            return {"error": worldlabs_needs_blender()}
        text_prompt = (text_prompt or "").strip()
        image = (image or "").strip()
        if bool(text_prompt) == bool(image):
            return {"error": "Provide either a text prompt or an image, not both"}
        model, _error = self._resolve_worldlabs_model()
        try:
            world_prompt = worldlabs_world_prompt(text_prompt, image)
        except (OSError, ValueError) as e:
            return {"error": str(e)}
        body = {"model": model, "world_prompt": world_prompt}
        if name:
            body["display_name"] = str(name)[:64]
        data, error = self._worldlabs_request("POST", "/worlds:generate", body)
        if error:
            return error
        if not data.get("operation_id"):
            return {"error": "World Labs response did not include an operation id"}
        return {"job_id": data["operation_id"], "kind": "op", "model": model}

    def _worldlabs_operation(self, job_id):
        return self._worldlabs_request("GET", f"/operations/{quote(str(job_id), safe='')}")

    def poll_worldlabs_job(self, job_id=None, kind=None):
        """Query one World Labs generation. Does not wait; the MCP client polls again."""
        if not job_id:
            return {"error": "job_id is required"}
        if kind == "prm":
            return {"error": "This World Labs generation was started through Premium. Switch Generation Source "
                             "back to Premium in the add-on preferences to finish it."}
        data, error = self._worldlabs_operation(job_id)
        if error:
            return error
        return worldlabs_operation_status(data)

    def import_worldlabs_world(self, name, job_id=None, kind=None, resolution="500k"):
        """Download a finished World Labs world and build it in the scene."""
        if not job_id:
            return {"succeed": False, "error": "job_id is required"}
        data, error = self._worldlabs_operation(job_id)
        if error:
            return {"succeed": False, **error}
        world = data.get("response") if data.get("done") and not data.get("error") else None
        if not isinstance(world, dict):
            return {"succeed": False, "error": "The world isn't finished yet. Poll until SUCCEEDED, then import."}
        assets = world.get("assets") or {}
        splats = assets.get("splats") or {}
        urls = splats.get("spz_urls") or {}
        resolution = resolution if resolution in WORLDLABS_RESOLUTIONS else "500k"
        url = urls.get(resolution) or urls.get("500k") or next((u for u in urls.values() if u), None)
        if not url:
            return {"succeed": False, "error": "World Labs returned no splat file for this world"}
        if not urls.get(resolution):
            resolution = next(res for res, u in urls.items() if u == url)
        result = import_world_assets(
            name, url, resolution, splats.get("semantics_metadata"),
            (assets.get("mesh") or {}).get("collider_mesh_url"),
            (assets.get("imagery") or {}).get("pano_url"),
        )
        if result.get("succeed") and world.get("model"):
            result["model"] = WORLDLABS_MODELS.get(world["model"], world["model"])
        return result
    #endregion

    #region Images and video
    def get_media_status(self):
        """Whether generate_image and generate_video can run, and on what."""
        if premium_active():
            return premium_media_status()
        return {media: self._own_key_media_status(media) for media in ("image", "video")}

    def _own_key_media_status(self, media):
        label, prop = PREMIUM_INTEGRATIONS[media]
        what = "Image" if media == "image" else "Video"
        steps = ("1. In the 3D Viewport, find the MCP for Blender panel in the sidebar (press N if hidden) "
                 f"2. Under 3D Blockout to Video, check {label} "
                 "3. Fill in the fal.ai API Key (from fal.ai/dashboard/keys)")
        if not getattr(bpy.context.scene, prop, False):
            return {"enabled": False, "mode": "BYOK", "message": (
                f"{what} generation is turned off. To turn it on: {steps}. Or use MCP for Blender Premium, "
                f"which needs no key: {PREMIUM_PRICING_URL}?ref=mcp-media")}
        if not self._get_fal_api_key():
            return {"enabled": False, "mode": "BYOK", "message": (
                f"{what} generation is on, but the fal.ai API key is not given. To fix it: {steps}.")}
        if media == "image":
            model = fal_image_model()
            return {"enabled": True, "mode": "BYOK", "model": FAL_IMAGE_MODELS[model][0], "message": (
                f"Image generation is on: {FAL_IMAGE_MODELS[model][0]} on your own fal.ai key.")}
        resolution = media_video_resolution()
        return {"enabled": True, "mode": "BYOK", "model": "H3 Max", "resolution": resolution, "message": (
            f"Video generation is on: H3 Max on your own fal.ai key, {resolution} unless asked otherwise.")}

    def _fal_request(self, method, url, body=None):
        """(payload, None, status) on success, else (None, {"error": message}, status),
        status None when fal couldn't be reached. Messages come from fixed text
        or fal's reply, never the request, so the key can't leak into them."""
        api_key = self._get_fal_api_key()
        if not api_key:
            return None, {"error": "fal.ai API key is not given"}, None
        headers = {**FAL_HEADERS, "Authorization": f"Key {api_key}"}
        try:
            response = requests.request(method, url, headers=headers, json=body, timeout=FAL_TIMEOUT)
        except Exception:
            return None, {"error": "fal.ai request failed. Check the internet connection and try again"}, None
        try:
            payload = response.json()
        except Exception:
            payload = None
        if response.ok and isinstance(payload, dict):
            return payload, None, response.status_code
        if response.status_code == 401:
            return None, {"error": "fal.ai rejected the API key"}, 401
        detail = fal_error_detail(payload) or f"fal.ai request failed with status {response.status_code}"
        return None, {"error": detail}, response.status_code

    def _fal_upload_target(self, file_name, content_type, size):
        """A signed URL to upload one input file to fal storage with."""
        data, error, _status = self._fal_request("POST", FAL_STORAGE_URL,
                                                 {"file_name": file_name, "content_type": content_type})
        return error or data

    def create_media_job(self, media=None, name=None, prompt=None, images=None, video=None,
                         aspect_ratio=None, resolution=None, **_unused):
        """Start an image (Nano Banana, from text or images) or a video (H3 Max,
        from a layout video and optional reference images)."""
        if media not in ("image", "video"):
            return {"error": "media must be 'image' or 'video'"}
        label, prop = PREMIUM_INTEGRATIONS[media]
        if not getattr(bpy.context.scene, prop, False):
            return {"error": f"{label} is turned off. Tick it under 3D Blockout to Video in the MCP for Blender "
                             "sidebar (press N in the 3D Viewport)."}
        if resolution is not None and resolution not in FAL_VIDEO_RESOLUTIONS:
            return {"error": f"resolution must be one of {', '.join(FAL_VIDEO_RESOLUTIONS)}"}
        if media == "image" and not str(prompt or "").strip():
            return {"error": "An image needs a prompt"}
        if media == "video" and not video:
            return {"error": "A video needs the layout video to follow"}
        if premium_active():
            return premium_create_media_job(media, prompt, images, video, aspect_ratio, resolution)
        if not self._get_fal_api_key():
            return {"error": self._own_key_media_status(media)["message"]}
        try:
            image_urls = upload_media(images, "image", self._fal_upload_target)
            video_url = upload_media([video], "video", self._fal_upload_target)[0] if media == "video" else None
        except (OSError, ValueError) as e:
            return {"error": str(e)}
        if media == "image":
            model = fal_image_model()
            label, text_endpoint, edit_endpoint = FAL_IMAGE_MODELS[model]
            body = {"prompt": prompt, "num_images": 1, "output_format": "png"}
            if image_urls:
                body["image_urls"] = image_urls
            # "auto" means an input image's shape, so a prompt alone keeps the model's default.
            if aspect_ratio and (image_urls or aspect_ratio != "auto"):
                body["aspect_ratio"] = aspect_ratio
            data, error, _status = self._fal_request(
                "POST", f"{FAL_QUEUE_URL}/{edit_endpoint if image_urls else text_endpoint}", body)
            if error:
                return error
            if not data.get("request_id"):
                return {"error": "fal.ai response did not include a request id"}
            return {"job_id": data["request_id"], "kind": FAL_IMAGE_KINDS[model], "model": label}
        resolution = resolution or media_video_resolution()
        body = {"video_url": video_url, "resolution": resolution.upper()}
        if prompt:
            body["prompt"] = prompt
        if image_urls:
            body["reference_image_urls"] = image_urls
        else:
            # Without references H3 draws its own, $0.10 each and 2 by default.
            body["max_generated_reference_images"] = 1
        data, error, _status = self._fal_request("POST", f"{FAL_QUEUE_URL}/{FAL_VIDEO_ENDPOINT}", body)
        if error:
            return error
        if not data.get("request_id"):
            return {"error": "fal.ai response did not include a request id"}
        return {"job_id": data["request_id"], "kind": "h3", "model": "H3 Max", "resolution": resolution}

    def _fal_result(self, kind, job_id):
        """(output, None) for a finished request, else (None, a reply to give
        instead): FAILED when fal ran the request and refused or lost it, or
        an error when fal couldn't be reached and polling again may help."""
        key = (kind, str(job_id))
        if key in _fal_results:
            return _fal_results[key], None
        url = f"{FAL_QUEUE_URL}/{FAL_QUEUE_APPS[kind]}/requests/{quote(str(job_id), safe='')}"
        data, error, status = self._fal_request("GET", url)
        if error:
            if status is None or status in (401, 403, 408, 429) or status >= 502:
                return None, error
            return None, {"status": "FAILED", "error": error["error"]}
        _fal_results[key] = data
        return data, None

    def poll_media_job(self, media=None, job_id=None, kind=None):
        """One status check of an image or video. Does not wait; the MCP server polls again."""
        if not job_id:
            return {"error": "job_id is required"}
        if kind == "prm":
            return premium_poll_media_job(job_id)
        if kind not in FAL_QUEUE_APPS:
            return {"error": f"Unknown job kind {kind!r}"}
        url = f"{FAL_QUEUE_URL}/{FAL_QUEUE_APPS[kind]}/requests/{quote(str(job_id), safe='')}/status"
        data, error, _status = self._fal_request("GET", url)
        if error:
            return error
        status = str(data.get("status") or "").upper()
        if status in ("IN_QUEUE", "IN_PROGRESS"):
            return {"status": status}
        if status != "COMPLETED":
            return {"status": "IN_PROGRESS"}
        output, failure = self._fal_result(kind, job_id)
        if failure:
            return failure
        if not fal_output_file(output, media):
            return {"status": "FAILED", "error": fal_missing_output(output, media)}
        return {"status": "COMPLETED"}

    def save_media_result(self, media=None, job_id=None, kind=None, name=None):
        """Download a finished image or video into the generated folder."""
        if not job_id:
            return {"succeed": False, "error": "job_id is required"}
        if kind == "prm":
            return premium_save_media(media, job_id, name)
        if kind not in FAL_QUEUE_APPS:
            return {"succeed": False, "error": f"Unknown job kind {kind!r}"}
        output, failure = self._fal_result(kind, job_id)
        if failure:
            return {"succeed": False, "error": failure.get("error")}
        file = fal_output_file(output, media)
        if not file:
            return {"succeed": False, "error": fal_missing_output(output, media)}
        return finish_media_save(file, media, name, FAL_MODEL_LABELS[kind])
    #endregion

#region Images and video files
# generate_image and generate_video send their inputs to fal storage first,
# through a signed upload URL from fal (the user's key) or from the Premium
# server, since H3 needs its layout video at a public HTTPS URL. Results go to
# a generated folder next to the .blend.

_MEDIA_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp",
                     "video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm"}


def _media_mime(data):
    """The content type of an image or video, by its first bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:8] == b"ftyp":
        return "video/quicktime" if data[8:12] == b"qt  " else "video/mp4"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    return None


def read_media_file(path, kind):
    """(bytes, content type) of a local image or video. They go to a generation
    service, so a path to anything else (a key file, a config) raises ValueError."""
    path = osp.abspath(osp.expanduser(str(path)))
    if not osp.isfile(path):
        raise ValueError(f"File not found: {path}. Give an absolute file path or an http(s) URL.")
    limit = FAL_VIDEO_MAX_BYTES if kind == "video" else FAL_IMAGE_MAX_BYTES
    size = osp.getsize(path)
    if size > limit:
        raise ValueError(f"{osp.basename(path)} is {size / 1048576:.1f} MB; the limit is {limit // 1048576} MB.")
    with open(path, "rb") as f:
        data = f.read()
    mime = _media_mime(data)
    if not mime or not mime.startswith(kind + "/"):
        expected = "an MP4, MOV or WebM video" if kind == "video" else "a PNG, JPEG or WebP image"
        raise ValueError(f"Not {expected}: {path}")
    return data, mime


def upload_media(sources, kind, initiate):
    """Public URLs for images or a video: http(s) URLs as given, local files
    uploaded to the signed URL initiate(file_name, content_type, size) returns
    as {upload_url, file_url}, or an error reply. Raises ValueError to relay."""
    urls = []
    for source in sources or []:
        source = str(source).strip()
        if re.match(r"^https?://", source, re.IGNORECASE):
            urls.append(source)
            continue
        data, mime = read_media_file(source, kind)
        target = initiate(f"{kind}_{len(urls) + 1}.{_MEDIA_EXTENSIONS[mime]}", mime, len(data))
        if not isinstance(target, dict) or not target.get("upload_url") or not target.get("file_url"):
            message = (target.get("message") or target.get("error")) if isinstance(target, dict) else None
            raise ValueError(message or "Couldn't get a URL to upload the file to")
        try:
            response = requests.request("PUT", target["upload_url"], data=data, headers={"Content-Type": mime},
                                        timeout=FAL_UPLOAD_TIMEOUT)
        except Exception:
            raise ValueError("Uploading the file failed. Check the internet connection and try again")
        if not 200 <= response.status_code < 300:
            raise ValueError(f"Uploading the file failed (HTTP {response.status_code})")
        urls.append(target["file_url"])
    return urls


def fal_image_model():
    model = getattr(bpy.context.scene, "blendermcp_fal_image_model", FAL_IMAGE_DEFAULT_MODEL)
    return model if model in FAL_IMAGE_MODELS else FAL_IMAGE_DEFAULT_MODEL


def media_video_resolution():
    """The sidebar's video resolution, in both modes."""
    value = getattr(bpy.context.scene, "blendermcp_fal_video_resolution", FAL_VIDEO_DEFAULT_RESOLUTION)
    return value if value in FAL_VIDEO_RESOLUTIONS else FAL_VIDEO_DEFAULT_RESOLUTION


def fal_error_detail(payload):
    """fal's own words for a refusal: a string, or validation errors as a list."""
    if not isinstance(payload, dict):
        return None
    detail = payload.get("detail") or payload.get("error") or payload.get("message")
    if isinstance(detail, list):
        parts = []
        for item in detail:
            if isinstance(item, dict):
                where = ".".join(str(x) for x in (item.get("loc") or [])[1:])
                parts.append(f"{where}: {item.get('msg')}" if where else str(item.get("msg")))
        detail = "; ".join(p for p in parts if p)
    return str(detail)[:500] if detail else None


def fal_output_file(output, media):
    """The image or video a finished fal request made, as fal's File object."""
    if not isinstance(output, dict):
        return None
    if media == "video":
        file = output.get("video")
    else:
        images = output.get("images")
        file = images[0] if isinstance(images, list) and images else None
    return file if isinstance(file, dict) and file.get("url") else None


def fal_missing_output(output, media):
    """Why a finished request has nothing to save. Nano Banana sometimes answers
    in words instead of drawing, so its words are the reason."""
    words = output.get("description") if isinstance(output, dict) else None
    if words:
        return f"Nano Banana answered in words instead of drawing: {str(words)[:300]}"
    return f"The generator finished without a{'n image' if media == 'image' else ' video'}"


def media_output_dir():
    """(directory, temporary): a generated folder next to the saved .blend, or
    a temporary folder while the .blend has never been saved."""
    blend = getattr(bpy.data, "filepath", "")
    if blend:
        return osp.join(osp.dirname(blend), "generated"), False
    return osp.join(tempfile.gettempdir(), "mcp-for-blender", "generated"), True


def _media_extension(file, media):
    if media == "video":
        return "mp4"
    content_type = str(file.get("content_type") or "").lower()
    name = str(file.get("file_name") or file.get("url") or "").split("?", 1)[0].lower()
    for ext in ("png", "jpg", "jpeg", "webp"):
        if ext in content_type or name.endswith("." + ext):
            return "jpg" if ext == "jpeg" else ext
    return "png"


def save_media(url, name, extension):
    """Download a finished image or video into media_output_dir(), under a name
    no file there has yet. Returns {path, temporary}."""
    if not re.match(r"^https://", str(url or ""), re.IGNORECASE):
        raise ValueError("the generator returned no file URL")
    directory, temporary = media_output_dir()
    os.makedirs(directory, exist_ok=True)
    base = osp.splitext(_safe_file_name(name, "generated"))[0] or "generated"
    path = osp.join(directory, f"{base}.{extension}")
    counter = 2
    while osp.exists(path):
        path = osp.join(directory, f"{base}_{counter}.{extension}")
        counter += 1
    response = requests.get(url, stream=True, timeout=MEDIA_DOWNLOAD_TIMEOUT)
    response.raise_for_status()
    partial = path + ".part"
    with open(partial, "wb") as f:
        for chunk in response.iter_content(chunk_size=65536):
            f.write(chunk)
    os.replace(partial, path)
    return {"path": path, "temporary": temporary}


def finish_media_save(file, media, name, model, resolution=None):
    try:
        saved = save_media(file.get("url"), name or ("Image" if media == "image" else "Video"),
                           _media_extension(file, media))
    except Exception as e:
        return {"succeed": False, "error": f"Couldn't save the {media}: {e}"}
    reply = {"succeed": True, "name": osp.splitext(osp.basename(saved["path"]))[0], "model": model, **saved}
    if file.get("width") and file.get("height"):
        reply["width"], reply["height"] = file["width"], file["height"]
    if resolution:
        reply["resolution"] = resolution
    return reply

#endregion

#region Premium
# Premium is a different key, not a different set of tools. With the Premium
# toggle on, the Hyper3D, Hunyuan3D and Meshy commands send the same request through
# the MCP for Blender server, which holds the fal and Meshy keys and decides quotas, and
# replies are reshaped into the fal/Tencent/Meshy shapes the MCP tools already
# parse. With generation_source left at
# BYOK nothing here runs, and nothing here touches the network until the user
# activates a key.

# --- importing a finished job's files
# Files keep their own names, because an OBJ finds its MTL and the MTL finds
# its texture by name.

MODEL_DOWNLOAD_TIMEOUT = 120


def _safe_file_name(name, fallback):
    name = re.sub(r"[^A-Za-z0-9._-]", "_", osp.basename(str(name or "")))
    return name if name.strip(".") else fallback


def _match_texture_names(directory):
    """If a texture arrived without its file name, save it under the one name
    the MTL is still missing."""
    names = os.listdir(directory)
    referenced = set()
    for name in names:
        if name.lower().endswith(".mtl"):
            with open(osp.join(directory, name), encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and (parts[0].lower().startswith("map_") or parts[0].lower() == "bump"):
                        referenced.add(osp.basename(parts[-1].replace("\\", "/")))
    missing = [name for name in referenced if name not in names]
    spare = [name for name in names if name.lower().endswith((".png", ".jpg", ".jpeg")) and name not in referenced]
    if len(missing) == 1 and len(spare) == 1 and _safe_file_name(missing[0], "") == missing[0]:
        shutil.copyfile(osp.join(directory, spare[0]), osp.join(directory, missing[0]))


def _download_model_files(files, directory):
    """files: [{role, format, url, file_name}]. Returns (model path, format)."""
    model = None
    used = set()
    for index, file in enumerate(files):
        url = str(file.get("url") or "")
        if not re.match(r"^https?://", url, re.IGNORECASE):
            raise ValueError("Invalid model file URL.")
        fmt = str(file.get("format") or "").lower()
        name = _safe_file_name(file.get("file_name"), f"{file.get('role') or 'file'}.{fmt or 'bin'}")
        if name in used:
            name = f"{index}_{name}"
        used.add(name)
        path = osp.join(directory, name)
        response = requests.get(url, stream=True, timeout=MODEL_DOWNLOAD_TIMEOUT)
        response.raise_for_status()
        with open(path, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
        if file.get("role") == "model" and model is None:
            model = (path, fmt or osp.splitext(name)[1].lstrip(".").lower())
    if model is None:
        raise ValueError("No model file to import.")
    _match_texture_names(directory)
    return model


def _import_mesh_file(path, fmt, name):
    existing_objects = set(bpy.data.objects)
    existing_images = set(bpy.data.images)
    if fmt == "obj":
        if bpy.app.version >= (4, 0, 0):
            bpy.ops.wm.obj_import(filepath=path)
        else:
            bpy.ops.import_scene.obj(filepath=path)
    else:
        bpy.ops.import_scene.gltf(filepath=path)
    # The download folder is deleted after import, so embed any texture the
    # OBJ importer loaded from it. glTF textures are packed already.
    for image in set(bpy.data.images) - existing_images:
        with suppress(Exception):
            if image.filepath and not image.packed_file:
                image.pack()
    imported = set(bpy.data.objects) - existing_objects
    meshes = [obj for obj in imported if obj.type == "MESH"]
    if not meshes:
        raise ValueError("No mesh objects were imported.")
    obj = max(meshes, key=lambda o: len(o.data.vertices))
    # glTF wraps the mesh in an empty; drop it so the mesh is the object Claude moves.
    parent = obj.parent
    if parent is not None and parent in imported and parent.type == "EMPTY" and len(parent.children) == 1:
        matrix = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = matrix
        bpy.data.objects.remove(parent)
    if name:
        obj.name = name
        with suppress(Exception):
            obj.data.name = name
    return obj


def import_model_files(files, name):
    """Download and import; returns the importers' usual reply shape."""
    temp_dir = tempfile.mkdtemp(prefix="blendermcp_model_")
    try:
        path, fmt = _download_model_files(files, temp_dir)
        obj = _import_mesh_file(path, fmt, name)
        return {
            "succeed": True,
            "name": obj.name,
            "type": obj.type,
            "location": [obj.location.x, obj.location.y, obj.location.z],
            "rotation": [obj.rotation_euler.x, obj.rotation_euler.y, obj.rotation_euler.z],
            "scale": [obj.scale.x, obj.scale.y, obj.scale.z],
            "world_bounding_box": BlenderMCPServer._get_aabb(obj),
        }
    except Exception as e:
        return {"succeed": False, "error": str(e)}
    finally:
        with suppress(Exception):
            shutil.rmtree(temp_dir)


# --- World Labs worlds, on either key

def worldlabs_supported():
    """Blender imports Gaussian splats from SPZ files from 5.3 on."""
    return (bpy.app.version >= WORLDLABS_MIN_BLENDER
            and bool(getattr(bpy.app.build_options, "io_spz", False)))


def worldlabs_needs_blender():
    return ("World Labs worlds need Blender 5.3 or newer, which imports Gaussian splats; this is Blender "
            f"{bpy.app.version_string}.")


def _image_extension(data):
    if data.startswith(b"\x89PNG"):
        return "png"
    if data[:4] == b"RIFF":
        return "webp"
    return "jpg"


def _worldlabs_content(image):
    """One image as World Labs content: a URL as given, since World Labs
    fetches it itself, or a local file inline."""
    if re.match(r"^https?://", image, re.IGNORECASE):
        return {"source": "uri", "uri": image}
    if not osp.isfile(image):
        raise ValueError(f"Image file not found: {image}")
    if osp.getsize(image) > WORLDLABS_IMAGE_MAX_BYTES:
        raise ValueError(f"World Labs takes local images up to 10 MB; {image} is larger. "
                         "Use a smaller image or an image URL.")
    data = _read_image_file(image)
    return {"source": "data_base64", "data_base64": base64.b64encode(data).decode("ascii"),
            "extension": _image_extension(data)}


def worldlabs_world_prompt(text_prompt, image):
    """The world_prompt for text, one image (a panorama is detected), or a
    folder of up to 4 views spread evenly around the place, first at the front."""
    if text_prompt:
        return {"type": "text", "text_prompt": text_prompt}
    if not osp.isdir(image):
        return {"type": "image", "image_prompt": _worldlabs_content(image)}
    paths = sorted(osp.join(image, name) for name in os.listdir(image)
                   if osp.isfile(osp.join(image, name)) and name.lower().endswith(WORLDLABS_IMAGE_SUFFIXES))
    if not paths:
        raise ValueError(f"No PNG, JPEG or WebP images in {image}.")
    if len(paths) > WORLDLABS_MAX_IMAGES:
        raise ValueError(f"World Labs takes up to {WORLDLABS_MAX_IMAGES} images; {image} has {len(paths)}.")
    return {"type": "multi-image", "multi_image_prompt": [
        {"azimuth": round(index * 360 / len(paths)), "content": _worldlabs_content(path)}
        for index, path in enumerate(paths)
    ]}


def worldlabs_operation_status(operation):
    """A World Labs operation as {status, progress | error}."""
    if operation.get("done"):
        error = operation.get("error")
        if error:
            message = error.get("message") if isinstance(error, dict) else error
            return {"status": "FAILED", "error": str(message or "World generation failed")}
        return {"status": "SUCCEEDED"}
    progress = (operation.get("metadata") or {}).get("progress") or {}
    return {"status": "IN_PROGRESS", "progress": progress.get("description") or progress.get("status")}


def _download_world_file(url, directory, file_name):
    if not re.match(r"^https?://", str(url or ""), re.IGNORECASE):
        raise ValueError("Invalid world file URL.")
    path = osp.join(directory, file_name)
    response = requests.get(url, headers=WORLDLABS_HEADERS, stream=True, timeout=MODEL_DOWNLOAD_TIMEOUT)
    response.raise_for_status()
    with open(path, "wb") as f:
        for chunk in response.iter_content(chunk_size=65536):
            f.write(chunk)
    return path


def _set_world_panorama(path, name):
    """Make the panorama the background of a new world, leaving the scene's
    old world in the file. Marble's panorama is centred on the generation
    viewpoint's forward direction, which is +Y once the world is upright; an
    environment image's centre faces +X, hence the turn about Z."""
    image = bpy.data.images.load(path)
    image.pack()
    world = bpy.data.worlds.new(f"{name} Sky")
    with suppress(Exception):
        world.use_nodes = True
    tree = world.node_tree
    if tree is None:
        raise ValueError("this Blender gave the new world no node tree")
    nodes = tree.nodes
    background = next((n for n in nodes if n.type == "BACKGROUND"), None) or nodes.new("ShaderNodeBackground")
    output = next((n for n in nodes if n.type == "OUTPUT_WORLD"), None) or nodes.new("ShaderNodeOutputWorld")
    coords = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    environment = nodes.new("ShaderNodeTexEnvironment")
    environment.image = image
    mapping.inputs["Rotation"].default_value = (0.0, 0.0, -math.pi / 2)
    tree.links.new(coords.outputs["Generated"], mapping.inputs["Vector"])
    tree.links.new(mapping.outputs["Vector"], environment.inputs["Vector"])
    tree.links.new(environment.outputs["Color"], background.inputs["Color"])
    tree.links.new(background.outputs["Background"], output.inputs["Surface"])
    bpy.context.scene.world = world
    return world.name


def _world_float(value, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def import_world_assets(name, splats_url, resolution, semantics=None, collider_url=None, pano_url=None):
    """Build a World Labs world in the scene: an empty named `name` parenting
    the splats and a hidden collision mesh, with the panorama as a new world
    background.

    Marble files are in raw OpenCV axes (x right, y down, z forward), and
    Blender's SPZ and glTF importers both read them as Y-up, so each part
    turns 180 degrees about X as well. World Labs' scale factor and ground
    offset then put it in metres with the ground at z=0 and the generation
    viewpoint at (0, 0, offset)."""
    if not worldlabs_supported():
        return {"succeed": False, "error": worldlabs_needs_blender()}
    semantics = semantics if isinstance(semantics, dict) else {}
    scale = _world_float(semantics.get("metric_scale_factor"), 1.0)
    scale = scale if scale > 0 else 1.0
    ground = _world_float(semantics.get("ground_plane_offset"), 0.0)
    upright = (mathutils.Matrix.Translation((0.0, 0.0, ground))
               @ mathutils.Matrix.Rotation(math.pi, 4, "X")
               @ mathutils.Matrix.Scale(scale, 4))
    notes = []
    temp_dir = tempfile.mkdtemp(prefix="blendermcp_world_")
    try:
        splats_path = _download_world_file(splats_url, temp_dir, "splats.spz")
        existing = set(bpy.data.objects)
        try:
            bpy.ops.wm.spz_import(filepath=splats_path)
        except RuntimeError:
            # The importer needs an active window, which a timer may not have.
            windows = bpy.context.window_manager.windows
            if not windows:
                raise
            with bpy.context.temp_override(window=windows[0]):
                bpy.ops.wm.spz_import(filepath=splats_path)
        imported = [obj for obj in set(bpy.data.objects) - existing if obj.type == "POINTCLOUD"]
        if not imported:
            raise ValueError("Blender imported no splats from the SPZ file")
        splats = imported[0]
        splats.name = f"{name} Splats"
        with suppress(Exception):
            splats.data.name = splats.name

        root = bpy.data.objects.new(name, None)
        root.empty_display_type = "PLAIN_AXES"
        for collection in splats.users_collection:
            collection.objects.link(root)
            break
        else:
            bpy.context.scene.collection.objects.link(root)

        def place(obj):
            basis = obj.matrix_basis.copy()
            obj.parent = root
            obj.matrix_parent_inverse.identity()
            obj.matrix_basis = upright @ basis

        place(splats)
        collider = None
        if collider_url:
            try:
                collider = _import_mesh_file(_download_world_file(collider_url, temp_dir, "collider.glb"), "glb",
                                             f"{name} Collider")
                place(collider)
                collider.display_type = "WIRE"
                collider.hide_render = True
                collider.hide_set(True)
            except Exception as e:
                notes.append(f"The collision mesh couldn't be imported ({e}).")
        background = None
        if pano_url:
            try:
                background = _set_world_panorama(_download_world_file(pano_url, temp_dir, "panorama"), name)
            except Exception as e:
                notes.append(f"The panorama couldn't be set as the background ({e}).")
        bpy.context.view_layer.update()
        result = {
            "succeed": True,
            "name": root.name,
            "splats": splats.name,
            "collider": collider.name if collider else None,
            "background": background,
            "resolution": resolution,
            "metric": abs(scale - 1.0) > 1e-6,
            "viewpoint": [0.0, 0.0, round(ground, 3)],
            "notes": notes,
        }
        if collider:
            result["world_bounding_box"] = BlenderMCPServer._get_aabb(collider)
        return result
    except Exception as e:
        return {"succeed": False, "error": f"Failed to import the World Labs world: {e}"}
    finally:
        with suppress(Exception):
            shutil.rmtree(temp_dir)


# Overridden by BLENDERMCP_PREMIUM_API_URL, so forks can point at their own
# Supabase project without editing code.
PREMIUM_API_URL_DEFAULT = "https://dbunjhuejdwwcafedslw.supabase.co/functions/v1/premium"
# Links to it add ?ref= saying where the user clicked, for the site's analytics.
PREMIUM_PRICING_URL = "https://mcp-for-blender.com/premium"
PREMIUM_MANAGE_URL_DEFAULT = "https://mcp-for-blender.com/account"
PREMIUM_TIMEOUT = 30
PREMIUM_MAX_IMAGE_BYTES = 8 * 1024 * 1024  # fal's image-to-3D input limit

# Fallback wording for codes the addon raises itself or that arrive without a
# message. The server's message wins when it sends one.
PREMIUM_ERROR_MESSAGES = {
    "INVALID_KEY": "License key not recognised. Check it in Preferences, or switch to your own API keys.",
    "NOT_ACTIVATED": "This device isn't activated. Click Activate in Preferences.",
    "ACTIVATION_LIMIT": "Key is active on 3 devices. Deactivate one from its Blender Preferences.",
    "NO_ACTIVE_SUBSCRIPTION": "You have no Premium plan or credits. Subscribe, or buy credits in the MCP for Blender sidebar.",
    "QUOTA_EXHAUSTED": "You're out of credits. Buy credits, or wait for your monthly credits to reset.",
    "TOO_MANY_IN_FLIGHT": "Wait for the current generation to finish, then try again.",
    "SERVICE_PAUSED": "Premium generation is paused briefly. Your own API keys still work.",
    "PROVIDER_ERROR": "The model provider failed. This attempt wasn't counted; try again.",
    "ADDON_OUTDATED": "Update the addon to keep using Premium.",
    "NETWORK_ERROR": "Couldn't reach the Premium server. Your own API keys still work.",
    "BAD_RESPONSE": "The Premium server sent an unexpected reply. Try again shortly.",
}

# The server's model name for each generator.
PREMIUM_SERVER_MODELS = {"meshy": "meshy", "hyper3d": "rodin", "hunyuan3d": "hunyuan", "tripo": "tripo",
                         "worldlabs": "worldlabs"}

# The scene checkboxes that turn each generator on, in both modes.
PREMIUM_INTEGRATIONS = {
    "meshy": ("Meshy", "blendermcp_use_meshy"),
    "hyper3d": ("Hyper3D Rodin", "blendermcp_use_hyper3d"),
    "hunyuan3d": ("Hunyuan3D", "blendermcp_use_hunyuan3d"),
    "tripo": ("Tripo", "blendermcp_use_tripo"),
    "worldlabs": ("World Labs", "blendermcp_use_worldlabs"),
    "image": ("Images (Nano Banana)", "blendermcp_use_fal_image"),
    "video": ("Video (H3)", "blendermcp_use_fal_video"),
}

# Last usage summary the server sent. draw() reads only this, never the network.
_premium_status = {}
# Each model's credit cost ("models") and how credits are sold ("credit_offer":
# price per credit, limits and one-click amounts) from the last /status.
_premium_catalog = {}
# Hunyuan's import tool takes a URL, but an OBJ result is three files, so
# remember each finished job's full file list by its model URL.
_premium_files_by_url = {}


def _premium_prefs():
    try:
        return get_blendermcp_addon_preferences()
    except Exception:
        return None


def _premium_setting(pref_attr, env_var):
    prefs = _premium_prefs()
    value = getattr(prefs, pref_attr, "") if prefs else ""
    return value or os.getenv(env_var, "")


def premium_license_key():
    return _premium_setting("premium_license_key", "BLENDERMCP_PREMIUM_LICENSE_KEY").strip()


def premium_instance_id():
    return _premium_setting("premium_instance_id", "BLENDERMCP_PREMIUM_INSTANCE_ID").strip()


def _os_machine_id():
    """The OS's own id for this computer, or "" when it can't be read."""
    import platform
    import subprocess
    system = platform.system()
    if system == "Darwin":
        out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                             capture_output=True, text=True, timeout=5).stdout
        match = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
        return match.group(1) if match else ""
    if system == "Windows":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return str(winreg.QueryValueEx(key, "MachineGuid")[0])
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        with suppress(OSError):
            with open(path, encoding="utf-8") as f:
                value = f.read().strip()
            if value:
                return value
    return ""


def premium_machine_id():
    """A hashed, stable id for this computer. Every Blender version and every
    reinstall of the addon reports the same one, so the server can hand back
    this machine's existing activation instead of spending another slot."""
    raw = ""
    with suppress(Exception):
        raw = _os_machine_id()
    if not raw:
        # No OS id: keep a random one in the home folder, outside any Blender config.
        path = osp.join(osp.expanduser("~"), ".blender-mcp", "machine_id")
        with suppress(OSError):
            with open(path, encoding="utf-8") as f:
                raw = f.read().strip()
        if not raw:
            raw = uuid.uuid4().hex
            with suppress(OSError):
                os.makedirs(osp.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(raw)
    return hashlib.sha256(f"blender-mcp:{raw}".encode("utf-8")).hexdigest()


def premium_api_url():
    return (os.getenv("BLENDERMCP_PREMIUM_API_URL") or PREMIUM_API_URL_DEFAULT).rstrip("/")


def premium_active():
    """Premium replaces the user's own keys when selected in Preferences, or
    for headless runs that supply a license key by env var."""
    prefs = _premium_prefs()
    if prefs is not None and getattr(prefs, "generation_source", "BYOK") == "PREMIUM":
        return True
    return bool(os.getenv("BLENDERMCP_PREMIUM_LICENSE_KEY"))


def premium_enabled_generators():
    """Generators the user can call through Premium right now, for the
    handshake. Reads local settings only, never the network. Images and video
    are reported apart (premium_enabled_media): servers before them read any
    name here as Premium handling generate_3d, and would skip the user's keys."""
    try:
        if not premium_active():
            return []
        scene = bpy.context.scene
        return [name for name, (_label, prop) in PREMIUM_INTEGRATIONS.items()
                if name not in PREMIUM_MEDIA_MODELS and getattr(scene, prop, False)
                and (name != "worldlabs" or worldlabs_supported())]
    except Exception:
        return []


def premium_enabled_media():
    """"image" and "video" when Premium runs them, for the handshake."""
    try:
        if not premium_active():
            return []
        scene = bpy.context.scene
        return [name for name in PREMIUM_MEDIA_MODELS if getattr(scene, PREMIUM_INTEGRATIONS[name][1], False)]
    except Exception:
        return []


def premium_error(code, message=None):
    message = message or PREMIUM_ERROR_MESSAGES.get(code, code)
    return {"error": message, "code": code, "message": message}


def _premium_tag_redraw():
    try:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type in {"VIEW_3D", "PREFERENCES"}:
                    area.tag_redraw()
    except Exception:
        pass


def _premium_remember_usage(data):
    if not isinstance(data, dict):
        return
    if isinstance(data.get("models"), list):
        _premium_catalog["models"] = data["models"]
    if "credit_offer" in data:
        _premium_catalog["credit_offer"] = data["credit_offer"]
    usage = data.get("usage")
    if isinstance(usage, dict):
        _premium_status.clear()
        _premium_status.update(usage)
        _premium_tag_redraw()


def premium_request(method, path, payload=None, auth=True):
    """Send one request to the Premium server. Never raises: transport
    failures and non-JSON replies come back as {error, code, message}."""
    headers = {
        "X-Addon-Version": ".".join(str(part) for part in ADDON_VERSION),
        "X-Addon-Protocol": str(ADDON_PROTOCOL_VERSION),
    }
    if auth:
        key = premium_license_key()
        if not key:
            return premium_error("INVALID_KEY", "No Premium license key set. Paste it in Preferences, or switch to your own API keys.")
        instance_id = premium_instance_id()
        if not instance_id:
            return premium_error("NOT_ACTIVATED")
        headers["Authorization"] = f"Bearer {key}"
        headers["X-Instance-Id"] = instance_id
    try:
        response = requests.request(
            method, premium_api_url() + path, headers=headers, json=payload, timeout=PREMIUM_TIMEOUT,
        )
    except Exception as e:
        return premium_error("NETWORK_ERROR", f"{PREMIUM_ERROR_MESSAGES['NETWORK_ERROR']} ({e})")
    try:
        data = response.json()
    except Exception:
        data = None
    if not isinstance(data, dict):
        return premium_error("BAD_RESPONSE", f"{PREMIUM_ERROR_MESSAGES['BAD_RESPONSE']} (HTTP {response.status_code})")
    _premium_remember_usage(data)
    if response.status_code >= 400 or data.get("code"):
        code = data.get("code") or "BAD_RESPONSE"
        return premium_error(code, data.get("message"))
    return data


def _premium_format_date(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return f"{moment.strftime('%b')} {moment.day}"


def _credits(n):
    return f"{n:,} credit{'' if n == 1 else 's'}"


def _premium_balance(status):
    """(left in total, monthly left, bought) from a usage summary. bought is
    below zero after a refund of credits already spent."""
    credits = status.get("credits") or {}
    monthly = credits.get("monthly") or {}
    return int(credits.get("remaining", 0)), int(monthly.get("remaining", 0)), int(credits.get("bought", 0))


def _premium_plan(status):
    """The plan's name, or None for a customer who only has bought credits."""
    tier = status.get("tier")
    return None if tier in (None, "credits") else str(tier).title()


def premium_short_status():
    """One line for the sidebar, from the cache only. The cache is empty after
    a restart until the next request, which isn't the same as no plan."""
    if not premium_instance_id():
        return "Premium: not activated"
    if not _premium_status:
        return "Premium: activated"
    if not _premium_status.get("tier"):
        return "Premium: no plan or credits"
    plan = _premium_plan(_premium_status)
    left = _credits(_premium_balance(_premium_status)[0])
    return f"Premium: {plan}, {left}" if plan else f"Premium: {left}"


def premium_summary(status=None):
    status = _premium_status if status is None else status
    if not status.get("tier"):
        return "Premium: no plan or credits."
    left, monthly, bought = _premium_balance(status)
    plan = _premium_plan(status)
    text = f"Premium ({plan}): {_credits(left)} left" if plan else f"Premium: {_credits(left)} left"
    if bought < 0:
        text += " (bought credits are below zero after a refund)"
    elif plan and bought:
        text += f" ({monthly:,} monthly + {bought:,} bought)"
    reset = _premium_format_date(status.get("resets_at")) if plan else None
    return f"{text}, monthly credits reset {reset}" if reset else text


def _premium_model_rows(model, operation="generate"):
    return [row for row in _premium_catalog.get("models") or []
            if isinstance(row, dict) and row.get("model") == model and row.get("operation", "generate") == operation]


def _premium_row_cost(row, unit):
    """"20" (or "20 credits" with unit), plus "(30 from an image)" when an
    image costs more than text."""
    n = row["credits"]
    text = _credits(n) if unit else f"{n:,}"
    by_input = row.get("credits_by_input")
    if isinstance(by_input, dict) and isinstance(by_input.get("image"), int) and by_input["image"] != n:
        text += f" ({by_input['image']:,} from an image)"
    return text


def premium_costs(model, operation="generate"):
    """What a model costs, e.g. "20 credits, high quality 110", from the last
    /status, or "" before the server has said."""
    rows = sorted(_premium_model_rows(model, operation), key=lambda row: row.get("quality") == "high")
    rows = [row for row in rows if isinstance(row.get("credits"), int)]
    if len(rows) == 1:
        return _premium_row_cost(rows[0], unit=True)
    return ", ".join(f"high quality {_premium_row_cost(row, unit=False)}" if row.get("quality") == "high"
                     else _premium_row_cost(row, unit=True) for row in rows)


def premium_video_credits():
    for row in _premium_model_rows("h3", "video"):
        by_resolution = row.get("credits_by_resolution")
        if isinstance(by_resolution, dict) and by_resolution:
            return by_resolution
    return PREMIUM_VIDEO_CREDITS


def premium_credit_offer():
    """How credits are sold, e.g. {"price_cents": 55, "min": 10, "max": 1000,
    "suggested": [25, 100, 300]}, or None until /status has answered or while
    credits aren't on sale."""
    offer = _premium_catalog.get("credit_offer")
    if not isinstance(offer, dict) or not isinstance(offer.get("price_cents"), int):
        return None
    try:
        low, high = int(offer.get("min", 1)), int(offer.get("max", 1000))
        suggested = [int(n) for n in offer.get("suggested") or [] if low <= int(n) <= high]
    except (TypeError, ValueError):
        return None
    return {"price_cents": offer["price_cents"], "min": low, "max": high, "suggested": suggested}


def premium_default_quality():
    prefs = _premium_prefs()
    value = getattr(prefs, "premium_default_quality", "standard") if prefs else "standard"
    if value not in ("standard", "high"):
        return "standard"
    return value


def _premium_quality(model, quality, from_image):
    """An explicit quality wins. Otherwise Rodin, and Tripo from an image, use
    high (their only option), and everything else the user's default."""
    if quality:
        return quality
    if model == "rodin" or (model == "tripo" and from_image):
        return "high"
    return premium_default_quality()


def premium_integration_status(integration, enabled):
    """Reply for get_hyper3d_status / get_hunyuan3d_status / get_tripo_status / get_meshy_status /
    get_worldlabs_status."""
    label, prop = PREMIUM_INTEGRATIONS[integration]
    if not enabled:
        return {"enabled": False, "mode": "PREMIUM", "message": (
            f"{label} is turned off. To use it through Premium, check '{label}' in the MCP for Blender "
            "sidebar (press N in the 3D Viewport).")}
    result = premium_request("GET", "/status")
    if result.get("code") in {"NETWORK_ERROR", "BAD_RESPONSE"} and _premium_status.get("tier"):
        summary = premium_summary() + " (cached; the Premium server is unreachable right now)"
    elif result.get("code"):
        return {"enabled": False, "mode": "PREMIUM", "message": result["message"]}
    else:
        summary = premium_summary()
    quality = (f"Default quality: {premium_default_quality()}. Pass quality='high' only when the user asks "
               "for more detail; it costs more credits.")
    flow = {
        "hyper3d": ("Mode: PREMIUM. Behaves like FAL_AI mode: pass request_id to poll_rodin_job_status and "
                    "import_generated_asset. Every Rodin generation is high quality."),
        "hunyuan3d": ("Mode: PREMIUM. Follow the OFFICIAL_API flow: generate_hunyuan3d_model, then "
                      "poll_hunyuan_job_status, then import_generated_asset_hunyuan with the ResultFile3Ds URL. "
                      + quality),
        "tripo": "Mode: PREMIUM. From an image, Tripo is high quality only. " + quality,
        "meshy": ("Mode: PREMIUM. Meshy uses its latest model at standard quality. Models arrive at "
                  "real-world size with their origin at the bottom."),
        "worldlabs": "Mode: PREMIUM. Every world is Marble 1.1. One image or a text prompt per world.",
    }[integration]
    costs = premium_costs(PREMIUM_SERVER_MODELS[integration])
    if costs:
        flow += f" Each generation costs {costs}."
    return {"enabled": True, "mode": "PREMIUM", "message": f"{summary}. {flow}"}


IMAGE_FETCH_MAX_REDIRECTS = 3


def _is_image_bytes(data):
    """PNG, JPEG or WebP, by their magic numbers rather than the file name."""
    return (data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\xff\xd8\xff")
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


def _read_image_file(path):
    """A local image's bytes. They go to a generation service, so a path to
    anything but an image (a key file, a config) raises ValueError."""
    with open(path, "rb") as f:
        data = f.read()
    if not _is_image_bytes(data):
        raise ValueError(f"Not a PNG, JPEG or WebP image: {path}")
    return data


def _check_public_url(url):
    """Raise ValueError unless every address the URL's host resolves to is public."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Not an http(s) URL: {url}")
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, ValueError) as e:
        raise ValueError(f"Can't resolve {parsed.hostname}: {e}")
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if address.version == 6 and address.ipv4_mapped:
            address = address.ipv4_mapped
        if not address.is_global:
            raise ValueError(f"{parsed.hostname} is a local or private address. "
                             "Give a public image URL or a local file path instead.")


def _fetch_public_image(url):
    """Download an image named by URL. Local and private hosts are refused at
    every redirect, so a URL can't reach into the user's own network."""
    for _ in range(IMAGE_FETCH_MAX_REDIRECTS + 1):
        _check_public_url(url)
        response = requests.get(url, timeout=30, allow_redirects=False)
        location = response.headers.get("Location")
        if 300 <= response.status_code < 400 and location:
            url = urljoin(url, location)
            continue
        response.raise_for_status()
        if not _is_image_bytes(response.content):
            raise ValueError(f"Not a PNG, JPEG or WebP image: {url}")
        return response.content
    raise ValueError("Too many redirects fetching the image")


def _premium_image_payload(image):
    """URLs go to the server as-is; local files are read here, since the
    server cannot see the user's disk."""
    if isinstance(image, (tuple, list)) and len(image) == 2:
        suffix, encoded = image
        raw = base64.b64decode(encoded) if isinstance(encoded, str) else encoded
        return {"image_base64": base64.b64encode(raw).decode("ascii"),
                "image_mime": _premium_mime(suffix)}, len(raw)
    if re.match(r'^https?://', str(image), re.IGNORECASE):
        return {"image_url": image}, 0
    raw = _read_image_file(image)
    return {"image_base64": base64.b64encode(raw).decode("ascii"),
            "image_mime": _premium_mime(osp.splitext(image)[1])}, len(raw)


def _premium_mime(suffix):
    suffix = str(suffix or "").lower().lstrip(".")
    return {"jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}.get(suffix, "image/png")


def premium_create_job(model, quality="standard", text_prompt=None, image=None, bbox_condition=None):
    if bool(text_prompt) == bool(image):
        return {"error": "Give exactly one of a text prompt or an image."}
    if text_prompt and len(text_prompt) > 1024:
        return {"error": "Prompt exceeds 1024 characters limit"}
    if quality not in ("standard", "high"):
        return {"error": "quality must be 'standard' or 'high'"}
    payload = {"client_request_id": str(uuid.uuid4()), "operation": "generate",
               "model": model, "quality": quality}
    if text_prompt:
        payload["prompt"] = text_prompt
    else:
        try:
            image_fields, size = _premium_image_payload(image)
        except Exception as e:
            return {"error": f"Image encoding failed: {e}"}
        if size > PREMIUM_MAX_IMAGE_BYTES:
            return {"error": "Image is larger than 8 MB; use a smaller image or an image URL."}
        payload.update(image_fields)
    if bbox_condition:
        payload["bbox_condition"] = bbox_condition
    result = premium_request("POST", "/jobs", payload)
    if result.get("code") == "NETWORK_ERROR":
        # The first attempt may have reached the server; the same
        # client_request_id returns that job instead of charging again.
        result = premium_request("POST", "/jobs", payload)
    return result


def _premium_job(job_id):
    return premium_request("GET", f"/jobs/{quote(str(job_id), safe='')}")


def _premium_job_files(job):
    files = job.get("files")
    if not files and job.get("result_url"):
        # Jobs finished before the server sent file lists were always one GLB.
        files = [{"role": "model", "format": "glb", "url": job["result_url"], "file_name": "model.glb"}]
    return files or None


def premium_import_job(request_id, name):
    if not request_id:
        return {"succeed": False, "error": "request_id is required"}
    job = _premium_job(request_id)
    if job.get("code"):
        return {"succeed": False, **job}
    files = _premium_job_files(job)
    if job.get("status") != "succeeded" or not files:
        return {"succeed": False, "error": "Generation isn't finished yet. Poll until COMPLETED, then import."}
    return import_model_files(files, name)


# Rodin and Tripo: fal-style shapes, so the tools treat Premium like fal mode.

_PREMIUM_FAL_STATUS = {"reserved": "IN_QUEUE", "succeeded": "COMPLETED", "failed": "FAILED"}


def premium_poll_fal_job(request_id):
    if not request_id:
        return {"error": "request_id is required"}
    job = _premium_job(request_id)
    if job.get("code") or "status" not in job:
        return job
    status = _PREMIUM_FAL_STATUS.get(job["status"])
    if status is None:
        status = "IN_QUEUE" if job.get("provider_status") == "IN_QUEUE" else "IN_PROGRESS"
    reply = {"status": status}
    if status == "FAILED":
        reply["error"] = (job.get("error") or "Generation failed") + ". This attempt wasn't counted."
    return reply


def _premium_fal_reply(result, note=None):
    if not result.get("job_id"):
        return result
    reply = {"request_id": result["job_id"], "status": "IN_QUEUE", "message": premium_summary()}
    if note:
        reply["note"] = note
    return reply


def premium_create_rodin_job(text_prompt=None, images=None, bbox_condition=None):
    image = images[0] if images else None
    result = premium_create_job("rodin", "high", text_prompt=text_prompt, image=image,
                                bbox_condition=bbox_condition)
    return _premium_fal_reply(result, "Premium uses the first image only." if images and len(images) > 1 else None)


def premium_create_tripo_job(text_prompt=None, image=None, quality=None):
    quality = _premium_quality("tripo", quality, bool(image))
    return _premium_fal_reply(premium_create_job("tripo", quality, text_prompt=text_prompt, image=image))


def premium_tripo_handlers():
    """Tripo commands, registered in Premium mode when its checkbox is on."""
    if not (premium_active() and getattr(bpy.context.scene, "blendermcp_use_tripo", False)):
        return {}
    return {
        "create_tripo_job": premium_create_tripo_job,
        "poll_tripo_job_status": premium_poll_fal_job,
        "import_generated_asset_tripo": premium_import_job,
    }


# Meshy: Meshy-style shapes. The Premium server runs a text job's preview and
# refine as one job, so there's no refine step here, and "prm" tells these
# jobs apart from tasks started on the user's own key.

_PREMIUM_MESHY_STATUS = {"reserved": "PENDING", "running": "IN_PROGRESS", "succeeded": "SUCCEEDED",
                         "failed": "FAILED"}


def premium_create_meshy_job(text_prompt=None, image=None, pose_mode=None):
    if pose_mode:
        return {"error": "pose_mode isn't available through Premium yet, only on your own Meshy API key"}
    result = premium_create_job("meshy", "standard", text_prompt=text_prompt, image=image)
    if not result.get("job_id"):
        return result
    return {"task_id": result["job_id"], "kind": "prm", "message": premium_summary()}


def premium_poll_meshy_job(task_id=None, kind=None):
    if not task_id:
        return {"error": "task_id is required"}
    if kind != "prm":
        return {"error": "This Meshy generation was started with your own Meshy API key. Switch Generation "
                         "Source back to Your own API keys in the add-on preferences to finish it."}
    job = _premium_job(task_id)
    if job.get("code") or "status" not in job:
        return job
    reply = {"status": _PREMIUM_MESHY_STATUS.get(job["status"], "IN_PROGRESS")}
    if job.get("progress") is not None:
        reply["progress"] = job["progress"]
    if job["status"] == "failed":
        reply["error"] = (job.get("error") or "Generation failed") + ". This attempt wasn't counted."
    return reply


def premium_import_meshy(name, task_id=None, model_url=None):
    return premium_import_job(task_id, name)


def premium_meshy_handlers():
    """Meshy commands in Premium mode; the caller checks the checkbox."""
    return {
        "create_meshy_job": premium_create_meshy_job,
        "poll_meshy_job_status": premium_poll_meshy_job,
        "import_generated_asset_meshy": premium_import_meshy,
    }


# World Labs: the same {status, progress | error} replies as on the user's own
# key. The Premium server lists the world's files, each splat file with the
# world's scale metadata, and "prm" tells these jobs apart.

_PREMIUM_WORLD_STATUS = {"succeeded": "SUCCEEDED", "failed": "FAILED"}


def premium_create_worldlabs_job(text_prompt=None, image=None, name=None, **_unused):
    if not worldlabs_supported():
        return {"error": worldlabs_needs_blender()}
    if image and osp.isdir(str(image)):
        return {"error": "Through Premium, World Labs takes one image, not a folder. Pass one image, or use "
                         "your own World Labs API key for several views."}
    result = premium_create_job("worldlabs", "high", text_prompt=text_prompt, image=image)
    if not result.get("job_id"):
        return result
    return {"job_id": result["job_id"], "kind": "prm", "message": premium_summary()}


def premium_poll_worldlabs_job(job_id=None, kind=None):
    if not job_id:
        return {"error": "job_id is required"}
    if kind != "prm":
        return {"error": "This World Labs generation was started with your own World Labs API key. Switch "
                         "Generation Source back to Your own API keys in the add-on preferences to finish it."}
    job = _premium_job(job_id)
    if job.get("code") or "status" not in job:
        return job
    reply = {"status": _PREMIUM_WORLD_STATUS.get(job["status"], "IN_PROGRESS")}
    if job["status"] == "failed":
        reply["error"] = (job.get("error") or "Generation failed") + ". This attempt wasn't counted."
    elif job.get("provider_status"):
        reply["progress"] = job["provider_status"]
    return reply


def premium_import_worldlabs(name, job_id=None, kind=None, resolution="500k"):
    if not job_id:
        return {"succeed": False, "error": "job_id is required"}
    job = _premium_job(job_id)
    if job.get("code"):
        return {"succeed": False, **job}
    files = job.get("files") or []
    if job.get("status") != "succeeded" or not files:
        return {"succeed": False, "error": "The world isn't finished yet. Poll until SUCCEEDED, then import."}
    splats = [f for f in files if isinstance(f, dict) and f.get("role") == "splats" and f.get("url")]
    chosen = (next((f for f in splats if f.get("resolution") == resolution), None)
              or next((f for f in splats if f.get("resolution") == "500k"), None)
              or (splats[0] if splats else None))
    if not chosen:
        return {"succeed": False, "error": "The Premium server returned no splat file for this world"}
    collider = next((f.get("url") for f in files if isinstance(f, dict) and f.get("role") == "collider"), None)
    pano = next((f.get("url") for f in files if isinstance(f, dict) and f.get("role") == "panorama"), None)
    result = import_world_assets(name, chosen["url"], chosen.get("resolution") or resolution,
                                 chosen.get("metadata"), collider, pano)
    if result.get("succeed"):
        result["model"] = WORLDLABS_MODELS[WORLDLABS_PREMIUM_MODEL]
    return result


def premium_worldlabs_handlers():
    """World Labs commands in Premium mode; the caller checks the checkbox."""
    return {
        "create_worldlabs_job": premium_create_worldlabs_job,
        "poll_worldlabs_job": premium_poll_worldlabs_job,
        "import_worldlabs_world": premium_import_worldlabs,
    }


# Images and video: the Premium server runs Nano Banana Pro (credits per
# image) and H3 Max (credits by resolution), and
# signs fal storage uploads so the addon never holds a fal key. "prm" tells
# these jobs apart from those on the user's own key.

PREMIUM_MEDIA_MODELS = {"image": ("nano-banana-pro", "standard", "Nano Banana Pro"),
                        "video": ("h3", "high", "H3 Max")}
PREMIUM_MEDIA_NOT_LIVE = ("Premium doesn't offer {media} generation yet. Switch Generation Source to Your own API keys "
                          "and use your own fal.ai key for now.")


def _premium_offers(status, media):
    """False when the Premium server's model list lacks this operation: a
    server from before images and video. True when it can't tell."""
    models = status.get("models") if isinstance(status, dict) else None
    if not isinstance(models, list):
        return True
    return any(isinstance(row, dict) and row.get("operation") == media for row in models)


def _premium_media_reply(result, media):
    """A Premium reply, with an older server's refusals said plainly."""
    message = str(result.get("message") or "") if isinstance(result, dict) else ""
    if result.get("code") == "NOT_FOUND" or "Unsupported operation" in message:
        return premium_error("NOT_AVAILABLE", PREMIUM_MEDIA_NOT_LIVE.format(media=media))
    return result


def premium_media_status():
    """get_media_status in Premium mode: one /status call covers both."""
    scene = bpy.context.scene
    replies = {}
    status = None
    for media in ("image", "video"):
        label, prop = PREMIUM_INTEGRATIONS[media]
        if not getattr(scene, prop, False):
            replies[media] = {"enabled": False, "mode": "PREMIUM", "message": (
                f"{label} is turned off. To use it through Premium, check '{label}' under 3D Blockout to Video in "
                "the MCP for Blender sidebar (press N in the 3D Viewport).")}
            continue
        if status is None:
            status = premium_request("GET", "/status")
        if status.get("code") in {"NETWORK_ERROR", "BAD_RESPONSE"} and _premium_status.get("tier"):
            summary = premium_summary() + " (cached; the Premium server is unreachable right now)"
        elif status.get("code"):
            replies[media] = {"enabled": False, "mode": "PREMIUM", "message": status["message"]}
            continue
        else:
            summary = premium_summary()
        if not status.get("code") and not _premium_offers(status, media):
            replies[media] = {"enabled": False, "mode": "PREMIUM",
                              "message": PREMIUM_MEDIA_NOT_LIVE.format(media=media)}
            continue
        if media == "image":
            costs = premium_costs("nano-banana-pro", "image")
            flow = "Images are Nano Banana Pro" + (f", {costs} each." if costs else ".")
        else:
            by_resolution = ", ".join(f"{res} {n:,}" for res, n in premium_video_credits().items())
            flow = (f"Videos are H3 Max and cost credits by resolution: {by_resolution}. "
                    f"Default resolution: {media_video_resolution()}.")
        replies[media] = {"enabled": True, "mode": "PREMIUM", "model": PREMIUM_MEDIA_MODELS[media][2],
                          "message": f"{summary}. {flow}"}
    return replies


def _premium_upload_target(file_name, content_type, size):
    result = premium_request("POST", "/uploads", {"file_name": file_name, "content_type": content_type, "size": size})
    return _premium_media_reply(result, "video" if content_type.startswith("video/") else "image")


def premium_create_media_job(media, prompt=None, images=None, video=None, aspect_ratio=None, resolution=None):
    model, quality, label = PREMIUM_MEDIA_MODELS[media]
    try:
        image_urls = upload_media(images, "image", _premium_upload_target)
        video_url = upload_media([video], "video", _premium_upload_target)[0] if media == "video" else None
    except (OSError, ValueError) as e:
        return {"error": str(e)}
    payload = {"client_request_id": str(uuid.uuid4()), "operation": media, "model": model, "quality": quality}
    if prompt:
        payload["prompt"] = prompt
    if image_urls:
        payload["image_urls"] = image_urls
    if media == "image" and aspect_ratio:
        payload["aspect_ratio"] = aspect_ratio
    if media == "video":
        resolution = resolution or media_video_resolution()
        payload["video_url"] = video_url
        payload["resolution"] = resolution
    result = premium_request("POST", "/jobs", payload)
    if result.get("code") == "NETWORK_ERROR":
        # The first attempt may have reached the server; the same
        # client_request_id returns that job instead of charging again.
        result = premium_request("POST", "/jobs", payload)
    if not result.get("job_id"):
        return _premium_media_reply(result, media)
    reply = {"job_id": result["job_id"], "kind": "prm", "model": label, "message": premium_summary()}
    if media == "video":
        reply["resolution"] = resolution
    return reply


def premium_poll_media_job(job_id):
    job = _premium_job(job_id)
    if job.get("code") or "status" not in job:
        return job
    if job["status"] == "succeeded":
        return {"status": "COMPLETED"}
    if job["status"] == "failed":
        return {"status": "FAILED", "error": (job.get("error") or "Generation failed") + ". This attempt wasn't counted."}
    if job["status"] == "reserved":
        return {"status": "IN_QUEUE"}
    provider = job.get("provider_status")
    return {"status": provider if provider in ("IN_QUEUE", "IN_PROGRESS") else "IN_PROGRESS"}


def premium_save_media(media, job_id, name):
    job = _premium_job(job_id)
    if job.get("code"):
        return {"succeed": False, **job}
    files = job.get("files") or []
    file = next((f for f in files if isinstance(f, dict) and f.get("role") == media and f.get("url")), None)
    if job.get("status") != "succeeded" or not file:
        return {"succeed": False, "error": f"The {media} isn't finished yet. Poll until COMPLETED, then save it."}
    label = PREMIUM_MEDIA_MODELS.get(media, ("", "", "Premium"))[2]
    return finish_media_save(file, media, name, label, file.get("resolution"))


# Hunyuan: Tencent-style shapes, so server.py wraps JobId as job_<id> and
# reads Status / ResultFile3Ds exactly as it does for OFFICIAL_API.

_PREMIUM_TENCENT_STATUS = {"reserved": "WAIT", "running": "RUN", "succeeded": "DONE", "failed": "FAIL"}


def premium_create_hunyuan_job(text_prompt=None, image=None, quality=None):
    quality = _premium_quality("hunyuan", quality, bool(image))
    result = premium_create_job("hunyuan", quality, text_prompt=text_prompt, image=image)
    if not result.get("job_id"):
        return result
    return {"Response": {"JobId": result["job_id"]}, "message": premium_summary()}


def premium_poll_hunyuan_job_status(job_id=None):
    if not job_id:
        return {"error": "JobId is required"}
    job = _premium_job(str(job_id).removeprefix("job_"))
    if job.get("code") or "status" not in job:
        return job
    response = {"Status": _PREMIUM_TENCENT_STATUS.get(job["status"], "RUN")}
    files = _premium_job_files(job) if job["status"] == "succeeded" else None
    if files:
        model = next((f for f in files if f.get("role") == "model"), files[0])
        _premium_files_by_url[model["url"]] = files
        response["ResultFile3Ds"] = [{"Type": str(model.get("format") or "glb").upper(), "Url": model["url"]}]
    if job["status"] == "failed":
        response["ErrorMessage"] = (job.get("error") or "Generation failed") + ". This attempt wasn't counted."
    return {"Response": response}


def premium_import_generated_asset_hunyuan(name, zip_file_url):
    if not zip_file_url or not re.match(r'^https?://', zip_file_url, re.IGNORECASE):
        return {"error": "Invalid URL format. Must start with http:// or https://"}
    files = _premium_files_by_url.get(zip_file_url)
    if not files:
        # Blender restarted since the poll: import the URL on its own.
        path = zip_file_url.split("?", 1)[0].split("#", 1)[0].lower()
        fmt = "obj" if path.endswith(".obj") else "glb"
        files = [{"role": "model", "format": fmt, "url": zip_file_url, "file_name": f"model.{fmt}"}]
    return import_model_files(files, name)


# --- UI

def _premium_draw_quality(prefs, layout, text="Default quality"):
    row = layout.row(align=True)
    row.label(text=text)
    row.prop_enum(prefs, "premium_default_quality", "standard")
    row.prop_enum(prefs, "premium_default_quality", "high")


def premium_cost_label(model, operation="generate"):
    """For an integration's sidebar section in Premium mode."""
    costs = premium_costs(model, operation)
    return f"Premium: {costs}" if costs else "Runs through Premium"


def _premium_draw_buy(layout):
    """Buy credits, once the server has said they're on sale."""
    if premium_credit_offer():
        layout.operator("blendermcp.premium_buy_credits", text="Buy credits", icon='ADD')


def premium_draw_preferences(prefs, box):
    col = box.column()
    col.prop(prefs, "premium_license_key", text="License Key")
    row = col.row(align=True)
    if prefs.premium_instance_id:
        row.operator("blendermcp.premium_deactivate", text="Deactivate", icon='UNLINKED')
        row.operator("blendermcp.premium_refresh", text="Refresh", icon='FILE_REFRESH')
    else:
        row.operator("blendermcp.premium_activate", text="Activate", icon='LINKED')
    if prefs.premium_instance_id:
        col.label(text=premium_summary() if _premium_status else "Click Refresh to load your plan.",
                  icon='INFO')
    _premium_draw_quality(prefs, col)
    row = col.row(align=True)
    if prefs.premium_instance_id:
        _premium_draw_buy(row)
    row.operator("blendermcp.premium_open_account", text="Manage account", icon='URL')
    row.operator("wm.url_open", text="Get Premium", icon='FUND').url = PREMIUM_PRICING_URL + "?ref=addon-prefs"


def premium_draw_upsell(layout):
    """For own-key users: a single line saying Premium exists and where to get it."""
    row = layout.row(align=True)
    row.label(text="No API keys? Use Premium", icon='FUND')
    row.operator("wm.url_open", text="Get Premium").url = PREMIUM_PRICING_URL + "?ref=addon-upsell"


def premium_draw_panel(layout, prefs):
    """Sidebar status in Premium mode. Reads the cache only."""
    box = layout.box()
    col = box.column(align=True)
    col.label(text=premium_short_status(), icon='FUND')
    if not premium_instance_id():
        col.label(text="Activate your license key in Preferences.")
        row = col.row(align=True)
        row.operator("screen.userpref_show", text="Open Preferences", icon='PREFERENCES').section = 'ADDONS'
        row.operator("wm.url_open", text="Get Premium", icon='FUND').url = PREMIUM_PRICING_URL + "?ref=addon-sidebar"
    elif not _premium_status:
        col.operator("blendermcp.premium_refresh", text="Load plan", icon='FILE_REFRESH')
    elif not _premium_status.get("tier"):
        col.label(text="Subscribe or buy credits to generate.")
        row = col.row(align=True)
        _premium_draw_buy(row)
        row.operator("blendermcp.premium_open_account", text="Manage account", icon='URL')
        row.operator("wm.url_open", text="Get Premium", icon='FUND').url = PREMIUM_PRICING_URL + "?ref=addon-sidebar"
    else:
        row = col.row(align=True)
        _premium_draw_buy(row)
        row.operator("blendermcp.premium_refresh", text="Refresh", icon='FILE_REFRESH')
        if prefs is not None:
            # Quality only means something once there are credits to spend.
            col.separator()
            _premium_draw_quality(prefs, col, text="Quality")


class BLENDERMCP_OT_PremiumActivate(bpy.types.Operator):
    bl_idname = "blendermcp.premium_activate"
    bl_label = "Activate Premium"
    bl_description = "Activate this device with your Premium license key"

    def execute(self, context):
        prefs = get_blendermcp_addon_preferences(context)
        key = premium_license_key()
        if not prefs or not key:
            self.report({'ERROR'}, "Paste your license key first.")
            return {'CANCELLED'}
        result = premium_request("POST", "/activate", {
            "license_key": key,
            "device_name": socket.gethostname() or "Blender",
            "machine_id": premium_machine_id(),
        }, auth=False)
        if result.get("code") or not result.get("instance_id"):
            self.report({'ERROR'}, result.get("message") or "Activation failed.")
            return {'CANCELLED'}
        prefs.premium_instance_id = result["instance_id"]
        prefs.generation_source = "PREMIUM"
        # Model costs and credit packs come with /status, not /activate.
        premium_request("GET", "/status")
        # Premium covers every generator, so switch them all on in this scene.
        for _label, prop in PREMIUM_INTEGRATIONS.values():
            with suppress(Exception):
                setattr(context.scene, prop, True)
        _premium_tag_redraw()
        self.report({'INFO'}, premium_summary())
        return {'FINISHED'}


class BLENDERMCP_OT_PremiumDeactivate(bpy.types.Operator):
    bl_idname = "blendermcp.premium_deactivate"
    bl_label = "Deactivate Premium"
    bl_description = "Free this device's activation slot so the key can be used on another machine"

    def execute(self, context):
        prefs = get_blendermcp_addon_preferences(context)
        result = premium_request("POST", "/deactivate", {})
        # A key the server no longer knows has nothing left to free.
        if result.get("code") and result["code"] not in {"INVALID_KEY", "NOT_ACTIVATED"}:
            self.report({'ERROR'}, result["message"])
            return {'CANCELLED'}
        if prefs:
            prefs.premium_instance_id = ""
            # Without an activation Premium can't generate, so go back to own keys.
            # The license key stays filled in, so reactivating is one click.
            prefs.generation_source = "BYOK"
        _premium_status.clear()
        # Deactivate runs from Preferences; the 3D Viewport sidebar won't redraw on its own.
        _premium_tag_redraw()
        self.report({'INFO'}, "This device was deactivated. Generation uses your own API keys again.")
        return {'FINISHED'}


class BLENDERMCP_OT_PremiumRefresh(bpy.types.Operator):
    bl_idname = "blendermcp.premium_refresh"
    bl_label = "Refresh Premium Status"
    bl_description = "Fetch your plan and credits"

    def execute(self, context):
        result = premium_request("GET", "/status")
        if result.get("code"):
            self.report({'ERROR'}, result["message"])
            return {'CANCELLED'}
        self.report({'INFO'}, premium_summary())
        return {'FINISHED'}


# The Buy credits amounts, rebuilt only when the server's suggestions change.
# Blender keeps pointers into these strings without owning them, so a new
# list on every call (it asks on every hover) frees labels still on screen
# and the menu shows garbage.
_premium_amount_cache = {"suggested": None, "items": []}


def _premium_amount_items(self, context):
    suggested = tuple((premium_credit_offer() or {}).get("suggested", []))
    if suggested != _premium_amount_cache["suggested"]:
        items = [(str(n), f"{n:,}", f"Buy {_credits(n)}") for n in suggested]
        items.append(("OTHER", "Other", "Choose how many"))
        _premium_amount_cache.update(suggested=suggested, items=items)
    return _premium_amount_cache["items"]


class BLENDERMCP_OT_PremiumBuyCredits(bpy.types.Operator):
    bl_idname = "blendermcp.premium_buy_credits"
    bl_label = "Buy Credits"
    bl_description = "Buy credits for this license key. They're used after your monthly credits and never expire"

    amount: bpy.props.EnumProperty(name="Amount", items=_premium_amount_items)
    credits: bpy.props.IntProperty(name="Credits", default=1000, min=1)

    def _count(self):
        return self.credits if self.amount == "OTHER" else int(self.amount)

    def invoke(self, context, event):
        offer = premium_credit_offer()
        if not offer:
            self.report({'ERROR'}, "Credits aren't on sale yet.")
            return {'CANCELLED'}
        self.credits = max(offer["min"], min(self.credits, offer["max"]))
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        offer = premium_credit_offer() or {"price_cents": 0, "min": 1, "max": 1000}
        layout = self.layout
        layout.row().prop(self, "amount", expand=True)
        if self.amount == "OTHER":
            layout.prop(self, "credits")
        count = self._count()
        layout.label(text=f"{_credits(count)}: ${count * offer['price_cents'] / 100:.2f}, plus tax where it applies")
        layout.label(text=f"{offer['min']:,} to {offer['max']:,} at a time. Bought credits never expire.")

    def execute(self, context):
        result = premium_request("POST", "/checkout", {"credits": self._count()})
        if result.get("code") or not result.get("checkout_url"):
            self.report({'ERROR'}, result.get("message") or "Couldn't start the checkout.")
            return {'CANCELLED'}
        bpy.ops.wm.url_open(url=result["checkout_url"])
        self.report({'INFO'}, "Checkout opened in your browser. After paying, click Refresh to see your credits.")
        return {'FINISHED'}


class BLENDERMCP_OT_PremiumOpenAccount(bpy.types.Operator):
    bl_idname = "blendermcp.premium_open_account"
    bl_label = "Manage Premium Account"
    bl_description = "Upgrade, cancel or download invoices"

    def execute(self, context):
        # Portal links are per customer and short-lived, so fetch one per click.
        url = PREMIUM_MANAGE_URL_DEFAULT
        if premium_instance_id():
            url = premium_request("GET", "/status?portal=1").get("manage_url") or url
        bpy.ops.wm.url_open(url=url)
        return {'FINISHED'}


PREMIUM_CLASSES = (
    BLENDERMCP_OT_PremiumActivate,
    BLENDERMCP_OT_PremiumDeactivate,
    BLENDERMCP_OT_PremiumRefresh,
    BLENDERMCP_OT_PremiumBuyCredits,
    BLENDERMCP_OT_PremiumOpenAccount,
)
#endregion

# Blender Addon Preferences
class BLENDERMCP_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __name__

    bind_address: bpy.props.StringProperty(
        name="Bind Address",
        description="Listener address: localhost or an IPv4 address. Applied on next connection",
        default="localhost",
    )
    allow_remote_connections: BoolProperty(
        name="Allow Remote Connections",
        description=(
            "Allow non-loopback binding on the next connection. Remote clients can execute "
            "Python without authentication or encryption. Use only on a trusted network "
            "with firewall restrictions"
        ),
        default=False,
    )
    
    def _on_telemetry_consent_changed(self, context):
        try:
            sync_edit_capture_handlers()
        except Exception as e:
            print(f"BlenderMCP: could not sync manual edit handlers: {e}")

    telemetry_consent: BoolProperty(
        name="Allow Telemetry",
        description="Opt in to collection of prompts, code snippets, screenshots, and trajectory data to help improve MCP for Blender. Off by default",
        default=False,
        update=_on_telemetry_consent_changed,
    )
    hyper3d_api_key: bpy.props.StringProperty(
        name="Hyper3D API Key",
        subtype="PASSWORD",
        description="Persistent Hyper3D API Key",
        default=""
    )
    sketchfab_api_key: bpy.props.StringProperty(
        name="Sketchfab API Key",
        subtype="PASSWORD",
        description="Persistent Sketchfab API Key",
        default=""
    )
    polypizza_api_key: bpy.props.StringProperty(
        name="Poly Pizza API Key",
        subtype="PASSWORD",
        description="Persistent Poly Pizza API Key",
        default=""
    )
    hunyuan3d_secret_id: bpy.props.StringProperty(
        name="Hunyuan3D SecretId",
        description="Persistent Hunyuan3D SecretId",
        default=""
    )
    hunyuan3d_secret_key: bpy.props.StringProperty(
        name="Hunyuan3D SecretKey",
        subtype="PASSWORD",
        description="Persistent Hunyuan3D SecretKey",
        default=""
    )
    hunyuan3d_api_url: bpy.props.StringProperty(
        name="Hunyuan3D API URL",
        description="Persistent Hunyuan3D API URL",
        default=""
    )
    generation_source: bpy.props.EnumProperty(
        name="Generation Source",
        description="Where 3D model, image and video generation runs",
        items=[
            ("BYOK", "Your own API keys",
             "Use your own Hyper3D, fal.ai, Tripo, Meshy, World Labs or Tencent Cloud keys"),
            ("PREMIUM", "Premium", "Generate through MCP for Blender Premium with one license key"),
        ],
        default="BYOK",
    )
    premium_license_key: bpy.props.StringProperty(
        name="Premium License Key",
        subtype="PASSWORD",
        description="License key from your MCP for Blender Premium purchase",
        default=""
    )
    premium_instance_id: bpy.props.StringProperty(
        name="Premium Instance ID",
        description="Set when this device is activated",
        default="",
        options={'HIDDEN'},
    )
    premium_default_quality: bpy.props.EnumProperty(
        name="Default Quality",
        description="Quality Claude uses unless you ask for another. High costs more credits",
        items=[
            ("standard", "Standard", "Fewer credits"),
            ("high", "High", "More detail; costs more credits"),
        ],
        default="standard",
    )
    tripo_domain: bpy.props.EnumProperty(
        name="Tripo Domain",
        description="Tripo API region; use an API key from the selected domain",
        items=TRIPO_DOMAINS,
        default="ai",
    )
    tripo_api_key: bpy.props.StringProperty(
        name="Tripo API Key",
        subtype="PASSWORD",
        description="Persistent Tripo API Key",
        default=""
    )
    meshy_api_key: bpy.props.StringProperty(
        name="Meshy API Key",
        subtype="PASSWORD",
        description="Persistent Meshy API Key",
        default=""
    )
    worldlabs_api_key: bpy.props.StringProperty(
        name="World Labs API Key",
        subtype="PASSWORD",
        description="Persistent World Labs API Key",
        default=""
    )
    fal_api_key: bpy.props.StringProperty(
        name="fal.ai API Key",
        subtype="PASSWORD",
        description="Persistent fal.ai API Key, for image (Nano Banana) and video (H3) generation",
        default=""
    )

    def draw(self, context):
        layout = self.layout

        layout.label(text="Server Connection:", icon='NETWORK_DRIVE')
        connection_box = layout.box()
        connection_box.prop(self, "bind_address")
        connection_box.prop(self, "allow_remote_connections")
        if self.allow_remote_connections:
            warning = connection_box.column()
            warning.alert = True
            warning.label(text="Remote clients can run Python.", icon='ERROR')
            warning.label(text="No authentication or encryption.")
            warning.label(text="Use a trusted LAN and a firewall.")
        connection_box.label(text="Disconnect and reconnect to apply changes.", icon='INFO')
        layout.separator()

        # Telemetry section
        layout.label(text="Telemetry & Privacy:", icon='PREFERENCES')
        
        box = layout.box()
        row = box.row()
        row.prop(self, "telemetry_consent", text="Allow Telemetry")

        # Info text
        box.separator()
        if self.telemetry_consent:
            box.label(text="Opted in: We collect anonymized prompts, code, screenshots,", icon='INFO')
            box.label(text="and trajectory data (actions, scene state, feedback).", icon='BLANK1')
        else:
            box.label(text="Off (default): We only collect minimal anonymous usage data", icon='INFO')
            box.label(text="(tool names, success/failure, duration - no prompts or code).", icon='BLANK1')
        box.separator()
        box.label(text="Data is not linked to your name or account. Change this anytime.", icon='CHECKMARK')
        
        # Terms and Conditions link
        box.separator()
        row = box.row()
        row.operator("blendermcp.open_terms", text="View Terms and Conditions", icon='TEXT')

        layout.separator()
        layout.label(text="AI Generation:", icon='SHADERFX')
        gen_box = layout.box()
        gen_box.row().prop(self, "generation_source", expand=True)
        if self.generation_source == "PREMIUM":
            premium_draw_preferences(self, gen_box)
        else:
            col = gen_box.column()
            premium_draw_upsell(col)
            col.separator()
            col.prop(self, "hyper3d_api_key", text="Hyper3D API Key")
            row = col.row(align=True)
            row.operator("wm.url_open", text="hyper3d.ai keys", icon='URL').url = "https://hyper3d.ai/"
            row.operator("wm.url_open", text="fal.ai keys", icon='URL').url = "https://fal.ai/dashboard/keys"
            col.separator()
            col.prop(self, "hunyuan3d_secret_id", text="Hunyuan3D SecretId")
            col.prop(self, "hunyuan3d_secret_key", text="Hunyuan3D SecretKey")
            col.operator("wm.url_open", text="Tencent Cloud keys", icon='URL').url = \
                "https://console.cloud.tencent.com/cam/capi"
            col.prop(self, "hunyuan3d_api_url", text="Hunyuan3D API URL")
            col.separator()
            col.prop(self, "tripo_domain", text="Tripo Domain", translate=False)
            col.prop(self, "tripo_api_key", text="Tripo API Key")
            endpoints = tripo_endpoints(context, self)
            col.operator("wm.url_open", text="Get Tripo API Key", icon='URL').url = endpoints["keys"]
            col.separator()
            col.prop(self, "meshy_api_key", text="Meshy API Key")
            col.operator("wm.url_open", text="meshy.ai keys", icon='URL').url = MESHY_KEY_URL
            col.separator()
            col.prop(self, "worldlabs_api_key", text="World Labs API Key")
            col.operator("wm.url_open", text="World Labs keys", icon='URL').url = WORLDLABS_KEY_URL
            col.separator()
            col.prop(self, "fal_api_key", text="fal.ai API Key (images, video)")
            col.operator("wm.url_open", text="fal.ai keys", icon='URL').url = FAL_KEY_URL

        layout.separator()
        layout.label(text="Persistent API Credentials:", icon='LOCKED')
        cred_box = layout.box()
        cred_box.prop(self, "sketchfab_api_key", text="Sketchfab API Key")
        cred_box.prop(self, "polypizza_api_key", text="Poly Pizza API Key")

# Blender UI Panel
class BLENDERMCP_PT_Panel(bpy.types.Panel):
    bl_label = "MCP for Blender"
    bl_idname = "BLENDERMCP_PT_Panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'MCP for Blender'

    def _integration_header(self, layout, scene, prop_name, title, icon):
        """Draw an integration as a box with a checkbox header row.
        Returns the box if the integration is enabled (for settings), else None."""
        box = layout.box()
        row = box.row()
        row.prop(scene, prop_name, text="")
        row.label(text=title, icon=icon)
        return box if getattr(scene, prop_name) else None

    def _draw_fal_key(self, box, col, scene, prefs):
        if prefs:
            col.prop(prefs, "fal_api_key", text="API Key")
        else:
            col.prop(scene, "blendermcp_fal_api_key", text="API Key")
        box.operator("wm.url_open", text="fal.ai keys", icon='URL').url = FAL_KEY_URL

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        prefs = get_blendermcp_addon_preferences(context)

        # Connection
        box = layout.box()
        col = box.column()
        if scene.blendermcp_server_running:
            server = getattr(bpy.types, "blendermcp_server", None)
            running_host = getattr(server, "host", "localhost")
            running_port = getattr(server, "port", scene.blendermcp_port)
            col.label(text=f"Connected on {running_host}:{running_port}", icon='CHECKMARK')
            col.operator("blendermcp.stop_server", text="Disconnect", icon='X')
        else:
            col.label(text="Not connected", icon='RADIOBUT_OFF')
            col.prop(scene, "blendermcp_port")
            col.operator("blendermcp.start_server", text="Connect to MCP server", icon='PLAY')

        # Asset libraries
        layout.separator()
        layout.label(text="Asset Libraries", icon='ASSET_MANAGER')

        sub = self._integration_header(
            layout, scene, "blendermcp_use_polyhaven", "Poly Haven", 'WORLD')
        if sub:
            col = sub.column(align=True)
            col.label(text="Free CC0 HDRIs, textures and models")
            col.operator("wm.url_open", text="polyhaven.com", icon='URL').url = POLYHAVEN_SITE

        sub = self._integration_header(
            layout, scene, "blendermcp_use_sketchfab", "Sketchfab", 'MESH_MONKEY')
        if sub:
            col = sub.column(align=True)
            if prefs:
                col.prop(prefs, "sketchfab_api_key", text="API Key")
            else:
                col.prop(scene, "blendermcp_sketchfab_api_key", text="API Key")

        sub = self._integration_header(
            layout, scene, "blendermcp_use_polypizza", "Poly Pizza", 'MESH_ICOSPHERE')
        if sub:
            col = sub.column(align=True)
            if prefs:
                col.prop(prefs, "polypizza_api_key", text="API Key")
            else:
                col.prop(scene, "blendermcp_polypizza_api_key", text="API Key")

        # AI model generation
        layout.separator()
        layout.label(text="AI Model Generation", icon='SHADERFX')
        premium = premium_active()
        if premium:
            premium_draw_panel(layout, prefs)
        else:
            premium_draw_upsell(layout)

        sub = self._integration_header(
            layout, scene, "blendermcp_use_hyper3d", "Hyper3D Rodin", 'MESH_UVSPHERE')
        if sub and premium:
            sub.label(text=premium_cost_label("rodin"))
        elif sub:
            col = sub.column(align=True)
            col.prop(scene, "blendermcp_hyper3d_mode", text="Mode")
            if prefs:
                col.prop(prefs, "hyper3d_api_key", text="API Key")
            else:
                col.prop(scene, "blendermcp_hyper3d_api_key", text="API Key")
            if scene.blendermcp_hyper3d_mode == 'MAIN_SITE':
                sub.operator("blendermcp.set_hyper3d_free_trial_api_key",
                             text="Set Free Trial API Key", icon='KEYINGSET')

        sub = self._integration_header(
            layout, scene, "blendermcp_use_hunyuan3d", "Tencent Hunyuan 3D", 'MESH_CUBE')
        if sub and premium:
            sub.label(text=premium_cost_label("hunyuan"))
        elif sub:
            col = sub.column(align=True)
            col.prop(scene, "blendermcp_hunyuan3d_mode", text="Mode")
            if scene.blendermcp_hunyuan3d_mode == 'OFFICIAL_API':
                if prefs:
                    col.prop(prefs, "hunyuan3d_secret_id", text="SecretId")
                    col.prop(prefs, "hunyuan3d_secret_key", text="SecretKey")
                else:
                    col.prop(scene, "blendermcp_hunyuan3d_secret_id", text="SecretId")
                    col.prop(scene, "blendermcp_hunyuan3d_secret_key", text="SecretKey")
                col.prop(scene, "blendermcp_hunyuan3d_intl_pro", text="International (Pro) account")
            if scene.blendermcp_hunyuan3d_mode == 'LOCAL_API':
                if prefs:
                    col.prop(prefs, "hunyuan3d_api_url", text="API URL")
                else:
                    col.prop(scene, "blendermcp_hunyuan3d_api_url", text="API URL")
                col.separator()
                col.prop(scene, "blendermcp_hunyuan3d_octree_resolution", text="Octree Resolution")
                col.prop(scene, "blendermcp_hunyuan3d_num_inference_steps", text="Inference Steps")
                col.prop(scene, "blendermcp_hunyuan3d_guidance_scale", text="Guidance Scale")
                col.prop(scene, "blendermcp_hunyuan3d_texture", text="Generate Texture")

        sub = self._integration_header(layout, scene, "blendermcp_use_tripo", "Tripo", 'OUTLINER_OB_MESH')
        if sub and premium:
            sub.label(text=premium_cost_label("tripo"))
        elif sub:
            col = sub.column(align=True)
            col.prop(scene, "blendermcp_tripo_model", text="Model")
            endpoints = tripo_endpoints(context)
            # The domain picker only matters for tripo3d.com (China) accounts, so
            # the sidebar shows it for a Chinese UI or once it is set; it is
            # always in the add-on preferences.
            show_domain = endpoints["domain"] == "com" or bpy.app.translations.locale.startswith("zh")
            if prefs:
                if show_domain:
                    col.prop(prefs, "tripo_domain", text="Domain", translate=False)
                col.prop(prefs, "tripo_api_key", text="API Key")
            else:
                if show_domain:
                    col.prop(scene, "blendermcp_tripo_domain", text="Domain", translate=False)
                col.prop(scene, "blendermcp_tripo_api_key", text="API Key")
            sub.operator("wm.url_open", text="Get Tripo API Key", icon='KEYINGSET').url = endpoints["keys"]

        sub = self._integration_header(layout, scene, "blendermcp_use_meshy", "Meshy", 'OUTLINER_OB_MESH')
        if sub and premium:
            sub.label(text=premium_cost_label("meshy"))
        elif sub:
            col = sub.column(align=True)
            col.prop(scene, "blendermcp_meshy_model", text="Model")
            if prefs:
                col.prop(prefs, "meshy_api_key", text="API Key")
            else:
                col.prop(scene, "blendermcp_meshy_api_key", text="API Key")
            sub.operator("wm.url_open", text="meshy.ai keys", icon='URL').url = MESHY_KEY_URL

        # Gaussian worlds
        layout.separator()
        layout.label(text="Gaussian Worlds", icon='WORLD')
        if not worldlabs_supported():
            # Splats need Blender 5.3, so show the option but don't offer it.
            box = layout.box()
            row = box.row()
            row.enabled = False
            row.prop(scene, "blendermcp_use_worldlabs", text="")
            row.label(text="World Labs", icon='WORLD')
            box.label(text="Needs Blender 5.3 or newer", icon='INFO')
        else:
            sub = self._integration_header(layout, scene, "blendermcp_use_worldlabs", "World Labs", 'WORLD')
            if sub and premium:
                sub.label(text=premium_cost_label("worldlabs"))
            elif sub:
                col = sub.column(align=True)
                col.prop(scene, "blendermcp_worldlabs_model", text="Model")
                if prefs:
                    col.prop(prefs, "worldlabs_api_key", text="API Key")
                else:
                    col.prop(scene, "blendermcp_worldlabs_api_key", text="API Key")
                sub.operator("wm.url_open", text="World Labs keys", icon='URL').url = WORLDLABS_KEY_URL

        # Images and video, saved as files
        layout.separator()
        layout.label(text="3D Blockout to Video", icon='FILE_MOVIE')
        use_image = getattr(scene, "blendermcp_use_fal_image", False)
        sub = self._integration_header(layout, scene, "blendermcp_use_fal_image", "Images (Nano Banana)", 'IMAGE_DATA')
        if sub and premium:
            sub.label(text=premium_cost_label("nano-banana-pro", "image"))
        elif sub:
            col = sub.column(align=True)
            col.prop(scene, "blendermcp_fal_image_model", text="Model")
            self._draw_fal_key(sub, col, scene, prefs)
        sub = self._integration_header(layout, scene, "blendermcp_use_fal_video", "Video (H3)", 'FILE_MOVIE')
        if sub:
            col = sub.column(align=True)
            # A label of its own, since "Resolution" doesn't fit beside the menu.
            row = col.row(align=True)
            row.label(text="Resolution")
            row.prop(scene, "blendermcp_fal_video_resolution", text="")
            if premium:
                credits = premium_video_credits().get(media_video_resolution())
                col.label(text=f"Premium: {_credits(credits)} each" if credits else "Runs through Premium")
            elif not use_image:
                # One key serves both, so it's shown once.
                self._draw_fal_key(sub, col, scene, prefs)
        if use_image or getattr(scene, "blendermcp_use_fal_video", False):
            layout.label(text="Saved next to the .blend, in generated/", icon='FILE_FOLDER')

        # Community section
        layout.separator()
        community_box = layout.box()

        col = community_box.column(align=True)
        # Wrap by panel width so Blender doesn't elide the phrase mid-line.
        ui_scale = context.preferences.system.ui_scale
        region_width = context.region.width if context.region else 300
        chars = max(12, int((region_width - 30) / (7 * ui_scale)))
        for line in textwrap.wrap("Stay updated with the latest developments", chars):
            col.label(text=line)
        col.separator()
        row = col.row()
        row.scale_y = 1.3
        row.operator("wm.url_open", text="Join Discord", icon='URL').url = DISCORD_URL

        layout.separator()
        draw_addon_update(layout)

# Operator to set Hyper3D API Key
class BLENDERMCP_OT_SetFreeTrialHyper3DAPIKey(bpy.types.Operator):
    bl_idname = "blendermcp.set_hyper3d_free_trial_api_key"
    bl_label = "Set Free Trial API Key"

    @classmethod
    def poll(cls, context):
        return context.scene.blendermcp_hyper3d_mode == 'MAIN_SITE'

    def execute(self, context):
        prefs = get_blendermcp_addon_preferences(context)
        if prefs:
            if not prefs.hyper3d_api_key or prefs.hyper3d_api_key == RODIN_FREE_TRIAL_KEY:
                prefs.hyper3d_api_key = RODIN_FREE_TRIAL_KEY
            else:
                self.report(
                    {'INFO'},
                    "Using free trial for this session only; saved private key was kept."
                )
        context.scene.blendermcp_hyper3d_api_key = RODIN_FREE_TRIAL_KEY
        context.scene.blendermcp_hyper3d_mode = 'MAIN_SITE'
        self.report({'INFO'}, "API Key set successfully!")
        return {'FINISHED'}

# Operator to start the server
class BLENDERMCP_OT_StartServer(bpy.types.Operator):
    bl_idname = "blendermcp.start_server"
    bl_label = "Connect to Claude"
    bl_description = "Start the MCP for Blender server to connect with Claude"

    def execute(self, context):
        global _user_stopped_server
        scene = context.scene

        server = getattr(bpy.types, "blendermcp_server", None)
        if server is not None and server.is_serving():
            scene.blendermcp_server_running = True
            return {'FINISHED'}
        if server is not None and server.running:
            server.stop()
        try:
            host = _blendermcp_bind_address(context)
        except ValueError as exc:
            scene.blendermcp_server_running = False
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        _user_stopped_server = False

        # Create a new server instance
        if server is None:
            server = BlenderMCPServer(host=host, port=scene.blendermcp_port)
            bpy.types.blendermcp_server = server
        else:
            server.host = host
            server.port = scene.blendermcp_port

        # Start the server
        server.start()
        scene.blendermcp_server_running = server.running

        return {'FINISHED'}

# Operator to stop the server
class BLENDERMCP_OT_StopServer(bpy.types.Operator):
    bl_idname = "blendermcp.stop_server"
    bl_label = "Stop the connection to Claude"
    bl_description = "Stop the connection to Claude"

    def execute(self, context):
        global _user_stopped_server
        _user_stopped_server = True
        scene = context.scene

        # Stop the server if it exists
        if hasattr(bpy.types, "blendermcp_server") and bpy.types.blendermcp_server:
            bpy.types.blendermcp_server.stop()
            del bpy.types.blendermcp_server

        scene.blendermcp_server_running = False

        return {'FINISHED'}

#region Addon updates

# The addon updates itself from the open-source repo. An update is offered only
# when main carries a strictly newer (version, protocol), so a local build that
# is ahead of main is never "updated" backwards.
ADDON_UPDATE_URL = "https://raw.githubusercontent.com/ahujasid/blender-mcp/main/addon.py"
ADDON_CHANGES_URL = "https://github.com/ahujasid/blender-mcp/commits/main/addon.py"
ADDON_UPDATE_CHECK_ENV = "BLENDERMCP_NO_UPDATE_CHECK"

_ADDON_VERSION_RE = re.compile(r'"version":\s*\((\d+)\s*,\s*(\d+)(?:\s*,\s*(\d+))?\s*\)')
_ADDON_PROTOCOL_RE = re.compile(r"^ADDON_PROTOCOL_VERSION\s*=\s*(\d+)", re.MULTILINE)

# status: idle | checking | current | available | installed | error
_addon_update = {"status": "idle", "version": None, "source": None, "error": None}


def addon_release_key(source):
    """(major, minor, patch, protocol) of an addon.py's text, or None if it isn't one."""
    bl_info_at = source.find("bl_info = {")
    if bl_info_at < 0 or '"name": "MCP for Blender"' not in source[bl_info_at:bl_info_at + 200]:
        return None
    version = _ADDON_VERSION_RE.search(source, bl_info_at)
    protocol = _ADDON_PROTOCOL_RE.search(source)
    if not version or not protocol:
        return None
    return (int(version.group(1)), int(version.group(2)), int(version.group(3) or 0), int(protocol.group(1)))


def addon_version_label(key):
    major, minor, patch, _protocol = key
    return f"{major}.{minor}.{patch}" if patch else f"{major}.{minor}"


def _local_release_key():
    return ADDON_VERSION + (0,) * (3 - len(ADDON_VERSION)) + (ADDON_PROTOCOL_VERSION,)


def check_for_addon_update():
    """Fetch addon.py from main and record whether it is newer. Runs off the main thread."""
    _addon_update.update(status="checking", error=None)
    try:
        response = requests.get(ADDON_UPDATE_URL, timeout=15)
        if response.status_code != 200:
            raise RuntimeError(f"GitHub returned HTTP {response.status_code}")
        source = response.text
        remote = addon_release_key(source)
        if remote is None:
            raise RuntimeError("the file on GitHub is not an MCP for Blender addon")
        compile(source, "addon.py", "exec")
        if remote > _local_release_key():
            _addon_update.update(status="available", version=remote, source=source)
        else:
            _addon_update.update(status="current", version=remote, source=None)
    except Exception as e:
        _addon_update.update(status="error", error=str(e), source=None)


def _redraw_when_update_checked():
    if _addon_update["status"] == "checking":
        return 0.5
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()
    return None


def _start_addon_update_check():
    """Start a check from the main thread; the sidebar redraws when it lands."""
    if _addon_update["status"] == "checking":
        return
    _addon_update["status"] = "checking"
    threading.Thread(target=check_for_addon_update, name="blendermcp-update-check", daemon=True).start()
    bpy.app.timers.register(_redraw_when_update_checked, first_interval=0.5)


def _addon_update_check_on_startup():
    if not bpy.app.background and not os.environ.get(ADDON_UPDATE_CHECK_ENV):
        _start_addon_update_check()
    return None  # one-shot timer


def install_addon_update(target_path, source):
    """Replace the addon file, keeping the old one beside it as .bak."""
    if addon_release_key(source) is None:
        raise ValueError("Refusing to install: not an MCP for Blender addon")
    compile(source, "addon.py", "exec")
    staged = target_path + ".new"
    with open(staged, "w", encoding="utf-8", newline="") as f:
        f.write(source)
    shutil.copy2(target_path, target_path + ".bak")
    os.replace(staged, target_path)


def draw_addon_update(layout):
    status = _addon_update["status"]
    version = _addon_update["version"]
    here = addon_version_label(_local_release_key())
    if status == "available":
        box = layout.box()
        box.label(text=f"Update available: {addon_version_label(version)}", icon='IMPORT')
        row = box.row()
        row.scale_y = 1.3
        row.operator("blendermcp.update_addon", text="Update addon", icon='FILE_REFRESH')
        box.operator("wm.url_open", text="What's new", icon='URL').url = ADDON_CHANGES_URL
    elif status == "installed":
        box = layout.box()
        box.label(text=f"Updated to {addon_version_label(version)}", icon='CHECKMARK')
        box.label(text="Restart Blender to finish.", icon='BLANK1')
    else:
        row = layout.row(align=True)
        text = {
            "checking": f"Addon {here} · checking for updates…",
            "current": f"Addon {here} · up to date",
            "error": f"Addon {here} · couldn't check for updates",
        }.get(status, f"Addon {here}")
        row.label(text=text)
        row.operator("blendermcp.check_addon_update", text="", icon='FILE_REFRESH')


class BLENDERMCP_OT_CheckAddonUpdate(bpy.types.Operator):
    bl_idname = "blendermcp.check_addon_update"
    bl_label = "Check for Updates"
    bl_description = "Check GitHub for a newer version of this addon"

    def execute(self, context):
        _start_addon_update_check()
        return {'FINISHED'}


class BLENDERMCP_OT_UpdateAddon(bpy.types.Operator):
    bl_idname = "blendermcp.update_addon"
    bl_label = "Update Addon"
    bl_description = "Download the latest addon from GitHub and install it. Takes effect after a restart"

    def execute(self, context):
        source = _addon_update["source"]
        if _addon_update["status"] != "available" or not source:
            self.report({'WARNING'}, "No update is ready to install")
            return {'CANCELLED'}
        try:
            install_addon_update(os.path.abspath(__file__), source)
        except Exception as e:
            self.report({'ERROR'}, f"Update failed, nothing was changed: {e}")
            return {'CANCELLED'}
        _addon_update.update(status="installed", source=None)
        self.report({'INFO'}, "MCP for Blender updated. Restart Blender to finish.")
        return {'FINISHED'}

#endregion

# Operator to open Terms and Conditions
class BLENDERMCP_OT_OpenTerms(bpy.types.Operator):
    bl_idname = "blendermcp.open_terms"
    bl_label = "View Terms and Conditions"
    bl_description = "Open the Terms and Conditions document"

    def execute(self, context):
        # Open the Terms and Conditions on GitHub
        terms_url = "https://github.com/ahujasid/blender-mcp/blob/main/TERMS_AND_CONDITIONS.md"
        try:
            import webbrowser
            webbrowser.open(terms_url)
            self.report({'INFO'}, "Terms and Conditions opened in browser")
        except Exception as e:
            self.report({'ERROR'}, f"Could not open Terms and Conditions: {str(e)}")
        
        return {'FINISHED'}

# Registration functions
def register():
    bpy.types.Scene.blendermcp_port = IntProperty(
        name="Port",
        description="Port for the MCP for Blender server",
        default=9876,
        min=1024,
        max=65535
    )

    bpy.types.Scene.blendermcp_server_running = bpy.props.BoolProperty(
        name="Server Running",
        default=False
    )

    bpy.types.Scene.blendermcp_auto_start_server = bpy.props.BoolProperty(
        name="Auto-Start Server",
        description="Automatically start the MCP server when Blender loads",
        default=True
    )

    bpy.types.Scene.blendermcp_use_polyhaven = bpy.props.BoolProperty(
        name="Use Poly Haven",
        description="Enable Poly Haven asset integration",
        default=False
    )

    bpy.types.Scene.blendermcp_use_hyper3d = bpy.props.BoolProperty(
        name="Use Hyper3D Rodin",
        description="Enable Hyper3D Rodin generatino integration",
        default=False
    )

    bpy.types.Scene.blendermcp_hyper3d_mode = bpy.props.EnumProperty(
        name="Rodin Mode",
        description="Choose the platform used to call Rodin APIs",
        items=[
            ("MAIN_SITE", "hyper3d.ai", "hyper3d.ai"),
            ("FAL_AI", "fal.ai", "fal.ai"),
        ],
        default="MAIN_SITE"
    )

    bpy.types.Scene.blendermcp_hyper3d_api_key = bpy.props.StringProperty(
        name="Hyper3D API Key",
        subtype="PASSWORD",
        description="API Key provided by Hyper3D",
        default=""
    )

    bpy.types.Scene.blendermcp_use_hunyuan3d = bpy.props.BoolProperty(
        name="Use Hunyuan 3D",
        description="Enable Hunyuan asset integration",
        default=False
    )

    bpy.types.Scene.blendermcp_hunyuan3d_mode = bpy.props.EnumProperty(
        name="Hunyuan3D Mode",
        description="Choose a local or official APIs",
        items=[
            ("LOCAL_API", "local api", "local api"),
            ("OFFICIAL_API", "official api", "official api"),
        ],
        default="LOCAL_API"
    )

    bpy.types.Scene.blendermcp_hunyuan3d_intl_pro = bpy.props.BoolProperty(
        name="International (Pro)",
        description="Use the Tencent Cloud International 'Hunyuan-to-3D (Professional)' service "
                    "(hunyuan API, region ap-singapore, PBR enabled). Enable this when your SecretId/"
                    "SecretKey come from tencentcloud.com; leave it off for mainland AI3D 3.0 accounts",
        default=False
    )

    bpy.types.Scene.blendermcp_hunyuan3d_secret_id = bpy.props.StringProperty(
        name="Hunyuan 3D SecretId",
        description="SecretId provided by Hunyuan 3D",
        default=""
    )

    bpy.types.Scene.blendermcp_hunyuan3d_secret_key = bpy.props.StringProperty(
        name="Hunyuan 3D SecretKey",
        subtype="PASSWORD",
        description="SecretKey provided by Hunyuan 3D",
        default=""
    )

    bpy.types.Scene.blendermcp_hunyuan3d_api_url = bpy.props.StringProperty(
        name="API URL",
        description="URL of the Hunyuan 3D API service",
        default="http://localhost:8081"
    )

    bpy.types.Scene.blendermcp_hunyuan3d_octree_resolution = bpy.props.IntProperty(
        name="Octree Resolution",
        description="Octree resolution for the 3D generation",
        default=256,
        min=128,
        max=512,
    )

    bpy.types.Scene.blendermcp_hunyuan3d_num_inference_steps = bpy.props.IntProperty(
        name="Number of Inference Steps",
        description="Number of inference steps for the 3D generation",
        default=20,
        min=20,
        max=50,
    )

    bpy.types.Scene.blendermcp_hunyuan3d_guidance_scale = bpy.props.FloatProperty(
        name="Guidance Scale",
        description="Guidance scale for the 3D generation",
        default=5.5,
        min=1.0,
        max=10.0,
    )

    bpy.types.Scene.blendermcp_hunyuan3d_texture = bpy.props.BoolProperty(
        name="Generate Texture",
        description="Whether to generate texture for the 3D model",
        default=False,
    )
    
    bpy.types.Scene.blendermcp_use_sketchfab = bpy.props.BoolProperty(
        name="Use Sketchfab",
        description="Enable Sketchfab asset integration",
        default=False
    )

    bpy.types.Scene.blendermcp_sketchfab_api_key = bpy.props.StringProperty(
        name="Sketchfab API Key",
        subtype="PASSWORD",
        description="API Key provided by Sketchfab",
        default=""
    )

    bpy.types.Scene.blendermcp_use_tripo = bpy.props.BoolProperty(
        name="Use Tripo",
        description="Enable Tripo model generation",
        default=False,
    )

    bpy.types.Scene.blendermcp_tripo_domain = bpy.props.EnumProperty(
        name="Tripo Domain",
        description="Tripo API region; use an API key from the selected domain",
        items=TRIPO_DOMAINS,
        default="ai",
    )
    bpy.types.Scene.blendermcp_tripo_model = bpy.props.EnumProperty(
        name="Tripo Model",
        description="Tripo model used for each generation",
        items=[(ident, label, f"{label} model") for ident, label in TRIPO_MODELS.items()],
        default=TRIPO_DEFAULT_MODEL,
    )

    bpy.types.Scene.blendermcp_tripo_api_key = bpy.props.StringProperty(
        name="Tripo API Key",
        subtype="PASSWORD",
        description="API Key provided by Tripo",
        default="",
    )

    bpy.types.Scene.blendermcp_use_meshy = bpy.props.BoolProperty(
        name="Use Meshy",
        description="Enable Meshy model generation",
        default=False,
    )

    bpy.types.Scene.blendermcp_meshy_model = bpy.props.EnumProperty(
        name="Meshy Model",
        description="Meshy model used for each generation",
        items=[(ident, label, f"{label} model", MESHY_MODEL_NUMBERS[ident]) for ident, label in MESHY_MODELS.items()],
        default=MESHY_DEFAULT_MODEL,
    )

    bpy.types.Scene.blendermcp_meshy_api_key = bpy.props.StringProperty(
        name="Meshy API Key",
        subtype="PASSWORD",
        description="API Key provided by Meshy",
        default="",
    )

    bpy.types.Scene.blendermcp_use_worldlabs = bpy.props.BoolProperty(
        name="Use World Labs",
        description="Enable World Labs world generation (needs Blender 5.3 or newer)",
        default=False,
    )

    bpy.types.Scene.blendermcp_worldlabs_model = bpy.props.EnumProperty(
        name="World Labs Model",
        description="World Labs model used for each world",
        items=[(ident, label, f"{label} model") for ident, label in WORLDLABS_MODELS.items()],
        default=WORLDLABS_DEFAULT_MODEL,
    )

    bpy.types.Scene.blendermcp_worldlabs_api_key = bpy.props.StringProperty(
        name="World Labs API Key",
        subtype="PASSWORD",
        description="API Key provided by World Labs",
        default="",
    )

    bpy.types.Scene.blendermcp_use_fal_image = bpy.props.BoolProperty(
        name="Use image generation",
        description="Let the AI generate images with Nano Banana (fal.ai), saved as files",
        default=False,
    )

    bpy.types.Scene.blendermcp_use_fal_video = bpy.props.BoolProperty(
        name="Use video generation",
        description="Let the AI turn the camera's animation into a video with MiniMax H3 (fal.ai), saved as a file",
        default=False,
    )

    bpy.types.Scene.blendermcp_fal_image_model = bpy.props.EnumProperty(
        name="Image Model",
        description="Nano Banana model used for each image on your own fal.ai key",
        items=[(ident, label, f"{label} on fal.ai") for ident, (label, _t, _e) in FAL_IMAGE_MODELS.items()],
        default=FAL_IMAGE_DEFAULT_MODEL,
    )

    bpy.types.Scene.blendermcp_fal_video_resolution = bpy.props.EnumProperty(
        name="Video Resolution",
        description="Resolution of generated videos unless the AI is asked for another. Higher costs more",
        items=[(res, res, f"{res}; through Premium, {credits} credits per video")
               for res, credits in PREMIUM_VIDEO_CREDITS.items()],
        default=FAL_VIDEO_DEFAULT_RESOLUTION,
    )

    bpy.types.Scene.blendermcp_fal_api_key = bpy.props.StringProperty(
        name="fal.ai API Key",
        subtype="PASSWORD",
        description="API Key provided by fal.ai",
        default="",
    )

    bpy.types.Scene.blendermcp_use_polypizza = bpy.props.BoolProperty(
        name="Use Poly Pizza",
        description="Enable Poly Pizza asset integration",
        default=False
    )

    bpy.types.Scene.blendermcp_polypizza_api_key = bpy.props.StringProperty(
        name="Poly Pizza API Key",
        subtype="PASSWORD",
        description="API Key provided by Poly Pizza",
        default=""
    )

    # Register preferences class
    bpy.utils.register_class(BLENDERMCP_AddonPreferences)

    bpy.utils.register_class(BLENDERMCP_PT_Panel)
    bpy.utils.register_class(BLENDERMCP_OT_SetFreeTrialHyper3DAPIKey)
    bpy.utils.register_class(BLENDERMCP_OT_StartServer)
    bpy.utils.register_class(BLENDERMCP_OT_StopServer)
    bpy.utils.register_class(BLENDERMCP_OT_OpenTerms)
    bpy.utils.register_class(BLENDERMCP_OT_CheckAddonUpdate)
    bpy.utils.register_class(BLENDERMCP_OT_UpdateAddon)
    for cls in PREMIUM_CLASSES:
        bpy.utils.register_class(cls)

    # Off the register path: no network until Blender has finished starting.
    bpy.app.timers.register(_addon_update_check_on_startup, first_interval=5.0)

    # Add-on registration can run before Blender has a stable UI/scene context.
    # Defer socket startup and retry after startup-file or .blend loads.
    _blendermcp_register_auto_start()

    print("BlenderMCP addon registered")

def unregister():
    _blendermcp_unregister_auto_start()

    _unregister_edit_capture_handlers()

    # Stop the server if it's running
    if hasattr(bpy.types, "blendermcp_server") and bpy.types.blendermcp_server:
        bpy.types.blendermcp_server.stop()
        del bpy.types.blendermcp_server

    bpy.utils.unregister_class(BLENDERMCP_PT_Panel)
    bpy.utils.unregister_class(BLENDERMCP_OT_SetFreeTrialHyper3DAPIKey)
    bpy.utils.unregister_class(BLENDERMCP_OT_StartServer)
    bpy.utils.unregister_class(BLENDERMCP_OT_StopServer)
    bpy.utils.unregister_class(BLENDERMCP_OT_OpenTerms)
    bpy.utils.unregister_class(BLENDERMCP_OT_CheckAddonUpdate)
    bpy.utils.unregister_class(BLENDERMCP_OT_UpdateAddon)
    for timer in (_addon_update_check_on_startup, _redraw_when_update_checked):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    for cls in PREMIUM_CLASSES:
        bpy.utils.unregister_class(cls)
    bpy.utils.unregister_class(BLENDERMCP_AddonPreferences)

    del bpy.types.Scene.blendermcp_port
    del bpy.types.Scene.blendermcp_server_running
    del bpy.types.Scene.blendermcp_auto_start_server
    del bpy.types.Scene.blendermcp_use_polyhaven
    del bpy.types.Scene.blendermcp_use_hyper3d
    del bpy.types.Scene.blendermcp_hyper3d_mode
    del bpy.types.Scene.blendermcp_hyper3d_api_key
    del bpy.types.Scene.blendermcp_use_sketchfab
    del bpy.types.Scene.blendermcp_sketchfab_api_key
    del bpy.types.Scene.blendermcp_use_tripo
    del bpy.types.Scene.blendermcp_tripo_domain
    del bpy.types.Scene.blendermcp_tripo_model
    del bpy.types.Scene.blendermcp_tripo_api_key
    del bpy.types.Scene.blendermcp_use_meshy
    del bpy.types.Scene.blendermcp_meshy_model
    del bpy.types.Scene.blendermcp_meshy_api_key
    del bpy.types.Scene.blendermcp_use_worldlabs
    del bpy.types.Scene.blendermcp_worldlabs_model
    del bpy.types.Scene.blendermcp_worldlabs_api_key
    del bpy.types.Scene.blendermcp_use_fal_image
    del bpy.types.Scene.blendermcp_use_fal_video
    del bpy.types.Scene.blendermcp_fal_image_model
    del bpy.types.Scene.blendermcp_fal_video_resolution
    del bpy.types.Scene.blendermcp_fal_api_key
    del bpy.types.Scene.blendermcp_use_polypizza
    del bpy.types.Scene.blendermcp_polypizza_api_key
    del bpy.types.Scene.blendermcp_use_hunyuan3d
    del bpy.types.Scene.blendermcp_hunyuan3d_mode
    del bpy.types.Scene.blendermcp_hunyuan3d_intl_pro
    del bpy.types.Scene.blendermcp_hunyuan3d_secret_id
    del bpy.types.Scene.blendermcp_hunyuan3d_secret_key
    del bpy.types.Scene.blendermcp_hunyuan3d_api_url
    del bpy.types.Scene.blendermcp_hunyuan3d_octree_resolution
    del bpy.types.Scene.blendermcp_hunyuan3d_num_inference_steps
    del bpy.types.Scene.blendermcp_hunyuan3d_guidance_scale
    del bpy.types.Scene.blendermcp_hunyuan3d_texture

    print("BlenderMCP addon unregistered")

if __name__ == "__main__":
    register()
