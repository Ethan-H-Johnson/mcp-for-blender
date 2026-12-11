"""Surface-modeling tools: pure geometry, argument checks, and addon/server wiring."""

from __future__ import annotations

import ast
import base64
from pathlib import Path

import pytest
from mcp.types import CallToolResult

from blender_mcp import bodywork, server
from blender_mcp.surface_math import (
    body_expand_mirror_x,
    body_falloff_weight,
    body_guide_frames,
    body_loft_rows,
    body_scale_plan,
    body_symmetry_pairs,
    body_zone_flags,
    prepare_compare_views,
    prepare_deform_lattice,
    prepare_edit_panel,
    prepare_inspect_parts,
    prepare_loft,
    prepare_normalize,
)
from conftest import ROOT_ADDON

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")


def test_surface_math_functions_in_the_addon_match_the_module():
    math_tree = ast.parse((ROOT / "src/blender_mcp/surface_math.py").read_text(encoding="utf-8"))
    addon_tree = ast.parse(ROOT_ADDON.read_text(encoding="utf-8"))
    math_funcs = {
        node.name: ast.dump(node, include_attributes=False)
        for node in math_tree.body
        if isinstance(node, ast.FunctionDef)
    }
    addon_funcs = {
        node.name: ast.dump(node, include_attributes=False)
        for node in addon_tree.body
        if isinstance(node, ast.FunctionDef)
    }
    missing = sorted(set(math_funcs) - set(addon_funcs))
    differ = sorted(name for name in math_funcs if math_funcs[name] != addon_funcs.get(name))
    assert not missing and not differ


def test_addon_does_not_call_removed_auto_smooth():
    text = ROOT_ADDON.read_text(encoding="utf-8")
    assert "use_auto_smooth" not in text
    assert "shade_auto_smooth" not in text


def test_scale_plan_turns_a_tiny_import_into_metres_and_grounds_it():
    plan = body_scale_plan((0.0, -0.02, 0.01), (0.044, 0.02, 0.02), "x", 4.4, None, 1.0, True, True)
    assert plan["ok"] is True
    assert plan["factor"] == pytest.approx(100.0)
    assert plan["after"]["dimensions"][0] == pytest.approx(4.4)
    assert plan["after"]["min"][2] == pytest.approx(0.0)
    assert plan["after"]["center"][0] == pytest.approx(0.0)
    assert plan["after"]["center"][1] == pytest.approx(0.0)


def test_scale_plan_rejects_a_zero_axis_and_conflicting_factors():
    zero = body_scale_plan((0, 0, 0), (0, 1, 1), "x", 4.0, None, 1.0, False, False)
    assert zero["ok"] is False and "zero" in zero["error"]
    both = prepare_normalize(None, 4.0, "x", 2.0, True, False, False)
    assert both[0] is None and "not both" in both[1]
    missing = prepare_normalize(None, None, "longest", None, True, False, False)
    assert missing[0] is None
    longest = body_scale_plan((0, 0, 0), (1, 5, 2), "longest", 10.0, None, 1.0, False, False)
    assert longest["axis"] == "y" and longest["factor"] == pytest.approx(2.0)


def test_falloff_is_one_at_the_selection_and_zero_at_the_radius():
    for mode in ("SMOOTH", "SPHERE", "ROOT", "INVERSE_SQUARE", "LINEAR", "SHARP", "CONSTANT"):
        assert body_falloff_weight(0.0, 1.0, mode) == pytest.approx(1.0)
        assert body_falloff_weight(1.0, 1.0, mode) == pytest.approx(0.0)
        assert body_falloff_weight(2.0, 1.0, mode) == pytest.approx(0.0)
    assert body_falloff_weight(0.0, 1.0, "SMOOTH") > body_falloff_weight(0.5, 1.0, "SMOOTH") > 0
    with pytest.raises(ValueError):
        body_falloff_weight(0.2, 1.0, "GAUSS")


def test_zones_use_blender_forward_and_can_be_retargeted():
    front_right = body_zone_flags((0.4, -1.0, 0.8), (0.0, 0.0, 0.5), "-Y")
    assert front_right["flags"] == ["front", "right", "top"]
    rear_left = body_zone_flags((-0.4, 1.0, 0.1), (0.0, 0.0, 0.5), "-Y")
    assert rear_left["flags"] == ["rear", "left", "bottom"]
    along_x = body_zone_flags((2.0, 0.2, 0.0), (0.0, 0.0, 0.0), "+X")
    assert "front" in along_x["flags"] and "right" in along_x["flags"]


def test_symmetry_pairs_and_mirror_expansion():
    records = [
        {"name": "Wheel.R", "centroid": (0.8, 0.0, 0.3), "dimensions": (0.3, 0.3, 0.3)},
        {"name": "Wheel.L", "centroid": (-0.8, 0.0, 0.3), "dimensions": (0.3, 0.3, 0.3)},
        {"name": "Hood", "centroid": (0.0, -1.0, 0.8), "dimensions": (1.0, 0.8, 0.1)},
        {"name": "Antenna", "centroid": (0.2, -0.4, 1.2), "dimensions": (0.02, 0.02, 0.4)},
    ]
    pairs = body_symmetry_pairs(records, "x", 0.0, 0.05)
    assert pairs["pairs"] == [{"positive": "Wheel.R", "negative": "Wheel.L", "distance": pytest.approx(0.0)}]
    assert pairs["on_plane"] == ["Hood"]
    assert pairs["unpaired"] == ["Antenna"]
    low, high = body_expand_mirror_x((0.4, -1, 0), (1.2, 1, 1), 0.0)
    assert low[0] == pytest.approx(-1.2) and high[0] == pytest.approx(1.2)
    assert low[1:] == (-1, 0) and high[1:] == (1, 1)


def test_world_loft_and_guide_sweep_share_a_vertex_count():
    circle = [[1, 0, 0], [0, 1, 0], [-1, 0, 0], [0, -1, 0]]
    loft, error = body_loft_rows(
        [{"points": circle, "closed": True}, {"points": [[p[0], p[1], 2] for p in circle], "closed": True}],
        None, 0, None, "world",
    )
    assert error is None and loft["closed"] is True
    assert len(loft["rows"]) == 2 and len(loft["rows"][0]) == len(loft["rows"][1]) == 4
    sweep, error = body_loft_rows(
        [{"points": [[0.2, 0.05], [0.2, -0.05], [-0.2, -0.05], [-0.2, 0.05]], "closed": True}],
        [[0, 0, 0.4], [0, -0.5, 0.5], [0, -1.0, 0.7]],
        8, 8, "section",
    )
    assert error is None
    assert len(sweep["rows"]) == 8
    assert len({len(row) for row in sweep["rows"]}) == 1

    def _centroid(row):
        count = float(len(row))
        return tuple(sum(point[axis] for point in row) / count for axis in range(3))

    start = _centroid(sweep["rows"][0])
    end = _centroid(sweep["rows"][-1])
    assert start[1] == pytest.approx(0.0, abs=0.05)
    assert end[1] < start[1] - 0.5
    frames, frame_error = body_guide_frames([[0, 0, 0], [0, 1, 0]])
    assert frame_error is None and len(frames) == 2


def test_prepare_rejects_bad_bodywork_arguments():
    assert prepare_deform_lattice(
        ["Fender"], [1, 4, 4], None, "KEY_BSPLINE", True, 0.0, False, None, None, None, False, 1.0, None,
    )[1]
    assert "KEY_BSPLINE" in (prepare_deform_lattice(
        ["Fender"], [4, 4, 4], [{"uvw": [0, 0, 0], "offset": [0.01, 0, 0]}],
        "KEY_NOISE", True, None, False, None, None, None, False, 1.0, None,
    )[1] or "")
    params, error = prepare_edit_panel(
        "Hood", {"box": {"min": [0, 0, 0], "max": [1, 1, 1]}}, "translate", [0.0, 0.0, 0.02],
        "SMOOTH", None, None, True, 0.0, None, 0.0, "NEAREST_SURFACEPOINT",
        True, 0, False, False, False, 2, True,
    )
    assert error is None and params["subsurf_levels"] == 2 and params["weighted_normal"] is True
    assert prepare_edit_panel(
        "Hood", {"box": {"min": [0, 0, 0], "max": [1, 1, 1]}}, "inset", 3.0,
        "SMOOTH", None, None, False, 0.0, None, 0.0, "NEAREST_SURFACEPOINT",
        False, 0, False, False, False, 2, True,
    )[1]
    assert prepare_loft("Wing", [[[0, 0, 0]]], None, 0, None, None, False, 1, 0, 0, 2, True, True, False)[1]
    assert prepare_compare_views("hero", None, "clay", 768, "http://example.com/a.png", True)[1]
    assert prepare_compare_views("side", None, "clay", 768, "/tmp/ref.png", True)[0]["preset"] == "side"
    matched, match_error = prepare_compare_views(
        "front", None, "clay", 512, "/tmp/ref.png", True,
        ref_crop=[0.1, 0.2, 0.6, 0.9], target_bbox=[[0, -1, 0], [1, 0, 0.4]],
        azimuth_deg=20, elevation_deg=8, lens_mm=35, projection="PERSP", depth=True,
    )
    assert match_error is None
    assert matched["ref_crop"]["mode"] == "normalized"
    assert matched["projection"] == "PERSP"
    assert matched["azimuth_deg"] == 20
    assert prepare_compare_views("all", None, "clay", 512, None, True, depth=True)[1]
    assert prepare_inspect_parts(None, "custom", "-Y", None, None, "x", None, "center", 10)[1]


def _addon_args(name: str) -> set[str]:
    tree = ast.parse(ROOT_ADDON.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            found.append({arg.arg for arg in node.args.args} - {"self"})
    assert len(found) == 1
    return found[0]


def test_handlers_send_only_arguments_the_addon_accepts(monkeypatch):
    sent = {}

    def fake_send(_connect, command, params):
        sent["command"] = command
        sent["params"] = params
        if command == "compare_views":
            return {"ok": True, "preset": params["preset"], "views": [
                {"preset": "side", "png_base64": PNG, "camera": {"projection": "ORTHO"}},
            ]}
        return {"ok": True, "echo": command}

    monkeypatch.setattr(bodywork, "_send", fake_send)
    handlers = bodywork.register_bodywork_tools.handlers
    text = handlers["normalize_scene"](None, target_length_m=4.4, axis="longest", ground=True, center_xy=True)
    assert sent["command"] == "normalize_scene"
    assert set(sent["params"]) <= _addon_args("normalize_scene")
    assert "scale factor" not in text and '"ok": true' in text

    handlers["deform_lattice"](None, objects=["Fender.R", "Fender.L"], symmetry=True)
    assert sent["command"] == "deform_lattice"
    assert sent["params"]["interpolation"] == "KEY_BSPLINE"
    assert sent["params"]["resolution"] == [4, 4, 4]
    assert set(sent["params"]) <= _addon_args("deform_lattice")

    handlers["edit_panel"](
        None, obj="Bumper", select={"normal": {"direction": [0, -1, 0], "min_dot": 0.2}},
        transform="extrude", value=0.015, smooth=True,
    )
    assert sent["params"]["subsurf_levels"] == 2
    assert set(sent["params"]) <= _addon_args("edit_panel")
    assert "smooth" not in sent["params"]

    circle = [[0.2, 0.05, 0], [0.2, -0.05, 0], [-0.2, -0.05, 0], [-0.2, 0.05, 0]]
    handlers["loft_profile"](None, profiles=[circle, [[p[0], p[1], 0.4] for p in circle]], mirror_x=True)
    assert sent["command"] == "loft_profile"
    assert set(sent["params"]) <= _addon_args("loft_profile")

    result = handlers["compare_views"](None, preset="all", shading="solid_wire")
    assert isinstance(result, CallToolResult)
    assert any(getattr(block, "type", None) == "image" for block in result.content)
    assert sent["command"] == "compare_views"
    assert set(sent["params"]) <= _addon_args("compare_views")

    sent.clear()
    rejected = handlers["compare_views"](None, reference_image="https://example.com/car.png")
    assert rejected.isError and not sent
    bad = handlers["normalize_scene"](None, target_length_m=1.0, scale_factor=2.0)
    assert '"ok": false' in bad and not sent


def test_bodywork_commands_are_registered_on_the_addon():
    text = ROOT_ADDON.read_text(encoding="utf-8")
    for command in (
        "normalize_scene", "inspect_parts", "deform_lattice", "edit_panel", "loft_profile", "compare_views",
    ):
        assert f'"{command}"' in text
    assert "ADDON_PROTOCOL_VERSION = 22" in text
