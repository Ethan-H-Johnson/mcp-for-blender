"""One active zone, a hash that the builder cannot rewrite, and a recorded scope change."""

from __future__ import annotations

import json

import pytest

from blender_mcp import verification
from blender_mcp.zones import (
    advance_zone,
    format_banner,
    initial_zone_state,
    mutation_error,
    tier1_problems,
    validate_zone_queue,
)


def _zone_spec():
    return {
        "zones": [
            {
                "id": "zone_01_front",
                "target_objects": ["Bumper*", "Grille"],
                "frozen_objects": "ALL_OTHERS",
                "reference_diff": "the lower edge sits higher in the photo",
                "no_new_objects": True,
                "camera_crop": {"azimuth_deg": 10, "elevation_deg": 5, "ref_crop": [0.2, 0.4, 0.8, 0.9]},
                "acceptance": {
                    "assertions": [
                        {"object": "Grille", "metric": "manifold", "op": "==", "value": 1},
                    ],
                },
            },
            {
                "id": "zone_02_rear",
                "target_objects": ["Rear*"],
                "allowed_new_objects": {"count": 1, "names": ["MCP_Loft"]},
                "no_new_objects": False,
            },
        ],
    }


@pytest.fixture
def lock_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("BLENDER_MCP_SPEC_LOCK_DIR", str(tmp_path))
    return tmp_path


def test_flat_specs_stay_valid_and_a_second_document_drifts(lock_dir):
    spec = {"assertions": [{"object": "Cube", "metric": "dimension_x", "op": "==", "value": 1.0}]}
    first = verification.lock_spec_document(spec, "job-a")
    assert first["ok"] and first["zone_count"] == 0 and first["active_zone"] is None
    other = verification.lock_spec_document(
        {"assertions": [{"object": "Cube", "metric": "dimension_x", "op": "==", "value": 2.0}]},
        "job-a",
    )
    assert other["error"] == "specification_drift"
    assert other["spec_hash"] == first["spec_hash"]


def test_only_one_zone_starts_active_and_the_hash_ignores_runtime(lock_dir):
    spec = _zone_spec()
    locked = verification.lock_spec_document(spec, "body")
    assert locked["ok"]
    assert locked["active_zone"] == "zone_01_front"
    stored = json.loads((lock_dir / "spec-locks.json").read_text())
    state = stored["jobs"]["body"]["zone_state"]
    assert state["active"] == "zone_01_front"
    assert state["armed"] is False
    canonical = json.loads(stored["jobs"]["body"]["canonical"])
    assert canonical["zones"][0].get("status", "pending") == "pending"
    again = verification.lock_spec_document(spec, "body")
    assert again["idempotent"] and again["spec_hash"] == locked["spec_hash"]
    assert "two zones" not in json.dumps(validate_zone_queue(spec["zones"]))


def test_a_second_active_zone_is_rejected():
    spec = _zone_spec()
    spec["zones"][0]["status"] = "active"
    spec["zones"][1]["status"] = "active"
    problems = verification.validate_spec(spec)
    assert any("only one zone" in item for item in problems)


def test_mutation_guard_blocks_frozen_names_and_undeclared_parts():
    zone = _zone_spec()["zones"][0]
    assert mutation_error(zone, "edit_panel", ["Grille"]) is None
    assert mutation_error(zone, "edit_panel", ["Bumper.L"]) is None
    frozen = mutation_error(zone, "deform_lattice", ["Wheel.L"])
    assert frozen and "frozen" in frozen
    created = mutation_error(zone, "loft_profile", creates_names=["MCP_Loft"])
    assert created and "does not allow new objects" in created
    rear = _zone_spec()["zones"][1]
    assert mutation_error(rear, "loft_profile", creates_names=["MCP_Loft"]) is None
    assert mutation_error(rear, "loft_profile", creates_names=["Spoiler"])


def test_scope_change_records_a_proposal_and_keeps_the_hash(lock_dir):
    locked = verification.lock_spec_document(_zone_spec(), "body")
    recorded = verification.record_scope_request("body", "zone_02_rear", "the photo also shows the rear edge")
    assert recorded["ok"] and recorded["rewritten"] is False
    assert recorded["spec_hash"] == locked["spec_hash"]
    stored = json.loads((lock_dir / "spec-locks.json").read_text())
    assert stored["jobs"]["body"]["spec_hash"] == locked["spec_hash"]
    assert stored["jobs"]["body"]["zone_state"]["scope_requests"][0]["zone"] == "zone_02_rear"
    assert verification.active_zone_banner().startswith("ACTIVE zone_01_front | allowed: [")


def test_pass_signs_off_the_zone_and_arms_the_next_in_memory():
    spec = _zone_spec()
    state = initial_zone_state(spec)
    nxt = advance_zone(spec, state)
    assert nxt["signed_off"] == ["zone_01_front"]
    assert nxt["active"] == "zone_02_rear"
    assert nxt["armed"] is False
    done = advance_zone(spec, nxt)
    assert done["active"] is None
    assert done["signed_off"] == ["zone_01_front", "zone_02_rear"]


def test_tier1_restore_is_for_frozen_violations():
    clean = tier1_problems({
        "armed": True,
        "frozen_changed": [],
        "missing_frozen": [],
        "illegal_new_objects": [],
        "faults_worse": [],
        "symmetry_drift": [],
        "checkpoint": "zone-zone_01_front",
    })
    assert clean["ok"] and clean["restore"] is False
    dirty = tier1_problems({
        "armed": True,
        "frozen_changed": ["Hood"],
        "checkpoint": "zone-zone_01_front",
    })
    assert dirty["ok"] is False and dirty["frozen_violation"] and dirty["restore"]
    seam = tier1_problems({
        "armed": True,
        "faults_worse": [{"name": "Grille", "metric": "boundary_edges", "before": 0, "after": 4}],
    })
    assert seam["ok"] is False and seam["restore"] is False


def test_banner_lists_the_allowance_and_new_object_count():
    line = format_banner("zone_01_front_bumper", ["Bumper", "Grille"], 0)
    assert line == "ACTIVE zone_01_front_bumper | allowed: [Bumper, Grille] | new_objects: 0"
