"""Affine alignment of a reference depth map onto Blender camera distance."""

from __future__ import annotations

import pytest

from blender_mcp.depth import (
    DEPTH_INSTALL,
    affine_align,
    align_depth_samples,
    delta_from_maps,
    depth_status,
    summarize_delta,
)


def test_depth_extra_is_optional(monkeypatch):
    monkeypatch.setattr("blender_mcp.depth._torch_transformers", lambda: (_ for _ in ()).throw(ImportError("torch")))
    monkeypatch.delenv("BLENDER_MCP_DEPTH_ONNX", raising=False)
    status = depth_status()
    assert status["available"] is False
    assert "mcp-for-blender[depth]" in status["message"]
    assert "CUDA" in DEPTH_INSTALL


def test_affine_fit_recovers_scale_and_shift():
    reference = [float(i) for i in range(10)]
    model = [2.0 * value + 0.5 for value in reference]
    scale, shift = affine_align(reference, model)
    assert scale == pytest.approx(2.0)
    assert shift == pytest.approx(0.5)


def test_disparity_is_flipped_before_the_fit():
    distance = [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5]
    disparity = [1.0 / value for value in distance]
    fit = align_depth_samples(disparity, distance)
    assert fit["flipped"] is True
    assert fit["scale"] > 0


def test_positive_delta_is_flare_toward_the_camera():
    # The first eight pixels are the untouched anchors (identity). The rest of
    # the reference sits 1m farther than the model: the model flares outward.
    reference = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17]
    model = [2, 3, 4, 5, 6, 7, 8, 9, 9, 10, 11, 12, 13, 14, 15, 16]
    anchor = [True] * 8 + [False] * 8
    report = delta_from_maps([float(v) for v in reference], [float(v) for v in model], anchor=anchor)
    assert report["ok"]
    delta = report["delta"]
    assert delta["max_flare_m"] == pytest.approx(1.0)
    assert delta["mean_flare_mm"] == pytest.approx(1000.0)
    summary = summarize_delta([0.25, -0.5])
    assert summary["max_flare_m"] == pytest.approx(0.25)
    assert summary["max_recess_m"] == pytest.approx(0.5)


def test_anchor_mask_limits_the_fit():
    reference = [1, 2, 3, 4, 5, 6, 7, 8, 10, 10, 10, 10, 10, 10, 10, 10]
    model = [1, 2, 3, 4, 5, 6, 7, 8, 2, 2, 2, 2, 2, 2, 2, 2]
    anchor = [True] * 8 + [False] * 8
    report = delta_from_maps(
        [float(value) for value in reference],
        [float(value) for value in model],
        anchor=anchor,
    )
    assert report["ok"]
    # Anchors fit as identity. The other pixels stay in the delta:
    # aligned reference 10 minus model distance 2 is 8m of flare.
    assert report["delta"]["max_flare_m"] == pytest.approx(8.0)
