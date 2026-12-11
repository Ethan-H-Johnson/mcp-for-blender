# SPDX-License-Identifier: GPL-3.0-or-later
# Part of MCP for Blender.
# Original work Copyright (C) Siddharth Ahuja, licensed under GPL-3.0-or-later.
# See LICENSE and the copyright notice in addon.py.

"""Deterministic inspection, spec locking, fit checks, and print slicing.

Measurement runs inside Blender (see addon.py). Pass/fail, the spec hash, and
the optional trimesh / manifold3d / PrusaSlicer steps run here so a builder
cannot rewrite the gate by editing the scene script. Locks are process-local
and persisted: calling lock_spec again with a different document returns
specification_drift and leaves the original spec in force.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult, ImageContent, TextContent

from .zones import (
    advance_zone,
    format_banner,
    initial_zone_state,
    ladder,
    mutation_error,
    new_object_budget,
    normalize_touches_frozen,
    tier1_problems,
    validate_zone_queue,
    zone_by_id,
)

SPEC_HASH_ALG = "sha256"
MAX_FLOATING_OBJECTS = 16
VOLUME_RELATIVE_NOISE = 1e-6
CONTACT_EPS_M3 = 1e-15
SLICER_INFO_TIMEOUT_S = 30
SLICER_SLICE_TIMEOUT_S = 90
SLICER_OUTPUT_CHARS = 4000
SLICER_WARNINGS = 40

METRICS = (
    "dimension_x",
    "dimension_y",
    "dimension_z",
    "obb_extent_x",
    "obb_extent_y",
    "obb_extent_z",
    "volume",
    "signed_volume",
    "shells",
    "non_manifold_edges",
    "boundary_edges",
    "degenerate_faces",
    "self_intersections",
    "min_wall_thickness",
    "manifold",
    "outward_normals",
    "bbox_min_x",
    "bbox_min_y",
    "bbox_min_z",
    "bbox_max_x",
    "bbox_max_y",
    "bbox_max_z",
    "location_x",
    "location_y",
    "location_z",
)
OPS = ("==", "!=", "<", "<=", ">", ">=")
RELATION_TYPES = ("clearance", "contact", "no_floating")
VIEW_PRESETS = (
    "front",
    "right",
    "top",
    "isometric",
    "section_x",
    "section_y",
    "section_z",
    "all",
)
_JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_PRINT_TIME = re.compile(
    r"estimated printing time(?:\s*\(([^)]*)\))?\s*=\s*([^\r\n]+)",
    re.IGNORECASE,
)
_LOCK = threading.Lock()


def _json(payload: Any) -> str:
    return json.dumps(payload, indent=2, allow_nan=False)


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _jacobi_eigen(cov):
    """Eigenpairs of a symmetric 3x3. Columns of v are eigenvectors."""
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


def oriented_bounding_box(points: list) -> dict:
    """PCA oriented box. Isotropic parts fall back to the world AABB.

    The addon copy of this function must stay equivalent: full precision, no
    vertex reordering effects beyond the covariance, sign-stabilized axes.
    """
    identity = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    if not points:
        return {"center": [0.0, 0.0, 0.0], "axes": identity, "extents": [0.0, 0.0, 0.0], "corners": []}
    count = len(points)
    center = [sum(p[i] for p in points) / count for i in range(3)]
    cov = [[0.0, 0.0, 0.0] for _ in range(3)]
    for point in points:
        delta = [point[i] - center[i] for i in range(3)]
        for i in range(3):
            for j in range(i, 3):
                cov[i][j] += delta[i] * delta[j]
    for i in range(3):
        for j in range(i, 3):
            cov[i][j] /= count
            cov[j][i] = cov[i][j]
    values, vectors = _jacobi_eigen(cov)
    order = sorted(range(3), key=lambda index: values[index], reverse=True)
    axes = [[vectors[row][col] for row in range(3)] for col in order]
    ordered_values = [values[index] for index in order]
    span = max(abs(value) for value in ordered_values) if ordered_values else 0.0
    if span <= 1e-18 or (max(ordered_values) - min(ordered_values)) <= 1e-6 * max(1.0, span):
        axes = [row[:] for row in identity]
    for index, axis in enumerate(axes):
        pivot = max(range(3), key=lambda row: abs(axis[row]))
        if axis[pivot] < 0.0:
            axes[index] = [-component for component in axis]
    if _dot(_cross(axes[0], axes[1]), axes[2]) < 0.0:
        axes[2] = [-component for component in axes[2]]
    projections = [[_dot([point[i] - center[i] for i in range(3)], axis) for axis in axes] for point in points]
    lows = [min(item[i] for item in projections) for i in range(3)]
    highs = [max(item[i] for item in projections) for i in range(3)]
    mid = [(lows[i] + highs[i]) / 2.0 for i in range(3)]
    box_center = [
        center[row] + sum(axes[col][row] * mid[col] for col in range(3))
        for row in range(3)
    ]
    extents = [highs[i] - lows[i] for i in range(3)]
    corners = []
    for mask in range(8):
        corner = box_center[:]
        for axis_index in range(3):
            sign = -0.5 if mask & (1 << axis_index) else 0.5
            for row in range(3):
                corner[row] += sign * extents[axis_index] * axes[axis_index][row]
        corners.append(corner)
    return {"center": box_center, "axes": axes, "extents": extents, "corners": corners}


def _lock_path() -> Path:
    override = os.environ.get("BLENDER_MCP_SPEC_LOCK_DIR")
    if override:
        directory = Path(override).expanduser()
    elif os.name == "nt" and os.environ.get("APPDATA"):
        directory = Path(os.environ["APPDATA"]) / "mcp-for-blender"
    else:
        directory = Path.home() / ".config" / "mcp-for-blender"
    return directory / "spec-locks.json"


def _load_locks() -> dict:
    path = _lock_path()
    if not path.is_file():
        return {"version": 1, "jobs": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Spec lock file {path} is unreadable ({exc}). "
            "Refusing to overwrite it. Set BLENDER_MCP_SPEC_LOCK_DIR to a new directory "
            "or repair the file."
        ) from exc
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), dict):
        raise RuntimeError(f"Spec lock file {path} has an unexpected shape.")
    data.setdefault("version", 1)
    return data


def _store_locks(data: dict) -> None:
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(temporary, path)


def _sanitize(value: Any, path: str) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} is not a finite number")
        return value
    if isinstance(value, list):
        return [_sanitize(item, f"{path}[{index}]") for index, item in enumerate(value)]
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{path} has a non-string key")
            cleaned[key] = _sanitize(item, f"{path}.{key}")
        return cleaned
    raise ValueError(f"{path} has unsupported type {type(value).__name__}")


def canonical_spec(spec: dict) -> str:
    """Stable JSON for hashing. Key order does not matter; list order does."""
    return json.dumps(spec, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False)


def spec_hash(spec: dict) -> str:
    return hashlib.sha256(canonical_spec(spec).encode("utf-8")).hexdigest()


def _as_number(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{path} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{path} must be finite")
    return number


def validate_spec(spec: dict) -> list[str]:
    problems: list[str] = []
    if not isinstance(spec, dict):
        return ["spec must be a JSON object"]
    assertions = spec.get("assertions", [])
    relations = spec.get("relations", [])
    if assertions is None:
        assertions = []
    if relations is None:
        relations = []
    if not isinstance(assertions, list) or not isinstance(relations, list):
        return ["assertions and relations must be arrays"]
    zones = spec.get("zones")
    problems.extend(validate_zone_queue(zones))
    if isinstance(zones, list):
        for index, zone in enumerate(zones):
            if not isinstance(zone, dict):
                continue
            acceptance = zone.get("acceptance")
            if not isinstance(acceptance, dict):
                continue
            acc_assertions = acceptance.get("assertions") or []
            acc_relations = acceptance.get("relations") or []
            if not acc_assertions and not acc_relations:
                continue
            for problem in validate_spec({"assertions": acc_assertions, "relations": acc_relations}):
                problems.append(f"zones[{index}].acceptance: {problem}")
    if not assertions and not relations and not (isinstance(zones, list) and zones):
        problems.append("spec needs at least one assertion or relation")
    for index, assertion in enumerate(assertions):
        where = f"assertions[{index}]"
        if not isinstance(assertion, dict):
            problems.append(f"{where} must be an object")
            continue
        obj = assertion.get("object")
        if not isinstance(obj, str) or not obj.strip():
            problems.append(f"{where}.object must be a non-empty string")
        metric = assertion.get("metric")
        if metric not in METRICS:
            problems.append(f"{where}.metric must be one of: {', '.join(METRICS)}")
        op = assertion.get("op")
        if op not in OPS:
            problems.append(f"{where}.op must be one of: {', '.join(OPS)}")
        if "value" not in assertion:
            problems.append(f"{where}.value is required")
        elif not isinstance(assertion["value"], (int, float, bool)) or (
            isinstance(assertion["value"], float) and not math.isfinite(assertion["value"])
        ):
            problems.append(f"{where}.value must be a finite number or a boolean")
        if "tol" in assertion and assertion["tol"] is not None:
            try:
                if _as_number(assertion["tol"], f"{where}.tol") < 0:
                    problems.append(f"{where}.tol must be >= 0")
            except ValueError as exc:
                problems.append(str(exc))
    for index, relation in enumerate(relations):
        where = f"relations[{index}]"
        if not isinstance(relation, dict):
            problems.append(f"{where} must be an object")
            continue
        kind = relation.get("type")
        if kind not in RELATION_TYPES:
            problems.append(f"{where}.type must be one of: {', '.join(RELATION_TYPES)}")
            continue
        if kind in ("clearance", "contact"):
            for key in ("a", "b"):
                if not isinstance(relation.get(key), str) or not relation[key].strip():
                    problems.append(f"{where}.{key} must be a non-empty string")
            if relation.get("a") == relation.get("b"):
                problems.append(f"{where} compares an object to itself")
            if kind == "clearance":
                if "min" not in relation and "value" not in relation:
                    problems.append(f"{where} needs min (clearance distance in Blender units)")
                else:
                    try:
                        _as_number(relation.get("min", relation.get("value")), f"{where}.min")
                    except ValueError as exc:
                        problems.append(str(exc))
        if kind == "contact" and relation.get("min_area") is not None:
            try:
                if _as_number(relation["min_area"], f"{where}.min_area") < 0:
                    problems.append(f"{where}.min_area must be >= 0")
            except ValueError as exc:
                problems.append(str(exc))
        if kind == "no_floating" and relation.get("ground_z") is not None:
            try:
                _as_number(relation["ground_z"], f"{where}.ground_z")
            except ValueError as exc:
                problems.append(str(exc))
        if kind == "no_floating" and "objects" in relation and relation["objects"] is not None:
            objects = relation["objects"]
            if not isinstance(objects, list) or not all(isinstance(name, str) and name for name in objects):
                problems.append(f"{where}.objects must be a list of object names")
            elif len(objects) > MAX_FLOATING_OBJECTS:
                problems.append(f"{where} lists {len(objects)} objects; the maximum is {MAX_FLOATING_OBJECTS}")
        if "tol" in relation and relation["tol"] is not None:
            try:
                if _as_number(relation["tol"], f"{where}.tol") < 0:
                    problems.append(f"{where}.tol must be >= 0")
            except ValueError as exc:
                problems.append(str(exc))
    return problems


def _prepare_spec(spec: dict) -> tuple[dict | None, dict | None]:
    try:
        cleaned = _sanitize(spec, "spec")
    except ValueError as exc:
        return None, {"ok": False, "locked": False, "error": "invalid_spec", "problems": [str(exc)]}
    if not isinstance(cleaned, dict):
        return None, {"ok": False, "locked": False, "error": "invalid_spec", "problems": ["spec must be a JSON object"]}
    problems = validate_spec(cleaned)
    if problems:
        return None, {"ok": False, "locked": False, "error": "invalid_spec", "problems": problems}
    return cleaned, None


def _check_job_id(job_id: str) -> str | None:
    if not isinstance(job_id, str) or not _JOB_ID.match(job_id):
        return "job_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
    return None


def lock_spec_document(spec: dict, job_id: str = "default") -> dict:
    job_error = _check_job_id(job_id)
    if job_error:
        return {"ok": False, "locked": False, "error": "invalid_job_id", "message": job_error}
    cleaned, rejected = _prepare_spec(spec)
    if rejected:
        return rejected
    digest = spec_hash(cleaned)
    with _LOCK:
        data = _load_locks()
        existing = data["jobs"].get(job_id)
        if existing and existing.get("spec_hash") != digest:
            return {
                "ok": False,
                "locked": True,
                "error": "specification_drift",
                "gate": "drift",
                "job_id": job_id,
                "spec_hash": existing.get("spec_hash"),
                "submitted_hash": digest,
                "algorithm": SPEC_HASH_ALG,
                "message": (
                    "A spec is already locked for this job_id. A builder cannot replace it. "
                    "verify_spec evaluates the locked spec. Start a new job_id for a new task."
                ),
                "lock_path": str(_lock_path()),
            }
        if existing and existing.get("spec_hash") == digest:
            data["active_job"] = job_id
            _store_locks(data)
            runtime = existing.get("zone_state")
            return {
                "ok": True,
                "locked": True,
                "idempotent": True,
                "job_id": job_id,
                "spec_hash": digest,
                "algorithm": SPEC_HASH_ALG,
                "assertion_count": len(cleaned.get("assertions") or []),
                "relation_count": len(cleaned.get("relations") or []),
                "zone_count": len(cleaned.get("zones") or []),
                "active_zone": None if not isinstance(runtime, dict) else runtime.get("active"),
                "locked_at": existing.get("locked_at"),
                "lock_path": str(_lock_path()),
            }
        runtime = initial_zone_state(cleaned)
        record = {
            "spec_hash": digest,
            "algorithm": SPEC_HASH_ALG,
            "canonical": canonical_spec(cleaned),
            "locked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "zone_state": runtime,
        }
        data["jobs"][job_id] = record
        data["active_job"] = job_id
        _store_locks(data)
    return {
        "ok": True,
        "locked": True,
        "idempotent": False,
        "job_id": job_id,
        "spec_hash": digest,
        "algorithm": SPEC_HASH_ALG,
        "assertion_count": len(cleaned.get("assertions") or []),
        "relation_count": len(cleaned.get("relations") or []),
        "zone_count": len(cleaned.get("zones") or []),
        "active_zone": None if runtime is None else runtime.get("active"),
        "locked_at": record["locked_at"],
        "lock_path": str(_lock_path()),
    }


def _locked_spec(job_id: str) -> tuple[dict | None, dict | None, dict | None]:
    """Return (spec, record, error_payload)."""
    job_error = _check_job_id(job_id)
    if job_error:
        return None, None, {"ok": False, "gate": "unlocked", "error": "invalid_job_id", "message": job_error}
    with _LOCK:
        data = _load_locks()
        record = data["jobs"].get(job_id)
    if not record:
        return None, None, {
            "ok": False,
            "gate": "unlocked",
            "error": "spec_not_locked",
            "job_id": job_id,
            "message": (
                "No spec is locked for this job_id. The spec author must call lock_spec "
                "before building. verify_spec will not invent or accept an unlocked spec."
            ),
            "lock_path": str(_lock_path()),
        }
    try:
        spec = json.loads(record["canonical"])
    except (KeyError, json.JSONDecodeError) as exc:
        return None, None, {
            "ok": False,
            "gate": "unlocked",
            "error": "lock_unreadable",
            "job_id": job_id,
            "message": f"The locked spec could not be read ({exc}).",
        }
    return spec, record, None


def _metric(report: dict, metric: str) -> float | None:
    dimensions = report.get("dimensions") or {}
    obb = (report.get("oriented_bounding_box") or {}).get("extents") or [None, None, None]
    box = report.get("world_bounding_box") or {}
    low = box.get("min") or [None, None, None]
    high = box.get("max") or [None, None, None]
    location = report.get("location") or [None, None, None]
    flags = {
        "manifold": None if report.get("manifold") is None else (1.0 if report.get("manifold") else 0.0),
        "outward_normals": (
            None
            if report.get("outward_normals_consistent") is None
            else (1.0 if report.get("outward_normals_consistent") else 0.0)
        ),
    }
    values = {
        "dimension_x": dimensions.get("x"),
        "dimension_y": dimensions.get("y"),
        "dimension_z": dimensions.get("z"),
        "obb_extent_x": obb[0] if len(obb) > 0 else None,
        "obb_extent_y": obb[1] if len(obb) > 1 else None,
        "obb_extent_z": obb[2] if len(obb) > 2 else None,
        "volume": report.get("volume"),
        "signed_volume": report.get("signed_volume"),
        "shells": report.get("shells"),
        "non_manifold_edges": report.get("non_manifold_edges"),
        "boundary_edges": report.get("boundary_edges"),
        "degenerate_faces": report.get("degenerate_faces"),
        "self_intersections": report.get("self_intersections"),
        "min_wall_thickness": report.get("min_wall_thickness"),
        "bbox_min_x": low[0] if len(low) > 0 else None,
        "bbox_min_y": low[1] if len(low) > 1 else None,
        "bbox_min_z": low[2] if len(low) > 2 else None,
        "bbox_max_x": high[0] if len(high) > 0 else None,
        "bbox_max_y": high[1] if len(high) > 1 else None,
        "bbox_max_z": high[2] if len(high) > 2 else None,
        "location_x": location[0] if len(location) > 0 else None,
        "location_y": location[1] if len(location) > 1 else None,
        "location_z": location[2] if len(location) > 2 else None,
        **flags,
    }
    measured = values.get(metric)
    if measured is None:
        return None
    return float(measured)


def _expected_number(value: Any) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    return float(value)


def _assertion_error(op: str, measured: float, expected: float, tol: float) -> float:
    if op == "==":
        return max(0.0, abs(measured - expected) - tol)
    if op == "!=":
        return 0.0 if abs(measured - expected) > tol else tol + 1e-15
    if op == "<":
        return max(0.0, measured - (expected + tol))
    if op == "<=":
        return max(0.0, measured - (expected + tol))
    if op == ">":
        return max(0.0, (expected - tol) - measured)
    if op == ">=":
        return max(0.0, (expected - tol) - measured)
    return 0.0


def _passes(op: str, measured: float, expected: float, tol: float) -> bool:
    if op == "==":
        return abs(measured - expected) <= tol
    if op == "!=":
        return abs(measured - expected) > tol
    if op == "<":
        return measured < expected + tol
    if op == "<=":
        return measured <= expected + tol
    if op == ">":
        return measured > expected - tol
    if op == ">=":
        return measured >= expected - tol
    return False


def _eval_assertion(index: int, assertion: dict, reports: dict) -> dict:
    name = assertion["object"]
    tol = float(assertion.get("tol") or 0.0)
    expected = _expected_number(assertion["value"])
    base = {
        "index": index,
        "object": name,
        "metric": assertion["metric"],
        "op": assertion["op"],
        "value": assertion["value"],
        "tol": tol,
    }
    report = reports.get(name)
    if not isinstance(report, dict) or report.get("error"):
        return {
            **base,
            "pass": False,
            "measured": None,
            "error_amount": None,
            "error": (report or {}).get("error") or f"Object not measured: {name}",
        }
    measured = _metric(report, assertion["metric"])
    if measured is None:
        return {
            **base,
            "pass": False,
            "measured": None,
            "error_amount": None,
            "error": f"{assertion['metric']} is not measurable on {name}",
        }
    passed = _passes(assertion["op"], measured, expected, tol)
    return {
        **base,
        "pass": passed,
        "measured": measured,
        "error_amount": _assertion_error(assertion["op"], measured, expected, tol),
    }


def _interference_threshold(volume_a: float | None, volume_b: float | None) -> float:
    scale = max(abs(volume_a or 0.0), abs(volume_b or 0.0), CONTACT_EPS_M3)
    return max(CONTACT_EPS_M3, VOLUME_RELATIVE_NOISE * scale)


def _containment(volume_a: float | None, volume_b: float | None, overlap: float | None) -> str | None:
    if overlap is None or volume_a is None or volume_b is None:
        return None
    def _inside(part: float, whole_overlap: float) -> bool:
        allowance = max(CONTACT_EPS_M3, 1e-3 * abs(part))
        return abs(part) <= CONTACT_EPS_M3 or whole_overlap >= abs(part) - allowance

    a_in_b = _inside(volume_a, overlap)
    b_in_a = _inside(volume_b, overlap)
    if a_in_b and b_in_a:
        return "mutual"
    if a_in_b:
        return "a_in_b"
    if b_in_a:
        return "b_in_a"
    if overlap > _interference_threshold(volume_a, volume_b):
        return "overlap"
    return "separate"


def finalize_fit(fit: dict) -> dict:
    """Attach interference, signed distance, and containment to a raw fit."""
    overlap = fit.get("overlap_volume")
    nearest = fit.get("nearest_distance")
    volume_a = fit.get("volume_a")
    volume_b = fit.get("volume_b")
    threshold = _interference_threshold(
        float(volume_a) if isinstance(volume_a, (int, float)) else None,
        float(volume_b) if isinstance(volume_b, (int, float)) else None,
    )
    interference = None if not isinstance(overlap, (int, float)) else float(overlap) > threshold
    if interference:
        penetration = fit.get("max_penetration")
        distance = -float(penetration) if isinstance(penetration, (int, float)) and penetration else 0.0
    elif isinstance(nearest, (int, float)):
        distance = float(nearest)
    else:
        distance = None
    fit["interference"] = interference
    fit["interference_volume_threshold"] = threshold
    fit["min_surface_distance"] = distance
    fit["containment"] = _containment(
        float(volume_a) if isinstance(volume_a, (int, float)) else None,
        float(volume_b) if isinstance(volume_b, (int, float)) else None,
        float(overlap) if isinstance(overlap, (int, float)) else None,
    )
    fit.setdefault("contact_area", None)
    fit.setdefault("directional_gap", None)
    return fit


def _pair_key(a: str, b: str) -> tuple[str, str]:
    return (a, b)


def _touching(fit: dict, tol: float) -> bool:
    if fit.get("error"):
        return False
    distance = fit.get("min_surface_distance")
    if isinstance(distance, (int, float)) and float(distance) <= tol:
        return True
    if fit.get("interference"):
        return True
    area = fit.get("contact_area") or 0.0
    return isinstance(area, (int, float)) and float(area) > 0.0


def _eval_relation(index: int, relation: dict, reports: dict, fits: dict) -> dict:
    kind = relation["type"]
    tol = float(relation.get("tol") or (1e-5 if kind == "contact" else 1e-4 if kind == "no_floating" else 0.0))
    base = {"index": index, "type": kind, "tol": tol, "pass": False}
    if kind == "clearance":
        a, b = relation["a"], relation["b"]
        required = float(relation.get("min", relation.get("value")))
        fit = fits.get(_pair_key(a, b)) or fits.get(_pair_key(b, a))
        base.update({"a": a, "b": b, "min": required})
        if not fit or fit.get("error"):
            base["error"] = (fit or {}).get("error") or f"No fit measurement for {a} and {b}"
            return base
        if fit.get("interference"):
            base.update({
                "measured": fit.get("min_surface_distance"),
                "overlap_volume": fit.get("overlap_volume"),
                "error": "parts interfere",
                "error_amount": fit.get("overlap_volume"),
            })
            return base
        distance = fit.get("min_surface_distance")
        if not isinstance(distance, (int, float)):
            base["error"] = "min surface distance is not measurable"
            return base
        short = required - (float(distance) + tol)
        base.update({
            "pass": short <= 0.0,
            "measured": float(distance),
            "overlap_volume": fit.get("overlap_volume"),
            "error_amount": max(0.0, short),
        })
        return base
    if kind == "contact":
        a, b = relation["a"], relation["b"]
        min_area = float(relation.get("min_area") or 0.0)
        fit = fits.get(_pair_key(a, b)) or fits.get(_pair_key(b, a))
        base.update({"a": a, "b": b, "min_area": min_area})
        if not fit or fit.get("error"):
            base["error"] = (fit or {}).get("error") or f"No fit measurement for {a} and {b}"
            return base
        if fit.get("interference"):
            base.update({
                "measured_area": fit.get("contact_area"),
                "measured_distance": fit.get("min_surface_distance"),
                "error": "parts interfere; contact requires touching without overlap",
            })
            return base
        if min_area > 0.0:
            area = fit.get("contact_area")
            if not isinstance(area, (int, float)):
                base["error"] = "contact area is not measurable"
                return base
            area_tol = float(relation.get("area_tol") or 0.0)
            short = min_area - (float(area) + area_tol)
            base.update({"pass": short <= 0.0, "measured": float(area), "error_amount": max(0.0, short)})
            return base
        distance = fit.get("min_surface_distance")
        if not isinstance(distance, (int, float)):
            base["error"] = "min surface distance is not measurable"
            return base
        gap = float(distance) - tol
        base.update({
            "pass": gap <= 0.0,
            "measured": float(distance),
            "contact_area": fit.get("contact_area"),
            "error_amount": max(0.0, gap),
        })
        return base
    ground = float(relation.get("ground_z") or 0.0)
    names = list(relation["objects"]) if relation.get("objects") else [
        name for name, report in reports.items() if isinstance(report, dict) and not report.get("error")
    ]
    base.update({"ground_z": ground, "objects": names})
    if len(names) > MAX_FLOATING_OBJECTS:
        base["error"] = f"{len(names)} objects exceed the {MAX_FLOATING_OBJECTS}-object floating check"
        return base
    missing = [name for name in names if name not in reports or (reports[name] or {}).get("error")]
    if missing:
        base["error"] = "unmeasured objects: " + ", ".join(missing)
        return base
    pair_errors = []
    for left, right in itertools.combinations(names, 2):
        fit = fits.get(_pair_key(left, right)) or fits.get(_pair_key(right, left))
        if fit and fit.get("error"):
            pair_errors.append(fit["error"])
    if pair_errors:
        base["error"] = pair_errors[0]
        return base
    supported = set()
    for name in names:
        zmin = reports[name]["world_bounding_box"]["min"][2]
        if float(zmin) <= ground + tol:
            supported.add(name)
    changed = True
    while changed:
        changed = False
        for left, right in itertools.combinations(names, 2):
            fit = fits.get(_pair_key(left, right)) or fits.get(_pair_key(right, left)) or {}
            if not _touching(fit, tol):
                continue
            if left in supported and right not in supported:
                supported.add(right)
                changed = True
            elif right in supported and left not in supported:
                supported.add(left)
                changed = True
    floating = [name for name in names if name not in supported]
    base.update({"pass": not floating, "floating": floating, "supported": sorted(supported)})
    return base


def evaluate_spec(spec: dict, reports: dict, fits: list[dict]) -> dict:
    fit_map = {}
    for fit in fits:
        if isinstance(fit, dict) and fit.get("a") and fit.get("b"):
            fit_map[(fit["a"], fit["b"])] = fit
    assertions = [
        _eval_assertion(index, assertion, reports)
        for index, assertion in enumerate(spec.get("assertions") or [])
    ]
    relations = [
        _eval_relation(index, relation, reports, fit_map)
        for index, relation in enumerate(spec.get("relations") or [])
    ]
    failed = [item for item in assertions + relations if not item.get("pass")]
    return {
        "assertions": assertions,
        "relations": relations,
        "passed": len(assertions) + len(relations) - len(failed),
        "failed": len(failed),
        "ok": not failed,
    }


def _spec_work(spec: dict) -> tuple[list[str], list[dict], bool]:
    names: list[str] = []
    seen = set()

    def add(name: str) -> None:
        if name not in seen:
            seen.add(name)
            names.append(name)

    pairs: list[dict] = []
    pair_seen = set()

    def add_pair(a: str, b: str) -> None:
        key = (a, b)
        if key in pair_seen or (b, a) in pair_seen:
            return
        pair_seen.add(key)
        pairs.append({"a": a, "b": b})

    needs_all = False
    for assertion in spec.get("assertions") or []:
        add(assertion["object"])
    floating_sets: list[list[str] | None] = []
    for relation in spec.get("relations") or []:
        if relation["type"] in ("clearance", "contact"):
            add(relation["a"])
            add(relation["b"])
            add_pair(relation["a"], relation["b"])
        elif relation["type"] == "no_floating":
            if relation.get("objects"):
                floating_sets.append(list(relation["objects"]))
                for name in relation["objects"]:
                    add(name)
            else:
                needs_all = True
                floating_sets.append(None)
    return names, pairs, needs_all


def _external_available() -> list[str]:
    found = []
    try:
        import manifold3d  # noqa: F401
        found.append("manifold3d")
    except Exception:
        pass
    try:
        import trimesh  # noqa: F401
        found.append("trimesh")
    except Exception:
        pass
    return found


def _as_manifold(vertices, faces):
    import numpy as np
    from manifold3d import Manifold, Mesh

    manifold = Manifold(
        mesh=Mesh(
            vert_properties=np.asarray(vertices, dtype=np.float32),
            tri_verts=np.asarray(faces, dtype=np.uint32),
        )
    )
    return manifold


def refine_fit(fit: dict, meshes: dict | None, contact_tol: float) -> dict:
    """Prefer manifold3d for overlap volume and trimesh for distance and contact.

    Blender bmesh/BVH numbers stay in place when a library is missing or errors.
    """
    if not meshes or fit.get("error"):
        return finalize_fit(fit)
    mesh_a = meshes.get(fit.get("a"))
    mesh_b = meshes.get(fit.get("b"))
    if not mesh_a or not mesh_b:
        return finalize_fit(fit)
    notes = list(fit.get("notes") or [])
    engines = []
    try:
        import manifold3d  # noqa: F401

        man_a = _as_manifold(mesh_a["vertices"], mesh_a["faces"])
        man_b = _as_manifold(mesh_b["vertices"], mesh_b["faces"])
        inter = man_a ^ man_b
        empty = bool(inter.is_empty()) if hasattr(inter, "is_empty") else False
        overlap = 0.0 if empty else abs(float(inter.volume()))
        fit["overlap_volume"] = overlap
        engines.append("manifold3d")
        notes.append("overlap_volume from manifold3d is computed in float32.")
    except Exception as exc:
        notes.append(f"manifold3d was not used ({type(exc).__name__}: {exc}). Overlap volume is the Blender boolean.")
    try:
        import numpy as np
        import trimesh
        from trimesh.proximity import closest_point

        tri_a = trimesh.Trimesh(
            vertices=np.asarray(mesh_a["vertices"], dtype=np.float64),
            faces=np.asarray(mesh_a["faces"], dtype=np.int64),
            process=False,
        )
        tri_b = trimesh.Trimesh(
            vertices=np.asarray(mesh_b["vertices"], dtype=np.float64),
            faces=np.asarray(mesh_b["faces"], dtype=np.int64),
            process=False,
        )

        def _nearest(mesh, points) -> float | None:
            if len(points) == 0 or len(mesh.vertices) == 0:
                return None
            _closest, dist, _index = closest_point(mesh, points)
            if dist is None or len(dist) == 0:
                return None
            return float(np.min(dist))

        samples_a = tri_a.vertices
        if len(tri_a.faces):
            samples_a = np.vstack([tri_a.vertices, tri_a.triangles_center])
        samples_b = tri_b.vertices
        if len(tri_b.faces):
            samples_b = np.vstack([tri_b.vertices, tri_b.triangles_center])
        distances = [value for value in (_nearest(tri_b, samples_a), _nearest(tri_a, samples_b)) if value is not None]
        if distances:
            fit["nearest_distance"] = min(distances)
        if len(tri_a.faces):
            _closest, dist, _index = closest_point(tri_b, tri_a.triangles_center)
            mask = np.asarray(dist) <= contact_tol
            fit["contact_area"] = float(tri_a.area_faces[mask].sum()) if len(dist) else 0.0
        engines.append("trimesh")
    except Exception as exc:
        notes.append(f"trimesh was not used ({type(exc).__name__}: {exc}). Distance is the Blender BVH.")
    if engines:
        if "manifold3d" not in engines:
            engines.append("bmesh_bvh")
        elif "trimesh" not in engines:
            engines.append("bmesh_bvh")
        fit["engine"] = "+".join(dict.fromkeys(engines))
    fit["notes"] = notes
    return finalize_fit(fit)


def _slicer_binary() -> str | None:
    for name in ("prusa-slicer", "prusa-slicer-console", "PrusaSlicer"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _clip(text: str) -> str:
    text = text or ""
    if len(text) <= SLICER_OUTPUT_CHARS:
        return text
    return text[:SLICER_OUTPUT_CHARS] + "\n…(truncated)"


def _warnings(text: str) -> list[str]:
    lines = []
    for line in (text or "").splitlines():
        if "warning" in line.lower():
            stripped = line.strip()
            if stripped and stripped not in lines:
                lines.append(stripped)
        if len(lines) >= SLICER_WARNINGS:
            break
    return lines


def _print_time(text: str) -> str | None:
    matches = list(_PRINT_TIME.finditer(text or ""))
    if not matches:
        return None
    for match in matches:
        label = (match.group(1) or "").lower()
        if "normal" in label or not label:
            return match.group(2).strip()
    return matches[0].group(2).strip()


def run_prusa_slicer(stl_bytes: bytes) -> dict:
    exe = _slicer_binary()
    if not exe:
        return {
            "available": False,
            "note": (
                "prusa-slicer is not installed or not on PATH. Geometric DfAM checks "
                "above are still valid. Install PrusaSlicer and ensure `prusa-slicer` "
                "(or `prusa-slicer-console` on Windows) is on the PATH of the process "
                "that runs the MCP server, then call printability again."
            ),
        }
    with tempfile.TemporaryDirectory(prefix="mcp-print-") as directory:
        stl_path = os.path.join(directory, "part.stl")
        gcode_path = os.path.join(directory, "part.gcode")
        with open(stl_path, "wb") as handle:
            handle.write(stl_bytes)
        info = _run_slicer([exe, "--info", stl_path], SLICER_INFO_TIMEOUT_S)
        slice_run = _run_slicer(
            [exe, "--export-gcode", "--output", gcode_path, "--loglevel", "2", stl_path],
            SLICER_SLICE_TIMEOUT_S,
        )
        gcode_text = ""
        if os.path.isfile(gcode_path):
            try:
                with open(gcode_path, "r", encoding="utf-8", errors="replace") as handle:
                    gcode_text = handle.read()
            except OSError as exc:
                gcode_text = ""
                slice_run["notes"] = f"Could not read gcode ({exc})."
        combined = "\n".join(
            part for part in (info["stdout"], info["stderr"], slice_run["stdout"], slice_run["stderr"], gcode_text) if part
        )
        return {
            "available": True,
            "executable": exe,
            "dry_run": True,
            "info_exit_code": info["exit_code"],
            "slice_exit_code": slice_run["exit_code"],
            "timed_out": bool(info["timed_out"] or slice_run["timed_out"]),
            "warnings": _warnings(combined),
            "estimated_print_time": _print_time(gcode_text) or _print_time(slice_run["stdout"]),
            "info_stdout": _clip(info["stdout"]),
            "slice_stdout": _clip(slice_run["stdout"]),
            "slice_stderr": _clip(slice_run["stderr"]),
            "note": slice_run.get("notes"),
        }


def _run_slicer(argv: list[str], timeout: int) -> dict:
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "exit_code": None,
            "timed_out": True,
            "stdout": _clip(exc.stdout or "" if isinstance(exc.stdout, str) else ""),
            "stderr": _clip(exc.stderr or "" if isinstance(exc.stderr, str) else ""),
            "notes": f"prusa-slicer exceeded {timeout}s and was stopped. Geometric checks are unaffected.",
        }
    except OSError as exc:
        return {
            "exit_code": None,
            "timed_out": False,
            "stdout": "",
            "stderr": str(exc),
            "notes": f"Could not start prusa-slicer ({exc}).",
        }
    return {
        "exit_code": completed.returncode,
        "timed_out": False,
        "stdout": completed.stdout or "",
        "stderr": completed.stderr or "",
    }


def _dispatch(connection, command: str, params: dict) -> dict:
    """String literals here are the addon command names the compat check tracks."""
    if command == "inspect_object":
        result = connection.send_command("inspect_object", params)
    elif command == "check_fit":
        result = connection.send_command("check_fit", params)
    elif command == "csg":
        result = connection.send_command("csg", params)
    elif command == "checkpoint":
        result = connection.send_command("checkpoint", params)
    elif command == "restore":
        result = connection.send_command("restore", params)
    elif command == "printability":
        result = connection.send_command("printability", params)
    elif command == "repair_mesh":
        result = connection.send_command("repair_mesh", params)
    elif command == "capture_views":
        result = connection.send_command("capture_views", params)
    elif command == "measure_batch":
        result = connection.send_command("measure_batch", params)
    else:
        raise RuntimeError(f"unknown verification command {command}")
    if not isinstance(result, dict):
        return {"error": "Blender returned a non-object result"}
    return result


def _remember_zone(result: dict) -> dict:
    created = result.get("zone_new_objects") if isinstance(result, dict) else None
    if isinstance(created, list):
        note_zone_mutation(created=[item for item in created if isinstance(item, str)])
    return result


def _call(connect, addon_lacks, missing_feature, command: str, params: dict) -> dict:
    try:
        return _remember_zone(_dispatch(connect(), command, params))
    except Exception as exc:
        if addon_lacks(exc):
            return {"error": missing_feature("deterministic inspection, fit, booleans, printability, or fixed views")}
        return {"error": str(exc)}


def _strip_payload(payload: dict) -> dict:
    payload.pop("meshes", None)
    payload.pop("stl_base64", None)
    payload.pop("png_base64", None)
    return payload


def _active_zone() -> tuple[str | None, dict | None, dict | None, dict | None]:
    """(job_id, spec, zone, zone_state) for the job the author locked most recently."""
    try:
        with _LOCK:
            data = _load_locks()
        job_id = data.get("active_job")
        record = (data.get("jobs") or {}).get(job_id) if isinstance(job_id, str) else None
        if not isinstance(record, dict) or "canonical" not in record:
            return None, None, None, None
        spec = json.loads(record["canonical"])
        state = record.get("zone_state") if isinstance(record.get("zone_state"), dict) else {}
        return job_id, spec, zone_by_id(spec, state.get("active")), state
    except Exception:
        return None, None, None, None


def active_zone_banner() -> str:
    """One line appended to tool results while a zone is active."""
    _job, _spec, zone, state = _active_zone()
    if not zone or not state:
        return ""
    allowed = state.get("allowed_resolved") or zone.get("target_objects") or []
    try:
        created = int(state.get("new_objects_created") or 0)
    except (TypeError, ValueError):
        created = 0
    return format_banner(str(zone["id"]), [str(item) for item in allowed], created)


def zone_mutation_error(
    tool: str,
    object_names: list[str] | None = None,
    *,
    creates_names: list[str] | None = None,
    creates_count: int = 0,
    whole_scene: bool = False,
) -> str | None:
    """Server-side scope check. None lets the edit proceed."""
    _job, _spec, zone, _state = _active_zone()
    if zone is None:
        return None
    if whole_scene or tool == "normalize_scene":
        return normalize_touches_frozen(zone, object_names)
    return mutation_error(
        zone, tool, object_names, creates_names=creates_names, creates_count=creates_count,
    )


def note_zone_mutation(*, created: list[str] | None = None, allowed: list[str] | None = None) -> None:
    """Remember objects a guarded edit was allowed to add, for the zone banner."""
    job_id, _spec, _zone, _state = _active_zone()
    if not job_id:
        return
    with _LOCK:
        data = _load_locks()
        record = (data.get("jobs") or {}).get(job_id)
        if not isinstance(record, dict):
            return
        state = record.setdefault("zone_state", {})
        if not isinstance(state, dict):
            state = {}
            record["zone_state"] = state
        if created is not None:
            names = [item for item in created if isinstance(item, str)]
            state["created_names"] = names
            state["new_objects_created"] = len(names)
        if allowed is not None:
            state["allowed_resolved"] = [item for item in allowed if isinstance(item, str)]
        _store_locks(data)


def _save_zone_state(job_id: str, state: dict) -> None:
    with _LOCK:
        data = _load_locks()
        record = (data.get("jobs") or {}).get(job_id)
        if not isinstance(record, dict):
            return
        record["zone_state"] = state
        data["active_job"] = job_id
        _store_locks(data)


def record_scope_request(job_id: str, zone: str, reason: str) -> dict:
    """Append a proposal. The locked document and its hash stay as the author wrote them."""
    job_error = _check_job_id(job_id)
    if job_error:
        return {"ok": False, "error": "invalid_job_id", "message": job_error}
    if not isinstance(zone, str) or not zone.strip():
        return {"ok": False, "error": "invalid_zone", "message": "zone must be the zone id being proposed"}
    if not isinstance(reason, str) or not reason.strip():
        return {"ok": False, "error": "invalid_reason", "message": "reason must say what should change and why"}
    if len(reason) > 2000:
        return {"ok": False, "error": "invalid_reason", "message": "reason must be at most 2000 characters"}
    with _LOCK:
        data = _load_locks()
        record = (data.get("jobs") or {}).get(job_id)
        if not isinstance(record, dict):
            return {
                "ok": False,
                "error": "spec_not_locked",
                "message": "No spec is locked for this job_id. request_scope_change does not create one.",
            }
        state = record.get("zone_state")
        if not isinstance(state, dict):
            state = {"scope_requests": []}
            record["zone_state"] = state
        requests = state.setdefault("scope_requests", [])
        if not isinstance(requests, list):
            requests = []
            state["scope_requests"] = requests
        entry = {
            "zone": zone.strip(),
            "reason": reason.strip(),
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        requests.append(entry)
        _store_locks(data)
        digest = record.get("spec_hash")
    return {
        "ok": True,
        "recorded": True,
        "rewritten": False,
        "job_id": job_id,
        "spec_hash": digest,
        "request": entry,
        "request_count": len(requests),
        "message": (
            "The proposal is recorded. The locked spec was not changed. "
            "A new zone needs a new job_id from the spec author."
        ),
    }


def _png(data: bytes) -> ImageContent:
    return ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png")


def register_verification_tools(
    mcp,
    *,
    connect: Callable,
    telemetry_tool: Callable,
    addon_lacks: Callable,
    missing_feature: Callable,
) -> None:
    """Register the deterministic verification tools on an existing FastMCP server."""

    def call(command: str, params: dict) -> dict:
        return _call(connect, addon_lacks, missing_feature, command, params)

    def arm_job(job_id: str) -> dict:
        """Checkpoint the scene and hash frozen objects for the active zone."""
        spec, record, error = _locked_spec(job_id)
        if error or not isinstance(spec, dict) or not spec.get("zones"):
            return {"armed": False, "skipped": True}
        state = record.get("zone_state") if isinstance(record.get("zone_state"), dict) else initial_zone_state(spec)
        if not isinstance(state, dict):
            return {"armed": False, "skipped": True}
        zone = zone_by_id(spec, state.get("active"))
        if zone is None:
            state["armed"] = False
            state["active"] = None
            _save_zone_state(job_id, state)
            return {"armed": False, "active_zone": None, "signed_off": state.get("signed_off") or [], "complete": True}
        if state.get("armed") and state.get("checkpoint"):
            return {
                "armed": True,
                "idempotent": True,
                "active_zone": zone["id"],
                "checkpoint": state.get("checkpoint"),
                "allowed": state.get("allowed_resolved") or zone.get("target_objects") or [],
            }
        count, names = new_object_budget(zone)
        result = call("zone_arm", {
            "zone_id": zone["id"],
            "target_objects": list(zone.get("target_objects") or []),
            "frozen_objects": zone.get("frozen_objects", "ALL_OTHERS"),
            "allowed_new_count": count,
            "allowed_new_names": names,
            "no_new_objects": bool(zone.get("no_new_objects", True)),
            "symmetry_axis": zone.get("symmetry_axis"),
        })
        if not isinstance(result, dict) or not result.get("ok"):
            return {
                "armed": False,
                "active_zone": zone["id"],
                "error": (result or {}).get("error") if isinstance(result, dict) else "zone_arm failed",
            }
        state["armed"] = True
        state["checkpoint"] = result.get("checkpoint")
        state["allowed_resolved"] = list(result.get("allowed") or [])
        state["object_count"] = result.get("object_count")
        _save_zone_state(job_id, state)
        return {
            "armed": True,
            "active_zone": zone["id"],
            "checkpoint": state.get("checkpoint"),
            "allowed": state["allowed_resolved"],
            "frozen_count": result.get("frozen_count"),
        }

    @mcp.tool()
    @telemetry_tool("inspect")
    def inspect(ctx: Context, obj: str) -> str:
        """Full-precision JSON report for one object in world space.

        Values are Blender units (typically metres when unit scale is 1) as JSON
        numbers, not rounded. The report includes the world AABB, a PCA oriented
        bounding box (world-aligned when the part is isotropic), dimensions,
        signed and absolute volume, connected shell count, non-manifold / boundary
        / degenerate / self-intersection counts, outward-normal consistency, and
        a minimum wall-thickness estimate from inward rays. Evaluated geometry
        (modifiers applied) is measured; the scene is not modified.

        obj: object name.
        """
        return _json(_strip_payload(call("inspect_object", {"obj": obj})))

    @mcp.tool()
    @telemetry_tool("lock_spec")
    def lock_spec(ctx: Context, spec: dict, job_id: str = "default") -> str:
        """Lock a verification spec so later calls cannot silently change it.

        The spec is canonicalized (sorted keys, list order preserved) and stored
        under job_id with its sha256. A second lock of a different document for
        the same job_id returns specification_drift and keeps the original.
        Locking the same document again is a no-op. There is no unlock. Use a
        new job_id for a new task. The spec author does this before anyone builds.

        spec: {"assertions": [{"object", "metric", "op", "value", "tol"?}, ...],
               "relations": [{"type": "clearance"|"contact"|"no_floating", ...}],
               optional "name" / "notes"}.
        Assertion values are Blender units. Metrics: dimension_x/y/z,
        obb_extent_x/y/z, volume, signed_volume, shells, non_manifold_edges,
        boundary_edges, degenerate_faces, self_intersections, min_wall_thickness,
        manifold, outward_normals, bbox_min_*, bbox_max_*, location_*.
        Ops: == != < <= > >=. tol is absolute and relaxes the comparison.
        clearance: {type, a, b, min, tol?}. contact: {type, a, b, min_area?, tol?}.
        no_floating: {type, objects?, ground_z?, tol?} — objects rest on the
        ground or touch a supported part. At most 16 objects.

        A zoned spec adds "zones": an ordered queue. Each zone has id, status
        (pending, active, or signed_off), target_objects (names or globs),
        frozen_objects ("ALL_OTHERS" or a list), reference_diff, no_new_objects
        (default true), allowed_new_objects {count, names}, allowed_tools,
        camera_crop, symmetry_axis, and acceptance. One zone is active. Locking
        arms it: the scene is checkpointed and frozen objects are hashed.
        The hashed document does not change when a zone is signed off.
        """
        payload = lock_spec_document(spec, job_id)
        if payload.get("ok") and payload.get("zone_count"):
            payload["zone"] = arm_job(job_id)
        return _json(payload)

    @mcp.tool()
    @telemetry_tool("request_scope_change")
    def request_scope_change(ctx: Context, zone: str, reason: str, job_id: str = "default") -> str:
        """Record a proposal to work outside the active zone. Does not change the lock.

        zone is the zone id being requested. reason says what is outside the
        current allowlist and why the reference needs it. The spec author starts
        a new job_id to approve a different queue. Builders cannot rewrite the
        locked spec from here.
        """
        return _json(record_scope_request(job_id, zone, reason))

    @mcp.tool()
    @telemetry_tool("verify_spec")
    def verify_spec(ctx: Context, spec: dict | None = None, job_id: str = "default") -> str:
        """Evaluate the locked spec. Returns per-assertion pass/fail, measured
        values, error amounts, and an overall gate.

        Call with no spec argument so the locked document is used. If spec is
        passed and its hash differs from the lock, the gate is "drift" and the
        new document is not evaluated. gate is "pass", "fail", "drift", or
        "unlocked". ok is true only when gate is pass. A builder must not treat
        drift or an unlocked spec as success.

        Measurements come from Blender. Overlap volume is replaced with
        manifold3d when that package is importable, and distance / contact area
        with trimesh when that package is importable. Otherwise the Blender
        bmesh/BVH and boolean fallback is the measurement.
        """
        locked, record, error = _locked_spec(job_id)
        if error:
            return _json(error)
        if spec is not None:
            cleaned, rejected = _prepare_spec(spec)
            if rejected:
                rejected["gate"] = "fail"
                rejected["job_id"] = job_id
                rejected["spec_hash"] = record.get("spec_hash")
                return _json(rejected)
            submitted = spec_hash(cleaned)
            if submitted != record.get("spec_hash"):
                return _json({
                    "ok": False,
                    "gate": "drift",
                    "error": "specification_drift",
                    "job_id": job_id,
                    "spec_hash": record.get("spec_hash"),
                    "submitted_hash": submitted,
                    "algorithm": SPEC_HASH_ALG,
                    "message": (
                        "The submitted spec does not match the locked spec. "
                        "Requirements were not changed. Call verify_spec without a spec "
                        "to evaluate the locked document."
                    ),
                    "assertions": [],
                    "relations": [],
                })
        names, pairs, needs_all = _spec_work(locked)
        if locked.get("zones"):
            zone_state = record.get("zone_state") if isinstance(record.get("zone_state"), dict) else {}
            active = zone_by_id(locked, zone_state.get("active"))
            acceptance = (active or {}).get("acceptance") if isinstance(active, dict) else None
            if isinstance(acceptance, dict) and (acceptance.get("assertions") or acceptance.get("relations")):
                extra_names, extra_pairs, extra_all = _spec_work({
                    "assertions": acceptance.get("assertions") or [],
                    "relations": acceptance.get("relations") or [],
                })
                for name in extra_names:
                    if name not in names:
                        names.append(name)
                known_pairs = {(item["a"], item["b"]) for item in pairs}
                for pair in extra_pairs:
                    key = (pair["a"], pair["b"])
                    if key not in known_pairs and (key[1], key[0]) not in known_pairs:
                        pairs.append(pair)
                        known_pairs.add(key)
                needs_all = needs_all or extra_all
        floating_names: list[str] = []
        for relation in locked.get("relations") or []:
            if relation.get("type") != "no_floating":
                continue
            if relation.get("objects"):
                floating_names.extend(relation["objects"])
            else:
                needs_all = True
        include_mesh = bool(_external_available())
        if not names and not pairs and not needs_all:
            batch = {"objects": {}, "fits": []}
        else:
            batch = call("measure_batch", {
            "objects": names,
            "pairs": pairs,
            "contact_tol": 1e-5,
            "include_mesh": include_mesh,
            "all_meshes": needs_all,
        })
        if batch.get("error") and "objects" not in batch:
            return _json({
                "ok": False,
                "gate": "fail",
                "error": batch["error"],
                "job_id": job_id,
                "spec_hash": record.get("spec_hash"),
            })
        reports = batch.get("objects") or {}
        if needs_all:
            for name in reports:
                if name not in names:
                    names.append(name)
        fit_rows = []
        meshes = batch.get("meshes") or {}
        have = set(names)
        if needs_all:
            have.update(name for name, report in reports.items() if not (report or {}).get("error"))
        wanted = {(pair["a"], pair["b"]) for pair in pairs}
        for relation in locked.get("relations") or []:
            if relation.get("type") != "no_floating":
                continue
            group = list(relation["objects"]) if relation.get("objects") else sorted(
                name for name in have if not (reports.get(name) or {}).get("error")
            )
            if len(group) > MAX_FLOATING_OBJECTS:
                continue
            for left, right in itertools.combinations(group, 2):
                wanted.add((left, right))
        existing = {(row.get("a"), row.get("b")) for row in (batch.get("fits") or [])}
        missing_pairs = [pair for pair in wanted if pair not in existing and (pair[1], pair[0]) not in existing]
        if missing_pairs:
            extra = call("measure_batch", {
                "objects": sorted({name for pair in missing_pairs for name in pair}),
                "pairs": [{"a": a, "b": b} for a, b in missing_pairs],
                "contact_tol": 1e-5,
                "include_mesh": include_mesh,
                "all_meshes": False,
            })
            for name, report in (extra.get("objects") or {}).items():
                reports.setdefault(name, report)
            meshes.update(extra.get("meshes") or {})
            batch_fits = list(batch.get("fits") or []) + list(extra.get("fits") or [])
        else:
            batch_fits = list(batch.get("fits") or [])
        for fit in batch_fits:
            if not isinstance(fit, dict):
                continue
            refined = refine_fit(fit, meshes if include_mesh else None, 1e-5)
            refined.pop("meshes", None)
            fit_rows.append(refined)
        verdict = evaluate_spec(locked, reports, fit_rows)
        acceptance_report = None
        acceptance_ok = True
        zone_report = None
        if locked.get("zones"):
            state = record.get("zone_state") if isinstance(record.get("zone_state"), dict) else {}
            if not state.get("armed"):
                arm_job(job_id)
                _locked_again, record, _lock_error = _locked_spec(job_id)
                state = record.get("zone_state") if isinstance(record, dict) and isinstance(record.get("zone_state"), dict) else {}
            zone = zone_by_id(locked, state.get("active"))
            acceptance = (zone or {}).get("acceptance") if isinstance(zone, dict) else None
            if isinstance(acceptance, dict) and (acceptance.get("assertions") or acceptance.get("relations")):
                acceptance_report = evaluate_spec(
                    {
                        "assertions": acceptance.get("assertions") or [],
                        "relations": acceptance.get("relations") or [],
                    },
                    reports,
                    fit_rows,
                )
                acceptance_ok = bool(acceptance_report.get("ok"))
            audit = call("zone_audit", {})
            invariants = tier1_problems(audit if isinstance(audit, dict) else None)
            if audit.get("error") and not audit.get("armed"):
                invariants = {
                    "ok": False,
                    "problems": [str(audit.get("error"))],
                    "frozen_violation": False,
                    "restore": False,
                }
            restored = None
            if not invariants["ok"] and invariants.get("restore") and state.get("checkpoint"):
                restored = call("restore", {"name": state["checkpoint"]})
            passed = bool(verdict["ok"] and acceptance_ok and invariants["ok"])
            advanced_to = None
            finished_checkpoint = state.get("checkpoint")
            if passed:
                new_state = advance_zone(locked, state)
                note_names = list(audit.get("new_objects") or []) if isinstance(audit, dict) else []
                new_state["new_objects_created"] = len(note_names)
                new_state["created_names"] = note_names
                _save_zone_state(job_id, new_state)
                if new_state.get("active"):
                    armed_next = arm_job(job_id)
                    advanced_to = new_state.get("active")
                else:
                    armed_next = {"armed": False, "active_zone": None, "complete": True}
                state = new_state
            else:
                if isinstance(audit, dict):
                    created = list(audit.get("new_objects") or [])
                    state["new_objects_created"] = len(created)
                    state["created_names"] = created
                    _save_zone_state(job_id, state)
                armed_next = None
            gate = "pass" if passed else "fail"
            zone_report = {
                "active_zone": None if not isinstance(zone, dict) else zone.get("id"),
                "signed_off": state.get("signed_off") or [],
                "checkpoint": finished_checkpoint or (invariants.get("checkpoint") if isinstance(invariants, dict) else None),
                "invariants": invariants,
                "acceptance": None if acceptance_report is None else {
                    "ok": acceptance_report.get("ok"),
                    "passed": acceptance_report.get("passed"),
                    "failed": acceptance_report.get("failed"),
                    "assertions": acceptance_report.get("assertions"),
                    "relations": acceptance_report.get("relations"),
                },
                "restored": None if not isinstance(restored, dict) else {
                    "ok": restored.get("ok"),
                    "name": restored.get("name"),
                    "restored_count": len(restored.get("restored") or []),
                },
                "advanced_to": advanced_to,
                "next_zone": armed_next,
                "ladder": ladder(zone if isinstance(zone, dict) else None, tier1_passed=passed),
            }
            if not passed and finished_checkpoint:
                zone_report["restore_checkpoint"] = finished_checkpoint
        else:
            passed = bool(verdict["ok"])
            gate = "pass" if passed else "fail"
        return _json({
            "ok": passed,
            "gate": gate,
            "job_id": job_id,
            "spec_hash": record.get("spec_hash"),
            "algorithm": SPEC_HASH_ALG,
            "locked_at": record.get("locked_at"),
            "units": "blender_units",
            "passed": verdict["passed"],
            "failed": verdict["failed"],
            "assertions": verdict["assertions"],
            "relations": verdict["relations"],
            "engines": _external_available() or ["bmesh_bvh"],
            "zone": zone_report,
        })

    @mcp.tool()
    @telemetry_tool("check_fit")
    def check_fit(ctx: Context, a: str, b: str, contact_tol: float = 1e-5) -> str:
        """Interference and clearance between two objects.

        Returns interference (bool), overlap volume, minimum surface distance
        (negative when penetrating), contact area, containment
        (separate, overlap, a_in_b, b_in_a, mutual), and directional gap along
        world X/Y/Z. A positive directional gap is separation of the projected
        intervals; a negative gap is overlap along that axis.

        Uses manifold3d for the overlap volume and trimesh for distance and
        contact when those packages import in the MCP server. Otherwise Blender's
        boolean (MANIFOLD solver when the addon has it, else EXACT) plus a bmesh
        BVH. The scene is not modified.
        """
        include_mesh = bool(_external_available())
        raw = call("check_fit", {
            "a": a,
            "b": b,
            "contact_tol": contact_tol,
            "include_mesh": include_mesh,
        })
        meshes = raw.pop("meshes", None)
        if raw.get("error") and "overlap_volume" not in raw and "nearest_distance" not in raw:
            return _json(raw)
        refined = refine_fit(raw, meshes, contact_tol)
        return _json(_strip_payload(refined))

    @mcp.tool()
    @telemetry_tool("csg")
    def csg(ctx: Context, ops: list[dict]) -> str:
        """Apply manifold-checked boolean operations.

        Each op is {"operation": "UNION"|"DIFFERENCE"|"INTERSECT", "target", "tool",
        "delete_tool"?}. Operands must be watertight (no boundary or non-manifold
        edges) before the boolean. The solver is MANIFOLD when this Blender has
        it, otherwise EXACT, and FLOAT/FAST only when nothing else exists. The
        result must also be manifold. On any failure the scene is left unchanged
        (rolled_back true, scene_modified false), including when an earlier op
        in the batch would have succeeded. Checkpoint first if a later verify
        should be able to undo a boolean that succeeded.

        Booleans run in world space on evaluated meshes, then the result is
        written back in the target's local space and its modifiers are cleared
        because they were baked. delete_tool defaults to false.
        """
        if not isinstance(ops, list) or not ops:
            return _json({"ok": False, "scene_modified": False, "rolled_back": False, "error": "ops must be a non-empty list"})
        named = []
        for op in ops:
            if isinstance(op, dict):
                target = op.get("target") or op.get("object")
                if isinstance(target, str):
                    named.append(target)
                if op.get("delete_tool"):
                    tool_name = op.get("tool") or op.get("operand")
                    if isinstance(tool_name, str):
                        named.append(tool_name)
        blocked = zone_mutation_error("csg", named)
        if blocked:
            return _json({"ok": False, "scene_modified": False, "rolled_back": False, "error": blocked, "zone_rejected": True})
        return _json(call("csg", {"ops": ops}))

    @mcp.tool()
    @telemetry_tool("checkpoint")
    def checkpoint(ctx: Context, name: str) -> str:
        """Snapshot every scene object's mesh, transform, and modifiers under name.

        Hidden datablocks (names starting with .mcp_ckpt_) hold the copy. They
        are not linked into the view. Restore puts the scene back, including
        deleting objects created after the snapshot and recreating deleted ones.
        Overwriting a name frees the previous snapshot. Snapshots live in this
        Blender session; quitting Blender drops them. Call this before a risky
        edit so a failed verify can restore.
        """
        return _json(call("checkpoint", {"name": name}))

    @mcp.tool()
    @telemetry_tool("restore")
    def restore(ctx: Context, name: str) -> str:
        """Roll the scene back to checkpoint(name). Does not delete the snapshot,
        so the same restore can be repeated. Unknown names leave the scene as it is.
        """
        return _json(call("restore", {"name": name}))

    @mcp.tool()
    @telemetry_tool("printability")
    def printability(
        ctx: Context,
        obj: str,
        process: str = "fdm",
        orientation: str = "current",
        bed_mm: list[float] | None = None,
        min_wall_mm: float | None = None,
        overhang_deg: float = 45.0,
    ) -> str:
        """Deterministic design-for-manufacture report. Does not move the object.

        process is fdm, sla, or sls (default beds 250×210×210, 150×150×200,
        165×165×300 mm). orientation is "current", "min_height" (the 24
        axis-aligned rotations, shortest height, then most bed contact), or
        "rx,ry,rz" Euler degrees. bed_mm and min_wall_mm override the profile.

        Returns manifold status, shell count, overhang area percentage strictly
        above overhang_deg (default 45) from vertical with the worst face
        indices, bed-contact area at the build plate, thin-wall warnings, and
        whether the oriented AABB fits the bed (including a 90° yaw). Lengths
        in this report are millimetres.

        When prusa-slicer is on PATH, also runs `prusa-slicer --info` and a
        headless `--export-gcode` dry run and includes exit codes, warnings,
        and estimated print time. If the slicer is missing, the geometric
        report is unchanged and slicer.available is false with a note.
        """
        raw = call("printability", {
            "obj": obj,
            "process": process,
            "orientation": orientation,
            "bed_mm": bed_mm,
            "min_wall_mm": min_wall_mm,
            "overhang_deg": overhang_deg,
        })
        encoded = raw.pop("stl_base64", None)
        if encoded and not raw.get("error"):
            try:
                raw["slicer"] = run_prusa_slicer(base64.b64decode(encoded))
            except Exception as exc:
                raw["slicer"] = {
                    "available": False,
                    "note": f"The mesh was exported but the slicer step failed ({exc}). Geometric checks are unaffected.",
                }
        elif "slicer" not in raw and not raw.get("error"):
            raw["slicer"] = {
                "available": False,
                "note": raw.get("slicer_note") or (
                    "No STL was produced for slicing. Geometric DfAM checks above are still valid."
                ),
            }
        raw.pop("slicer_note", None)
        return _json(_strip_payload(raw))

    @mcp.tool()
    @telemetry_tool("repair_mesh")
    def repair_mesh(
        ctx: Context,
        obj: str,
        weld_distance: float = 1e-6,
        max_hole_edges: int = 8,
        tolerance: float = 1e-3,
        absolute_tolerance: float = 1e-7,
    ) -> str:
        """Conservative mesh repair: weld coincident vertices, recalculate
        outward normals, and fill boundary loops of at most max_hole_edges
        (capped at 32).

        The candidate is discarded and the object is left untouched when any
        world-AABB dimension or the volume shifts by more than `tolerance`
        (relative) or `absolute_tolerance` (Blender units). This never remeshes,
        voxelizes, or decimates. accepted is false when the repair is rejected.
        weld_distance is also refused when it exceeds the tolerance band of the
        part's diagonal, so a large weld cannot silently collapse a wall.
        """
        blocked = zone_mutation_error("repair_mesh", [obj])
        if blocked:
            return _json({"ok": False, "accepted": False, "error": blocked, "zone_rejected": True})
        return _json(call("repair_mesh", {
            "obj": obj,
            "weld_distance": weld_distance,
            "max_hole_edges": max_hole_edges,
            "tolerance": tolerance,
            "absolute_tolerance": absolute_tolerance,
        }))

    @mcp.tool()
    @telemetry_tool("views")
    def views(
        ctx: Context,
        preset: str = "front",
        obj: str | None = None,
        max_size: int = 768,
        section_offset: float | None = None,
    ) -> CallToolResult:
        """Fixed orthographic views with the camera pose attached.

        preset is front, right, top, isometric, section_x, section_y, section_z,
        or all (those seven, in that order). Isometric is orthographic, not
        perspective. Section presets bisect a copy on the midplane (or
        section_offset in world units along that axis) and look at the cut.
        The scene is not modified. Viewport grid, floor, and axis overlays are
        turned off for the capture and restored afterward; no grid is drawn.

        Each view's metadata includes location, rotation (XYZ euler radians and
        degrees, and quaternion wxyz), look direction, up vector, projection
        ORTHO, and ortho_scale. obj frames that object and its children;
        omit it to frame every visible mesh.
        """
        if preset not in VIEW_PRESETS:
            message = f"Unknown preset {preset!r}. Use one of: {', '.join(VIEW_PRESETS)}."
            return CallToolResult(content=[TextContent(type="text", text=message)], isError=True)
        raw = call("capture_views", {
            "preset": preset,
            "obj": obj,
            "max_size": int(max_size),
            "section_offset": section_offset,
        })
        if raw.get("error") and not raw.get("views"):
            return CallToolResult(
                content=[TextContent(type="text", text=_json(raw))],
                isError=True,
            )
        content = []
        public_views = []
        for view in raw.get("views") or []:
            encoded = view.pop("png_base64", None) if isinstance(view, dict) else None
            public_views.append(view)
            if not encoded:
                continue
            try:
                content.append(_png(base64.b64decode(encoded)))
            except Exception as exc:
                view["image_error"] = str(exc)
        raw["views"] = public_views
        raw["image_order"] = [
            view.get("preset")
            for view in public_views
            if not view.get("error") and not view.get("image_error")
        ]
        raw["overlay_grid"] = False
        text = _json(raw)
        content.append(TextContent(type="text", text=text))
        if not any(getattr(block, "type", None) == "image" for block in content):
            return CallToolResult(content=content, isError=True)
        return CallToolResult(content=content, structuredContent={
            "preset": raw.get("preset"),
            "image_order": raw.get("image_order"),
            "overlay_grid": False,
            "views": [
                {key: value for key, value in view.items() if key != "png_base64"}
                for view in public_views
            ],
        })
