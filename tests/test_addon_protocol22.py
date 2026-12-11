"""Protocol 22 keeps the Blender 5.3 camera call and checkpoint visibility."""

from __future__ import annotations

import ast

from conftest import ROOT_ADDON


def _function(name: str) -> ast.FunctionDef:
    tree = ast.parse(ROOT_ADDON.read_text(encoding="utf-8"))
    found = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name]
    assert len(found) == 1
    return found[0]


def test_views_call_calc_matrix_camera_on_the_object():
    text = ROOT_ADDON.read_text(encoding="utf-8")
    assert "camera_data.calc_matrix_camera" not in text
    assert "def _geom_window_matrix(" in text
    window = ast.get_source_segment(text, _function("_geom_window_matrix"))
    assert "for owner in (camera, data)" in window
    assert "Blender 5.0" in window


def test_checkpoint_stores_visibility_before_hiding_the_duplicate():
    text = ROOT_ADDON.read_text(encoding="utf-8")
    duplicate = ast.get_source_segment(text, _function("_geom_duplicate"))
    assert duplicate.index('dup["mcp_hide_viewport"]') < duplicate.index("dup.hide_viewport = True")
    assert "mcp_hide_render" in duplicate and "mcp_hide_get" in duplicate
    restore = ast.get_source_segment(text, _function("_geom_restore_inplace"))
    assert "_geom_apply_visibility" in restore
    assert "hide_viewport" not in restore.split("_geom_apply_visibility", 1)[-1]
