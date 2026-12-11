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
        result = _send(connect, command, params)
    except Exception as exc:
        if addon_lacks(exc):
            return {
                "ok": False,
                "error": missing_feature(
                    "scale normalization, body-panel edits, lofts, or reference comparison views"
                ),
            }
        return {"ok": False, "error": str(exc)}
    created = result.get("zone_new_objects") if isinstance(result, dict) else None
    if isinstance(created, list):
        from .verification import note_zone_mutation

        note_zone_mutation(created=[item for item in created if isinstance(item, str)])
    return result


def _png(data: bytes) -> ImageContent:
    return ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png")


def _reject(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=message)], isError=True)


def _reference_rgb(path: str, crop: dict | None):
    """RGB image in top-left coordinates, cropped the same way the contact sheet is."""
    from PIL import Image

    image = Image.open(path).convert("RGB")
    if not crop:
        return image
    width, height = image.size
    if crop.get("mode") == "pixels":
        x0 = int(crop["x"])
        y0 = int(crop["y"])
        x1 = x0 + int(crop["w"])
        y1 = y0 + int(crop["h"])
    else:
        x0 = int(float(crop["x0"]) * width)
        y0 = int(float(crop["y0"]) * height)
        x1 = int(float(crop["x1"]) * width)
        y1 = int(float(crop["y1"]) * height)
    return image.crop((max(0, x0), max(0, y0), max(x0 + 1, x1), max(y0 + 1, y1)))


def _depth_anchor_mask(crop: dict | None, width: int, height: int) -> list[bool] | None:
    """Normalized top-left crop on the depth image. None uses every valid hit."""
    if not crop or crop.get("mode") == "pixels" or width < 1 or height < 1:
        return None
    try:
        x0 = int(float(crop["x0"]) * width)
        y0 = int(float(crop["y0"]) * height)
        x1 = int(float(crop["x1"]) * width)
        y1 = int(float(crop["y1"]) * height)
    except (KeyError, TypeError, ValueError):
        return None
    mask = [False] * (width * height)
    for y in range(max(0, y0), min(height, max(y0 + 1, y1))):
        row = height - 1 - y
        for x in range(max(0, x0), min(width, max(x0 + 1, x1))):
            mask[row * width + x] = True
    return mask


def _apply_depth_reports(raw: dict) -> bytes | None:
    """Summarize Blender Z-depth and, when installed, align a reference depth map.

    The float buffer is removed so the tool result stays small. Returns one
    heatmap PNG when the reference model ran.
    """
    from .depth import compare_depth, decode_depth_f32, depth_status, z_depth_summary

    heatmap = None
    ref_rgb = None
    path = raw.get("reference_image") if isinstance(raw.get("reference_image"), str) else None
    status = depth_status()
    if path and status.get("available"):
        try:
            ref_rgb = _reference_rgb(path, raw.get("ref_crop") if isinstance(raw.get("ref_crop"), dict) else None)
        except Exception as exc:
            raw["depth_reference_error"] = str(exc)
    for view in raw.get("views") or []:
        if not isinstance(view, dict):
            continue
        depth = view.pop("depth", None)
        if not isinstance(depth, dict):
            continue
        values = decode_depth_f32(
            str(depth.get("f32_b64") or ""),
            int(depth.get("width") or 0),
            int(depth.get("height") or 0),
        )
        if not values:
            view["z_depth"] = {"hits": 0, "error": "depth buffer was empty"}
            continue
        if ref_rgb is not None:
            anchor = _depth_anchor_mask(
                raw.get("anchor_crop") if isinstance(raw.get("anchor_crop"), dict) else None,
                int(depth["width"]),
                int(depth["height"]),
            )
            report = compare_depth(
                ref_rgb, values, int(depth["width"]), int(depth["height"]), anchor=anchor,
            )
            png = report.pop("heatmap_png", None)
            view["depth_delta"] = report
            if png and heatmap is None:
                heatmap = png
        else:
            summary = z_depth_summary(values, miss=float(depth.get("miss", -1.0)))
            summary["width"] = depth.get("width")
            summary["height"] = depth.get("height")
            summary["unit"] = depth.get("unit") or "camera_distance"
            view["z_depth"] = summary
            if not status.get("available"):
                view["depth_message"] = status.get("message")
    return heatmap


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
        verbose: bool = False,
    ) -> str:
        """Uniformly scale a hierarchy (or every scene mesh) to a real-world size.

        Do this before lattice, bevel, solidify, or proportional edits. Imported
        GLBs are often a few centimetres long with hundreds of separate meshes;
        modifier distances are Blender units, so a 2 mm bevel on a 4 cm car is
        the wrong shape. Pass target_length_m (metres along axis) or scale_factor,
        not both. axis is x, y, z, or longest. apply_scale bakes the scale into
        mesh data and sets object scale to 1 so later bevels and falloffs are
        metres. ground drops the mesh bounds onto z=0. center_xy puts the bounds
        centre on x=0, y=0.         root is one object plus its children; omit it to
        scale every mesh and the empties that parent them. verbose includes
        object-name samples beyond the short summary. The default summary
        reports counts, bounds, and the scale factor.

        Returns before/after bounds in Blender units and metres, and the applied
        scale factor. Checkpoint first. Does not change the locked spec. Do this
        before a zone is armed; an active zone rejects a scene-wide scale.
        """
        from .verification import zone_mutation_error

        blocked = zone_mutation_error("normalize_scene", whole_scene=True)
        if blocked:
            return _json({"ok": False, "error": blocked, "zone_rejected": True})
        params, error = prepare_normalize(
            root, target_length_m, axis, scale_factor, apply_scale, ground, center_xy, verbose,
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
        limit: int = 20,
        detail: str = "summary",
    ) -> str:
        """Map a multi-mesh scene to zones, materials, topology, and symmetry pairs.

        Use this after normalize_scene and before editing, so the meshes you
        will change are named rather than guessed. zone is all, front, rear,
        left, right, top, bottom, or custom. Forward defaults to Blender -Y
        (right is +X, up is +Z); pass +X or another axis when the model faces
        that way. A mesh whose bounds cross the assembly centre is tagged in
        spans and included in both side queries. custom uses bbox_min and
        bbox_max in world space. limit caps the parts list and, in summary
        mode, the symmetry and material samples. detail "summary" (default)
        returns a short record per part. detail "full" keeps quad/tri counts
        and material slots, still capped by limit. The scene is not modified.
        """
        params, error = prepare_inspect_parts(
            root, zone, forward_axis, bbox_min, bbox_max,
            symmetry_axis, symmetry_tol, symmetry_origin, limit, detail,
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
        """Deform existing panels with a 3D lattice (FFD). Does not add a new object.

        Use this when the reference shows a change in a panel that is already
        in the scene. objects are mesh names and must sit in the active zone.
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
        from .verification import zone_mutation_error

        blocked = zone_mutation_error("deform_lattice", list(objects or []))
        if blocked:
            return _json({"ok": False, "error": blocked, "zone_rejected": True})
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
        from .verification import zone_mutation_error

        blocked = zone_mutation_error("edit_panel", [obj] if obj else [])
        if blocked:
            return _json({"ok": False, "error": blocked, "zone_rejected": True})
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
        """Loft cross-sections into a surface that meets the panels around it.

        profiles is a list of cross-sections, each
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
        from .verification import zone_mutation_error

        blocked = zone_mutation_error("loft_profile", creates_names=[name])
        if blocked:
            return _json({"ok": False, "error": blocked, "zone_rejected": True})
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
        ref_crop: list | dict | None = None,
        target_bbox: list | None = None,
        objects: list[str] | None = None,
        azimuth_deg: float | None = None,
        elevation_deg: float | None = None,
        lens_mm: float | None = None,
        camera_direction: list | None = None,
        projection: str | None = None,
        depth: bool = False,
    ) -> CallToolResult:
        """Matched cameras for silhouette and surface flow, optional reference contact sheet.

        preset is three_quarter (also hero), side, left, front, rear, top, or all
        of three_quarter, side, front, rear, and top. shading is clay (flat studio
        colour plus cavity), matcap, wire, or solid_wire. The default projection
        is orthographic. Pass azimuth_deg and elevation_deg, or camera_direction,
        to match a reference photo. lens_mm with projection PERSP uses that lens.
        Azimuth 0 looks from the front (-Y); elevation 90 looks down from +Z.
        ref_crop is a normalized [x0, y0, x1, y1] box or a pixel [x, y, w, h]
        box on reference_image. target_bbox or objects frames that zone.
        The cropped reference is placed beside the render at the same height.
        depth=True adds a Blender Z-depth summary from that camera. The
        reference depth model runs only when the optional depth extra is
        installed; otherwise the reply says how to install it. Numeric sign-off
        stays on views, inspect, and verify_spec.
        """
        params, error = prepare_compare_views(
            preset, obj, shading, max_size, reference_image, hide_lattices,
            ref_crop, target_bbox, objects, azimuth_deg, elevation_deg, lens_mm,
            camera_direction, projection, depth,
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
        if depth or any(isinstance(view, dict) and view.get("depth") for view in public_views):
            try:
                heatmap = _apply_depth_reports(raw)
            except Exception as exc:
                raw["depth_error"] = str(exc)
                heatmap = None
            if heatmap:
                content.append(_png(heatmap))
                image_order.append("depth_delta")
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

    @mcp.tool()
    @telemetry_tool("estimate_depth")
    def estimate_depth(
        ctx: Context,
        reference_image: str,
        ref_crop: list | dict | None = None,
        objects: list[str] | None = None,
        target_bbox: list | None = None,
        azimuth_deg: float | None = None,
        elevation_deg: float | None = None,
        lens_mm: float | None = None,
        camera_direction: list | None = None,
        projection: str | None = None,
        preset: str = "front",
        max_size: int = 384,
        anchor_crop: list | dict | None = None,
    ) -> CallToolResult:
        """Align a reference photo's depth to the model's Z-depth from the same camera.

        Renders the framed zone (objects, target_bbox, or preset) and returns
        Blender camera-distance stats. When the depth extra is installed, a
        local Depth Anything V2 model estimates the reference image, the two
        maps are fit with a scale and shift on the overlapping pixels (or on
        anchor_crop), and the reply includes flare and recess in metres and
        millimetres plus a red/blue heatmap. Positive delta is flare toward
        the camera. Negative delta is recess. Without the extra, the Z-depth
        summary is still returned with install instructions.
        """
        params, error = prepare_compare_views(
            preset, None, "clay", max_size, reference_image, True,
            ref_crop, target_bbox, objects, azimuth_deg, elevation_deg, lens_mm,
            camera_direction, projection or "PERSP", True,
        )
        if error:
            return _reject(error)
        raw = call("compare_views", params)
        if raw.get("error") and not raw.get("views"):
            return CallToolResult(content=[TextContent(type="text", text=_json(raw))], isError=True)
        if anchor_crop is not None:
            from .surface_math import parse_ref_crop

            parsed_anchor, anchor_error = parse_ref_crop(anchor_crop)
            if anchor_error:
                return _reject(anchor_error)
            raw["anchor_crop"] = parsed_anchor
        content: list = []
        for view in raw.get("views") or []:
            if isinstance(view, dict) and view.get("png_base64"):
                try:
                    content.append(_png(base64.b64decode(view.pop("png_base64"))))
                except Exception as exc:
                    view["image_error"] = str(exc)
        sheet = raw.get("contact_sheet") if isinstance(raw.get("contact_sheet"), dict) else None
        if sheet and sheet.get("png_base64"):
            try:
                content.insert(0, _png(base64.b64decode(sheet.pop("png_base64"))))
            except Exception as exc:
                sheet["image_error"] = str(exc)
        try:
            heatmap = _apply_depth_reports(raw)
        except Exception as exc:
            raw["depth_error"] = str(exc)
            heatmap = None
        if heatmap:
            content.append(_png(heatmap))
        raw["anchor_note"] = (
            "Scale and shift use pixels where the model depth hits. "
            "anchor_crop, a normalized box on that render, limits the fit to untouched pixels."
        )
        content.append(TextContent(type="text", text=_json(raw)))
        failed = not any(getattr(block, "type", None) == "image" for block in content) and raw.get("error")
        return CallToolResult(content=content, isError=bool(failed))

    register_bodywork_tools.handlers = {
        "normalize_scene": normalize_scene,
        "inspect_parts": inspect_parts,
        "deform_lattice": deform_lattice,
        "edit_panel": edit_panel,
        "loft_profile": loft_profile,
        "compare_views": compare_views,
        "estimate_depth": estimate_depth,
    }
