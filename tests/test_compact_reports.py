"""normalize_scene and inspect_parts stay inside a client tool-result budget."""

from __future__ import annotations

import json

from blender_mcp.surface_math import compact_inspect_report, compact_normalize_report


def _fat_inspect(count=399, limit=25):
    parts = []
    pairs = []
    for index in range(count):
        parts.append({
            "name": "BodyMesh_%03d_very_long_imported_name" % index,
            "parent": "Root",
            "materials": [{"slot": 0, "name": "Paint_%02d" % (index % 40)}, {"slot": 1, "name": "Glass"}],
            "vertices": 10000 + index,
            "faces": 9000,
            "quads": 8000,
            "tris": 1000,
            "ngons": 0,
            "bbox_world": {"min": [0.1, -1.2, 0.3], "max": [0.4, -0.8, 0.6]},
            "dimensions": [0.3, 0.4, 0.3],
            "centroid": [0.2, -1.0, 0.45],
            "zones": ["front", "right"],
            "spans": [],
        })
        if index % 2 == 0 and index + 1 < count:
            pairs.append({"positive": "R%d" % index, "negative": "L%d" % index, "distance": 0.0})
    return {
        "ok": True,
        "mesh_count": count,
        "matched": count,
        "truncated": True,
        "limit": limit,
        "forward_convention": "a long sentence " * 20,
        "assembly": {"min": [0, 0, 0], "max": [4.4, 1.9, 1.2], "dimensions": [4.4, 1.9, 1.2]},
        "materials": [{"name": "Paint_%02d" % i, "objects": 10} for i in range(80)],
        "symmetry": {
            "pairs": pairs,
            "on_plane": ["Center_%d" % i for i in range(30)],
            "unpaired": ["Loose_%d" % i for i in range(40)],
        },
        "parts": parts[:limit],
    }


def test_summary_inspect_stays_under_12kb_and_respects_limit():
    report = compact_inspect_report(_fat_inspect(), "summary", 25)
    text = json.dumps(report)
    assert len(text) < 12000
    assert len(report["parts"]) == 25
    assert "quads" not in report["parts"][0]
    assert report["symmetry"]["pair_count"] > report["symmetry"]["pairs"].__len__()
    assert len(report["symmetry"]["pairs"]) <= 12
    assert report["materials_omitted"] > 0
    assert "forward_convention" not in report


def test_full_inspect_still_caps_the_lists():
    report = compact_inspect_report(_fat_inspect(limit=25), "full", 25)
    assert len(report["parts"]) == 25
    assert "quads" in report["parts"][0]
    assert len(report["symmetry"]["pairs"]) == 25


def test_normalize_summary_omits_the_name_dump():
    names = ["Mesh_%03d" % i for i in range(399)]
    raw = {
        "ok": True,
        "object_count": 399,
        "mesh_count": 399,
        "scale_factor": 100.0,
        "baked_count": 399,
        "matrix_only_count": 0,
        "baked_objects": names,
        "matrix_only_objects": [],
        "warnings": ["warn %d" % i for i in range(30)],
        "before": {"dimensions": [0.04, 0.02, 0.01]},
        "after": {"dimensions": [4.0, 2.0, 1.0]},
    }
    summary = compact_normalize_report(raw, False)
    text = json.dumps(summary)
    assert len(text) < 4000
    assert "baked_objects" not in summary
    assert summary["baked_sample"] == names[:8]
    assert summary["baked_omitted"] == 391
    verbose = compact_normalize_report(raw, True)
    assert len(verbose["baked_objects"]) == 80
    assert verbose["baked_omitted"] == 319
