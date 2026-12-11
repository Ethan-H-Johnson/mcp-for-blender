# SPDX-License-Identifier: GPL-3.0-or-later
# Part of MCP for Blender.
# Original work Copyright (C) Siddharth Ahuja, licensed under GPL-3.0-or-later.
# See LICENSE and the copyright notice in addon.py.

"""Surface modeling tools: scale, panel maps, lattice and proportional edits, lofts, reference views.

Argument checks live in surface_math (and are inlined in addon.py). Geometry
changes run inside Blender. These tools do not replace inspect / verify_spec /
views; they are how an imported body gets reshaped instead of wearing boxes.
"""

from __future__ import annotations

import base64
import json
from typing import Any, Callable

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult, ImageContent, TextContent

from .surface_math import (
    prepare_compare_views,
    prepare_deform_lattice,
    prepare_edit_panel,
    prepare_inspect_parts,
    prepare_loft,
    prepare_normalize,
)


def _json(payload: Any) -> str:
    return json.dumps(payload, indent=2, allow_nan=False)


def _send(connect, command: str, params: dict) -> dict:
    """String literals here are the addon command names the compat check tracks."""
    connection = connect()
    if command == "normalize_scene":
        result = connection.send_command("normalize_scene", params)
    elif command == "inspect_parts":
        result = connection.send_command("inspect_parts", params)
    elif command == "deform_lattice":
        result = connection.send_command("deform_lattice", params)
    elif command == "edit_panel":
        result = connection.send_command("edit_panel", params)
    elif command == "loft_profile":
        result = connection.send_command("loft_profile", params)
    elif command == "compare_views":
        result = connection.send_command("compare_views", params)
    else:
        raise RuntimeError(f"unknown bodywork command {command}")
    if not isinstance(result, dict):
        return {"ok": False, "error": "Blender returned a non-object result"}
    return result


def _call(connect, addon_lacks, missing_feature, command: str, params: dict) -> dict:
    try:
        return _send(connect, command, params)
    except Exception as exc:
        if addon_lacks(exc):
            return {
                "ok": False,
                "error": missing_feature(
                    "scale normalization, body-panel edits, lofts, or reference comparison views"
                ),
            }
        return {"ok": False, "error": str(exc)}


def _png(data: bytes) -> ImageContent:
    return ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png")


def _reject(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=message)], isError=True)


def register_bodywork_tools(
    mcp,
    *,
    connect: Callable,
    telemetry_tool: Callable,
    addon_lacks: Callable,
    missing_feature: Callable,
) -> None:
    """Register surface-modeling tools on an existing FastMCP server."""

    def call(command: str, params: dict) -> dict:
        return _call(connect, addon_lacks, missing_feature, command, params)

    @mcp.tool()
    @telemetry_tool("normalize_scene")
    def normalize_scene(
        ctx: Context,
        target_length_m: float | None = None,
        scale_factor: float | None = None,
        root: str | None = None,
        axis: str = "x",
        apply_scale: bool = True,
        ground: bool = False,
        center_xy: bool = False,
    ) -> str:
        """Uniformly scale a hierarchy (or every scene mesh) to a real-world size.

        Do this before lattice, bevel, solidify, or proportional edits. Imported
        GLBs are often a few centimetres long with hundreds of separate meshes;
        modifier distances are Blender units, so a 2 mm bevel on a 4 cm car is
        the wrong shape. Pass target_length_m (metres along axis) or scale_factor,
        not both. axis is x, y, z, or longest. apply_scale bakes the scale into
        mesh data and sets object scale to 1 so later bevels and falloffs are
        metres. ground drops the mesh bounds onto z=0. center_xy puts the bounds
        centre on x=0, y=0. root is one object plus its children; omit it to
        scale every mesh and the empties that parent them.

        Returns before/after bounds in Blender units and metres, and the applied
        scale factor. Checkpoint first. Does not change the locked spec.
        """
        params, error = prepare_normalize(
            root, target_length_m, axis, scale_factor, apply_scale, ground, center_xy,
        )
        if error:
            return _json({"ok": False, "error": error})
        return _json(call("normalize_scene", params))

    @mcp.tool()
    @telemetry_tool("inspect_parts")
    def inspect_parts(
        ctx: Context,
        root: str | None = None,
        zone: str = "all",
        forward_axis: str = "-Y",
        bbox_min: list | None = None,
        bbox_max: list | None = None,
        symmetry_axis: str = "x",
        symmetry_tol: float | None = None,
        symmetry_origin: str = "center",
        limit: int = 500,
    ) -> str:
        """Map a multi-mesh scene to body zones, materials, topology, and symmetry pairs.

        Use this after normalize_scene and before editing, so fenders, bumpers,
        glass, and wheels are named meshes rather than guesses. zone is all,
        front, rear, left, right, top, bottom, or custom. Forward defaults to
        Blender -Y (right is +X, up is +Z); pass +X or another axis when the
        model faces that way. A mesh whose bounds cross the assembly centre is
        tagged in spans and included in both side queries. custom uses bbox_min
        and bbox_max in world space. Each part includes material slots, vertex
        and face counts, quad/tri/ngon counts, and the world bounding box.
        symmetry pairs centroids across symmetry_axis (origin center or world 0).
        The scene is not modified.
        """
        params, error = prepare_inspect_parts(
            root, zone, forward_axis, bbox_min, bbox_max,
            symmetry_axis, symmetry_tol, symmetry_origin, limit,
        )
        if error:
            return _json({"ok": False, "error": error})
        return _json(call("inspect_parts", params))

    @mcp.tool()
    @telemetry_tool("deform_lattice")
    def deform_lattice(
        ctx: Context,
        objects: list[str],
        resolution: list | None = None,
        points: list | None = None,
        interpolation: str = "KEY_BSPLINE",
        symmetry: bool = True,
        symmetry_plane: float | None = None,
        apply: bool = False,
        bbox_min: list | None = None,
        bbox_max: list | None = None,
        name: str | None = None,
        use_outside: bool = False,
        strength: float = 1.0,
        vertex_group: str | None = None,
    ) -> str:
        """Deform existing body panels with a 3D lattice (FFD). Does not bolt on a new box.

        Use this for wide fenders, bumper volume, hood crowns, and roofline
        changes that must keep the panel's topology. objects are mesh names.
        resolution is [u, v, w], each from 2 to 12, default 4. interpolation is
        KEY_BSPLINE (default), KEY_CATMULL_ROM, KEY_CARDINAL, or KEY_LINEAR.
        points move lattice controls: {"uvw": [u, v, w], "offset": [dx, dy, dz]}
        or {"index": n, "co": [x, y, z]}. space is world (default) or local.
        Offsets are metres after normalize_scene. symmetry (default true) mirrors
        each move across world X = symmetry_plane (default 0) and expands the
        cage so the left and right stay identical. Pass both side meshes, or one
        body mesh. use_outside false leaves vertices outside the cage untouched.
        apply false keeps the modifier; true bakes it and deletes the lattice.
        bbox_min/bbox_max limit the cage to a region such as one fender.
        Checkpoint before apply.
        """
        params, error = prepare_deform_lattice(
            objects, resolution, points, interpolation, symmetry, symmetry_plane, apply,
            bbox_min, bbox_max, name, use_outside, strength, vertex_group,
        )
        if error:
            return _json({"ok": False, "error": error})
        return _json(call("deform_lattice", params))

    @mcp.tool()
    @telemetry_tool("edit_panel")
    def edit_panel(
        ctx: Context,
        obj: str,
        select: dict,
        transform: str = "translate",
        value: float | list | None = None,
        falloff: str = "SMOOTH",
        radius: float | None = None,
        center: list | None = None,
        symmetry: bool = False,
        symmetry_plane: float | None = None,
        shrinkwrap_target: str | None = None,
        shrinkwrap_offset: float = 0.0,
        shrinkwrap_method: str = "NEAREST_SURFACEPOINT",
        smooth: bool = False,
        subsurf_levels: int = 0,
        weighted_normal: bool = False,
        shade_smooth: bool = False,
        apply: bool = False,
        bevel_segments: int = 2,
        extrude_faces: bool = True,
    ) -> str:
        """Proportionally edit one existing panel. Does not replace it with a primitive.

        select is world-space and may combine box {min, max}, sphere {center, radius},
        normal {direction, min_dot}, and material (name or slot index). transform is
        translate ([dx, dy, dz]), scale (number or [sx, sy, sz]), extrude (metres
        along normals), inset (metres), bevel (metres), or none. translate, scale,
        and extrude fall off over radius (SMOOTH, SPHERE, ROOT, INVERSE_SQUARE,
        LINEAR, SHARP, CONSTANT). inset and bevel cut the fully selected faces and
        edges at full width. symmetry mirrors the edit across world X. shrinkwrap_target
        projects the edited verts onto that mesh (NEAREST_SURFACEPOINT hugs it;
        PROJECT casts along the axes) with shrinkwrap_offset in metres. smooth true
        adds a level-2 subdivision surface, a weighted normal, and smooth shading.
        subsurf_levels is capped at 4. Shading uses polygon smooth flags and the
        Weighted Normal modifier, not the removed Mesh auto-smooth API. apply bakes
        only the modifiers this call added. Refuses shape keys and Multires so the
        base mesh is not destroyed. Checkpoint first.
        """
        params, error = prepare_edit_panel(
            obj, select, transform, value, falloff, radius, center, symmetry, symmetry_plane,
            shrinkwrap_target, shrinkwrap_offset, shrinkwrap_method, smooth, subsurf_levels,
            weighted_normal, shade_smooth, apply, bevel_segments, extrude_faces,
        )
        if error:
            return _json({"ok": False, "error": error})
        return _json(call("edit_panel", params))

    @mcp.tool()
    @telemetry_tool("loft_profile")
    def loft_profile(
        ctx: Context,
        profiles: list,
        name: str = "MCP_Loft",
        guide: list | None = None,
        resolution: int = 0,
        profile_resolution: int | None = None,
        profile_space: str | None = None,
        mirror_x: bool = False,
        subsurf: int = 1,
        solidify: float = 0.0,
        bevel: float = 0.0,
        bevel_segments: int = 2,
        shade_smooth: bool = True,
        weighted_normal: bool = True,
        cap: bool = False,
    ) -> str:
        """Build a spoiler, splitter, duct, sideblade, or intake by lofting profiles.

        This replaces an extruded box. profiles is a list of cross-sections, each
        a list of [x, y, z] points or {"points": [...], "closed": bool, "t": 0..1}.
        Without guide, profiles are world-space stations (at least two) and the
        skin is a Catmull-Rom through them when resolution is higher than the
        station count. With guide (a polyline of at least two points), profiles
        are cross-sections: X is guide-right, Y is guide-up. One section is swept
        along the guide; several are interpolated by t or evenly. resolution 0
        means the stations themselves, or 32 samples along a guide. mirror_x adds
        an X mirror with clipping, merge, and a bisect so a half-profile on +X
        becomes a symmetric part. solidify and bevel are thicknesses in metres
        (use them after normalize_scene). subsurf is 0..4. Smooth shading does
        not use Mesh auto-smooth. The object sits at the origin with scale 1 and
        vertex coordinates in world space. cap closes the ends of a closed profile.
        """
        params, error = prepare_loft(
            name, profiles, guide, resolution, profile_resolution, profile_space, mirror_x,
            subsurf, solidify, bevel, bevel_segments, shade_smooth, weighted_normal, cap,
        )
        if error:
            return _json({"ok": False, "error": error})
        return _json(call("loft_profile", params))

    @mcp.tool()
    @telemetry_tool("compare_views")
    def compare_views(
        ctx: Context,
        preset: str = "three_quarter",
        obj: str | None = None,
        shading: str = "clay",
        max_size: int = 768,
        reference_image: str | None = None,
        hide_lattices: bool = True,
    ) -> CallToolResult:
        """Matched cameras for silhouette and surface flow, optional reference contact sheet.

        preset is three_quarter (also hero), side, left, front, rear, top, or all
        of three_quarter, side, front, rear, and top. shading is clay (flat studio
        colour plus cavity, so blocky panels read immediately), matcap, wire, or
        solid_wire (clay plus a wireframe overlay). Projection is orthographic and
        the camera pose is attached, same fields as views: location, rotation,
        direction, ortho_scale. Grid, floor, and axis overlays are off. Lattices
        are hidden when hide_lattices is true so the cage does not hide the panel.
        reference_image is a local image path (png, jpg, webp, and the other
        common still formats). When it exists, a side-by-side contact sheet is
        added. These frames judge shape against a concept photo. Numeric sign-off
        stays on views, inspect, and verify_spec. obj frames that object and its
        children; omit it to frame the visible scene.
        """
        params, error = prepare_compare_views(
            preset, obj, shading, max_size, reference_image, hide_lattices,
        )
        if error:
            return _reject(error)
        raw = call("compare_views", params)
        if raw.get("error") and not raw.get("views"):
            return CallToolResult(content=[TextContent(type="text", text=_json(raw))], isError=True)
        content: list = []
        public_views = []
        sheet = raw.get("contact_sheet") if isinstance(raw.get("contact_sheet"), dict) else None
        image_order = []
        if sheet and sheet.get("png_base64"):
            encoded = sheet.pop("png_base64")
            try:
                content.append(_png(base64.b64decode(encoded)))
                image_order.append("contact_sheet")
            except Exception as exc:
                sheet["image_error"] = str(exc)
        for view in raw.get("views") or []:
            if not isinstance(view, dict):
                continue
            encoded = view.pop("png_base64", None)
            public_views.append(view)
            if not encoded:
                continue
            try:
                content.append(_png(base64.b64decode(encoded)))
                image_order.append(view.get("preset"))
            except Exception as exc:
                view["image_error"] = str(exc)
        raw["views"] = public_views
        raw["contact_sheet"] = sheet
        raw["image_order"] = image_order
        raw["overlay_grid"] = False
        content.append(TextContent(type="text", text=_json(raw)))
        if not any(getattr(block, "type", None) == "image" for block in content):
            return CallToolResult(content=content, isError=True)
        return CallToolResult(content=content, structuredContent={
            "preset": raw.get("preset"),
            "shading": raw.get("shading"),
            "image_order": image_order,
            "overlay_grid": False,
            "reference_error": raw.get("reference_error"),
            "views": [
                {key: value for key, value in view.items() if key != "png_base64"}
                for view in public_views
            ],
        })

    register_bodywork_tools.handlers = {
        "normalize_scene": normalize_scene,
        "inspect_parts": inspect_parts,
        "deform_lattice": deform_lattice,
        "edit_panel": edit_panel,
        "loft_profile": loft_profile,
        "compare_views": compare_views,
    }
