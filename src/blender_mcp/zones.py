# SPDX-License-Identifier: GPL-3.0-or-later
# Part of MCP for Blender.
# Original work Copyright (C) Siddharth Ahuja, licensed under GPL-3.0-or-later.
# See LICENSE and the copyright notice in addon.py.

"""Single-zone scope for a locked spec.

A zoned spec is an ordered queue. One zone is active. Its target names or
globs may be edited; every other object is frozen. Runtime progress (which
zone is active, the checkpoint, scope-change proposals) lives beside the
hashed document, so a builder cannot rewrite the spec by advancing a zone.
"""

from __future__ import annotations

import fnmatch
import re
from typing import Any

ZONE_STATUSES = ("pending", "active", "signed_off")
FROZEN_ALL = "ALL_OTHERS"
_ZONE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# Tools that name the objects they change. execute_blender_code is enforced
# in the addon after the script runs, because its targets are not arguments.
NAMED_MUTATIONS = {
    "deform_lattice",
    "edit_panel",
    "loft_profile",
    "csg",
    "repair_mesh",
    "normalize_scene",
}


def _problems_for_acceptance(acceptance: Any, where: str) -> list[str]:
    """Validate a zone acceptance block without importing verification (cycle)."""
    if acceptance is None:
        return []
    if not isinstance(acceptance, dict):
        return [f"{where}.acceptance must be an object"]
    problems = []
    assertions = acceptance.get("assertions", [])
    relations = acceptance.get("relations", [])
    if assertions is None:
        assertions = []
    if relations is None:
        relations = []
    if not isinstance(assertions, list) or not isinstance(relations, list):
        return [f"{where}.acceptance assertions and relations must be arrays"]
    # Shape only. Metric and op checks run through validate_spec on the parent,
    # which re-validates each acceptance block with the shared assertion rules.
    for index, assertion in enumerate(assertions):
        if not isinstance(assertion, dict):
            problems.append(f"{where}.acceptance.assertions[{index}] must be an object")
    for index, relation in enumerate(relations):
        if not isinstance(relation, dict):
            problems.append(f"{where}.acceptance.relations[{index}] must be an object")
    return problems


def validate_zone_queue(zones: Any) -> list[str]:
    """Problems in a zones array. An absent queue is valid (flat specs)."""
    if zones is None:
        return []
    if not isinstance(zones, list):
        return ["zones must be an array"]
    if not zones:
        return ["zones must list at least one zone"]
    problems: list[str] = []
    seen = set()
    active = 0
    for index, zone in enumerate(zones):
        where = f"zones[{index}]"
        if not isinstance(zone, dict):
            problems.append(f"{where} must be an object")
            continue
        zone_id = zone.get("id")
        if not isinstance(zone_id, str) or not _ZONE_ID.match(zone_id):
            problems.append(f"{where}.id must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$")
        elif zone_id in seen:
            problems.append(f"{where}.id {zone_id!r} is duplicated")
        else:
            seen.add(zone_id)
        status = zone.get("status", "pending")
        if status not in ZONE_STATUSES:
            problems.append(f"{where}.status must be one of: {', '.join(ZONE_STATUSES)}")
        elif status == "active":
            active += 1
        targets = zone.get("target_objects")
        if (
            not isinstance(targets, list)
            or not targets
            or not all(isinstance(item, str) and item.strip() for item in targets)
        ):
            problems.append(f"{where}.target_objects must be a non-empty list of names or globs")
        frozen = zone.get("frozen_objects", FROZEN_ALL)
        if frozen != FROZEN_ALL and not (
            isinstance(frozen, list) and all(isinstance(item, str) and item.strip() for item in frozen)
        ):
            problems.append(f"{where}.frozen_objects must be {FROZEN_ALL!r} or a list of names or globs")
        if "no_new_objects" in zone and not isinstance(zone.get("no_new_objects"), bool):
            problems.append(f"{where}.no_new_objects must be a boolean")
        allowed = zone.get("allowed_new_objects")
        if allowed is not None:
            if not isinstance(allowed, dict):
                problems.append(f"{where}.allowed_new_objects must be an object with count and names")
            else:
                count = allowed.get("count")
                if count is not None and (
                    isinstance(count, bool) or not isinstance(count, int) or count < 0 or count > 64
                ):
                    problems.append(f"{where}.allowed_new_objects.count must be an integer from 0 to 64")
                names = allowed.get("names")
                if names is not None and not (
                    isinstance(names, list) and all(isinstance(item, str) and item.strip() for item in names)
                ):
                    problems.append(f"{where}.allowed_new_objects.names must be a list of object names")
        tools = zone.get("allowed_tools")
        if tools is not None and not (
            isinstance(tools, list) and all(isinstance(item, str) and item.strip() for item in tools)
        ):
            problems.append(f"{where}.allowed_tools must be a list of tool names")
        if "reference_diff" in zone and zone["reference_diff"] is not None and not isinstance(
            zone["reference_diff"], str
        ):
            problems.append(f"{where}.reference_diff must be a string")
        if "camera_crop" in zone and zone["camera_crop"] is not None and not isinstance(zone["camera_crop"], dict):
            problems.append(f"{where}.camera_crop must be an object")
        axis = zone.get("symmetry_axis")
        if axis is not None and axis not in ("x", "y", "z"):
            problems.append(f"{where}.symmetry_axis must be x, y, or z")
        problems.extend(_problems_for_acceptance(zone.get("acceptance"), where))
    if active > 1:
        problems.append("only one zone may have status active")
    return problems


def new_object_budget(zone: dict) -> tuple[int, list[str]]:
    """How many new objects this zone allows, and which names are declared.

    no_new_objects defaults to true. A count or a name list is the only way
    to introduce an object. An explicit no_new_objects false with neither a
    count nor names still allows nothing: the names have to be declared.
    """
    spec = zone.get("allowed_new_objects") or {}
    if not isinstance(spec, dict):
        spec = {}
    names = [str(item) for item in (spec.get("names") or [])]
    if spec.get("count") is not None:
        count = int(spec["count"])
    elif names:
        count = len(names)
    else:
        count = 0
    if zone.get("no_new_objects", True) and spec.get("count") is None and not names:
        count = 0
    return count, names


def name_matches(name: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if name == pattern or fnmatch.fnmatchcase(name, pattern):
            return True
    return False


def zone_by_id(spec: dict, zone_id: str | None) -> dict | None:
    if not zone_id:
        return None
    for zone in spec.get("zones") or []:
        if isinstance(zone, dict) and zone.get("id") == zone_id:
            return zone
    return None


def initial_zone_state(spec: dict) -> dict | None:
    """Runtime progress for a newly locked zoned spec. Flat specs return None."""
    zones = spec.get("zones") or []
    if not zones:
        return None
    signed = [zone["id"] for zone in zones if zone.get("status") == "signed_off"]
    active = next((zone["id"] for zone in zones if zone.get("status") == "active"), None)
    if active is None:
        active = next((zone["id"] for zone in zones if zone["id"] not in signed), None)
    return {
        "active": active,
        "signed_off": signed,
        "checkpoint": None,
        "armed": False,
        "allowed_resolved": [],
        "new_objects_created": 0,
        "created_names": [],
        "scope_requests": [],
    }


def format_banner(zone_id: str, allowed: list[str], new_objects: int) -> str:
    shown = list(allowed)[:8]
    text = ", ".join(shown)
    if len(allowed) > len(shown):
        text = f"{text}, +{len(allowed) - len(shown)}" if text else f"+{len(allowed)}"
    return f"ACTIVE {zone_id} | allowed: [{text}] | new_objects: {int(new_objects)}"


def mutation_error(
    zone: dict | None,
    tool: str,
    object_names: list[str] | None = None,
    *,
    creates_names: list[str] | None = None,
    creates_count: int = 0,
) -> str | None:
    """Reject an edit that leaves the active zone. None means the edit may run."""
    if zone is None:
        return None
    allowed_tools = zone.get("allowed_tools")
    if isinstance(allowed_tools, list) and allowed_tools and tool not in allowed_tools:
        return (
            f"Tool {tool} is outside active zone {zone['id']}. "
            f"Allowed tools: {', '.join(allowed_tools)}. "
            "request_scope_change records a proposal; it does not change the lock."
        )
    patterns = [item for item in (zone.get("target_objects") or []) if isinstance(item, str)]
    budget, declared = new_object_budget(zone)
    editable = list(patterns) + list(declared)
    for name in object_names or []:
        if not name or name == "*":
            continue
        if name_matches(name, editable):
            continue
        return (
            f"Object {name!r} is frozen in active zone {zone['id']}. "
            f"Allowed targets: {patterns}. "
            "request_scope_change can propose a different zone."
        )
    creating = list(creates_names or [])
    if not creating and creates_count:
        creating = [f"new-{index}" for index in range(creates_count)]
    if not creating:
        return None
    if budget <= 0 and not declared:
        return (
            f"Active zone {zone['id']} does not allow new objects. "
            "Declare allowed_new_objects with the names the reference needs, "
            "or request_scope_change. Do not add a part the reference does not show."
        )
    for name in creates_names or []:
        if declared and not name_matches(name, declared):
            return (
                f"New object {name!r} is not declared in allowed_new_objects "
                f"for zone {zone['id']} ({declared})."
            )
    if len(creates_names or []) > budget or creates_count > budget:
        return (
            f"Active zone {zone['id']} allows {budget} new object"
            f"{'' if budget == 1 else 's'}."
        )
    return None


def normalize_touches_frozen(zone: dict | None, mesh_names: list[str] | None = None) -> str | None:
    """normalize_scene moves every mesh. Reject it when any mesh is frozen.

    An empty name list means the caller does not know the scene yet, so the
    edit is rejected unless the zone explicitly targets every object.
    """
    if zone is None:
        return None
    patterns = [item for item in (zone.get("target_objects") or []) if isinstance(item, str)]
    if any(pattern == "*" for pattern in patterns):
        return mutation_error(zone, "normalize_scene", [])
    if not mesh_names:
        return (
            f"normalize_scene would move frozen objects in zone {zone['id']}. "
            "Scale the whole scene before the first zone is armed."
        )
    frozen = [name for name in mesh_names if not name_matches(name, patterns)]
    if not frozen:
        return mutation_error(zone, "normalize_scene", mesh_names)
    sample = ", ".join(frozen[:6])
    extra = "" if len(frozen) <= 6 else f" (+{len(frozen) - 6})"
    return (
        f"normalize_scene would move frozen objects in zone {zone['id']}: {sample}{extra}. "
        "Scale the whole scene before the first zone is armed."
    )


def camera_arguments(zone: dict | None) -> dict[str, Any]:
    """compare_views arguments for tier 2, taken from the zone's camera_crop."""
    if not zone:
        return {}
    crop = zone.get("camera_crop")
    if not isinstance(crop, dict):
        crop = {}
    args: dict[str, Any] = {}
    for key in (
        "ref_crop",
        "target_bbox",
        "objects",
        "azimuth_deg",
        "elevation_deg",
        "lens_mm",
        "camera_direction",
        "projection",
        "preset",
        "shading",
    ):
        if key in crop and crop[key] is not None:
            args[key] = crop[key]
    if zone.get("target_objects") and "objects" not in args:
        # Globs are resolved in Blender; pass the patterns only when they are exact names.
        exact = [item for item in zone["target_objects"] if "*" not in item and "?" not in item and "[" not in item]
        if exact:
            args["objects"] = exact
    return args


def advance_zone(spec: dict, state: dict) -> dict:
    """Sign off the active zone and activate the next pending one.

    Returns a new state. The hashed spec is not modified.
    """
    signed = list(state.get("signed_off") or [])
    active = state.get("active")
    if active and active not in signed:
        signed.append(active)
    nxt = None
    for zone in spec.get("zones") or []:
        zone_id = zone.get("id")
        if zone_id and zone_id not in signed:
            nxt = zone_id
            break
    return {
        "active": nxt,
        "signed_off": signed,
        "checkpoint": None,
        "armed": False,
        "allowed_resolved": [],
        "new_objects_created": 0,
        "created_names": [],
        "scope_requests": list(state.get("scope_requests") or []),
    }


def tier1_problems(audit: dict | None) -> dict[str, Any]:
    """Turn an addon zone_audit payload into the tier-1 invariant result."""
    if not isinstance(audit, dict):
        return {
            "ok": False,
            "problems": ["zone audit did not return a report"],
            "frozen_violation": False,
            "restore": False,
        }
    if audit.get("error") and not audit.get("armed", True):
        return {
            "ok": False,
            "problems": [str(audit.get("error"))],
            "frozen_violation": False,
            "restore": False,
        }
    problems = []
    frozen = list(audit.get("frozen_changed") or [])
    missing = list(audit.get("missing_frozen") or [])
    illegal = list(audit.get("illegal_new_objects") or [])
    faults = list(audit.get("faults_worse") or [])
    symmetry = list(audit.get("symmetry_drift") or [])
    if frozen:
        problems.append("frozen objects changed: " + ", ".join(map(str, frozen[:12])))
    if missing:
        problems.append("frozen objects missing: " + ", ".join(map(str, missing[:12])))
    if illegal:
        problems.append("new objects are not in this zone: " + ", ".join(map(str, illegal[:12])))
    for fault in faults:
        if isinstance(fault, dict):
            problems.append(
                f"{fault.get('name')} {fault.get('metric')} rose from {fault.get('before')} to {fault.get('after')}"
            )
        else:
            problems.append(str(fault))
    if symmetry:
        problems.append("symmetry drifted: " + ", ".join(map(str, symmetry[:12])))
    frozen_violation = bool(frozen or missing or illegal)
    return {
        "ok": not problems,
        "problems": problems,
        "frozen_violation": frozen_violation,
        "restore": frozen_violation,
        "checkpoint": audit.get("checkpoint"),
        "new_objects": list(audit.get("new_objects") or []),
        "object_count": audit.get("object_count"),
    }


def ladder(zone: dict | None, *, tier1_passed: bool) -> dict[str, Any]:
    """The 3-tier loop the builder runs for this zone."""
    visual = {
        "tier": 2,
        "name": "cropped_viewpoint",
        "tool": "compare_views",
        "arguments": {
            **camera_arguments(zone),
            "depth": True,
        },
        "purpose": (
            "Frame this zone beside the cropped reference and correct the silhouette "
            "and surface flow before leaving the zone."
        ),
    }
    context = {
        "tier": 3,
        "name": "multi_angle",
        "tools": ["views", "look"],
        "arguments": {"preset": "all"},
        "purpose": (
            "Zoom out across neighboring zones when the crop misses whole-body "
            "proportions or the matched camera fails."
        ),
    }
    return {
        "tier": 1,
        "name": "invariants",
        "passed": tier1_passed,
        "checks": ["frozen_hashes", "object_count", "new_objects", "manifold_baseline", "symmetry"],
        "next": visual if tier1_passed else {
            "tier": 1,
            "name": "restore",
            "tool": "restore",
            "purpose": "Frozen or invariant failure. Restore the zone checkpoint and edit again.",
        },
        "fallback": context,
    }
