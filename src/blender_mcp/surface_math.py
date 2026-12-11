# SPDX-License-Identifier: GPL-3.0-or-later
# Part of MCP for Blender.
# Original work Copyright (C) Siddharth Ahuja, licensed under GPL-3.0-or-later.
# See LICENSE and the copyright notice in addon.py.

"""Pure geometry and argument checks for bodywork tools.

The same function definitions are inlined in addon.py (the installed addon is
one file and cannot import this module). tests/test_bodywork.py asserts the
copies stay identical. Keep both free of bpy and of Python 3.10 union syntax.
"""

from __future__ import annotations

import math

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
