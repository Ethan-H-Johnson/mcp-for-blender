# SPDX-License-Identifier: GPL-3.0-or-later
# Part of MCP for Blender.
# Original work Copyright (C) Siddharth Ahuja, licensed under GPL-3.0-or-later.
# See LICENSE and the copyright notice in addon.py.

"""Reference-image depth versus a Blender Z-depth map.

The core install does not pull torch. `estimate_depth` and `compare_views`
with depth=True still return the Blender Z-depth summary; the reference
model runs only when the optional `depth` extra is installed.

Positive delta is flare (the model surface is closer to the camera than the
aligned reference). Negative delta is recess (the surface sits farther away).
"""

from __future__ import annotations

import base64
import math
import os
import struct
from typing import Any

DEPTH_INSTALL = (
    "Depth estimation is optional and is not installed. "
    'Install it with: pip install "mcp-for-blender[depth]" '
    '(or add "--extra", "depth" beside "--extra", "verify" in the MCP client args). '
    "That extra installs torch and transformers so Depth Anything V2 can run on CUDA "
    "when an NVIDIA GPU is present, and on CPU otherwise. "
    "Set BLENDER_MCP_DEPTH_MODEL to a local model id or path. "
    "An ONNX file in BLENDER_MCP_DEPTH_ONNX is used when onnxruntime imports. "
    "The core Blender MCP install stays lightweight without this extra. "
    "Blender Z-depth from the matched camera is still returned."
)

_PIPE = None
_ONNX = None


def _torch_transformers():
    import torch
    import transformers

    return torch, transformers


def depth_status() -> dict[str, Any]:
    """Whether a reference-image depth model can run in this process."""
    try:
        torch, _transformers = _torch_transformers()
    except ImportError:
        torch = None
    onnx_path = os.environ.get("BLENDER_MCP_DEPTH_ONNX", "").strip()
    onnx_ready = False
    if onnx_path:
        try:
            import onnxruntime  # noqa: F401

            onnx_ready = os.path.isfile(onnx_path)
        except ImportError:
            onnx_ready = False
    if torch is None and not onnx_ready:
        return {"available": False, "device": None, "gpu": None, "message": DEPTH_INSTALL}
    device = "cpu"
    gpu = None
    if torch is not None and torch.cuda.is_available():
        device = "cuda"
        try:
            gpu = torch.cuda.get_device_name(0)
        except Exception:
            gpu = "cuda"
    return {
        "available": True,
        "device": device,
        "gpu": gpu,
        "onnx": onnx_ready,
        "message": None,
    }


def affine_align(reference: list[float], model: list[float]) -> tuple[float, float] | None:
    """Least squares `model ≈ scale * reference + shift`. Needs two distinct samples."""
    if len(reference) != len(model) or len(reference) < 2:
        return None
    count = float(len(reference))
    sum_x = sum_y = sum_xx = sum_xy = 0.0
    for src, dst in zip(reference, model):
        sum_x += src
        sum_y += dst
        sum_xx += src * src
        sum_xy += src * dst
    denom = count * sum_xx - sum_x * sum_x
    if abs(denom) < 1e-18:
        return None
    scale = (count * sum_xy - sum_x * sum_y) / denom
    shift = (sum_y - scale * sum_x) / count
    if not math.isfinite(scale) or not math.isfinite(shift):
        return None
    return scale, shift


def _correlation(left: list[float], right: list[float]) -> float:
    count = float(len(left))
    if count < 2:
        return 0.0
    mean_l = sum(left) / count
    mean_r = sum(right) / count
    var_l = var_r = cov = 0.0
    for a, b in zip(left, right):
        da = a - mean_l
        db = b - mean_r
        var_l += da * da
        var_r += db * db
        cov += da * db
    if var_l <= 1e-18 or var_r <= 1e-18:
        return 0.0
    return cov / math.sqrt(var_l * var_r)


def align_depth_samples(
    reference: list[float],
    model: list[float],
) -> dict[str, Any] | None:
    """Align a relative reference depth to metric camera distance.

    Depth Anything and similar nets often emit disparity (larger = closer).
    When the anchor samples correlate negatively with camera distance, the
    reference is flipped before the scale and shift are fit, so a positive
    scale means "larger aligned value = farther from the camera".
    """
    if len(reference) != len(model) or len(reference) < 8:
        return None
    flipped = _correlation(reference, model) < 0.0
    samples = [-value for value in reference] if flipped else list(reference)
    fit = affine_align(samples, model)
    if fit is None:
        return None
    scale, shift = fit
    return {"scale": scale, "shift": shift, "flipped": flipped, "anchors": len(reference)}


def summarize_delta(deltas: list[float]) -> dict[str, Any]:
    """Flare is positive (closer than the reference). Recess is negative."""
    if not deltas:
        return {
            "samples": 0,
            "mean_flare_m": 0.0,
            "max_flare_m": 0.0,
            "mean_recess_m": 0.0,
            "max_recess_m": 0.0,
            "mean_flare_mm": 0.0,
            "max_flare_mm": 0.0,
            "mean_recess_mm": 0.0,
            "max_recess_mm": 0.0,
            "mean_signed_m": 0.0,
        }
    flare = [value for value in deltas if value > 0.0]
    recess = [-value for value in deltas if value < 0.0]
    mean_flare = sum(flare) / len(flare) if flare else 0.0
    max_flare = max(flare) if flare else 0.0
    mean_recess = sum(recess) / len(recess) if recess else 0.0
    max_recess = max(recess) if recess else 0.0
    mean_signed = sum(deltas) / len(deltas)

    def mm(metres: float) -> float:
        return metres * 1000.0

    return {
        "samples": len(deltas),
        "flare_samples": len(flare),
        "recess_samples": len(recess),
        "mean_flare_m": mean_flare,
        "max_flare_m": max_flare,
        "mean_recess_m": mean_recess,
        "max_recess_m": max_recess,
        "mean_flare_mm": mm(mean_flare),
        "max_flare_mm": mm(max_flare),
        "mean_recess_mm": mm(mean_recess),
        "max_recess_mm": mm(max_recess),
        "mean_signed_m": mean_signed,
        "sign": "positive delta is flare toward the camera; negative delta is recess away from it",
    }


def decode_depth_f32(payload: str, width: int, height: int) -> list[float] | None:
    """Little-endian float32 buffer, row-major, length width*height."""
    if not payload or width < 1 or height < 1:
        return None
    try:
        raw = base64.b64decode(payload)
    except Exception:
        return None
    count = width * height
    if len(raw) < count * 4:
        return None
    return list(struct.unpack_from(f"<{count}f", raw))


def z_depth_summary(values: list[float], miss: float = -1.0) -> dict[str, Any]:
    hits = [value for value in values if math.isfinite(value) and value >= 0.0 and value != miss]
    if not hits:
        return {"hits": 0, "min_m": None, "max_m": None, "mean_m": None}
    return {
        "hits": len(hits),
        "pixels": len(values),
        "min_m": min(hits),
        "max_m": max(hits),
        "mean_m": sum(hits) / len(hits),
    }


def _resize_nearest(values: list[float], src_w: int, src_h: int, dst_w: int, dst_h: int) -> list[float]:
    if src_w == dst_w and src_h == dst_h:
        return values
    out = []
    for y in range(dst_h):
        sy = min(src_h - 1, int(y * src_h / dst_h))
        for x in range(dst_w):
            sx = min(src_w - 1, int(x * src_w / dst_w))
            out.append(values[sy * src_w + sx])
    return out


def delta_from_maps(
    reference: list[float],
    model: list[float],
    *,
    anchor: list[bool] | None = None,
) -> dict[str, Any]:
    """Align `reference` onto metric `model` distance and return flare/recess stats.

    Valid model pixels are finite and >= 0. Anchor pixels default to that
    overlap. `anchor` true selects the untouched pixels used for the fit.
    """
    if len(reference) != len(model):
        return {"ok": False, "error": "reference and model depth maps differ in length"}
    valid = []
    for index, distance in enumerate(model):
        if not math.isfinite(distance) or distance < 0.0:
            continue
        if not math.isfinite(reference[index]):
            continue
        if anchor is not None and not anchor[index]:
            continue
        valid.append(index)
    if len(valid) < 8:
        return {"ok": False, "error": "fewer than 8 anchor pixels overlap the model"}
    fit = align_depth_samples([reference[index] for index in valid], [model[index] for index in valid])
    if fit is None:
        return {"ok": False, "error": "depth maps could not be aligned"}
    scale = fit["scale"]
    shift = fit["shift"]
    flipped = fit["flipped"]
    deltas = []
    for index, distance in enumerate(model):
        if not math.isfinite(distance) or distance < 0.0 or not math.isfinite(reference[index]):
            continue
        sample = -reference[index] if flipped else reference[index]
        aligned = scale * sample + shift
        # Positive: model is closer than the reference (flare toward the camera).
        deltas.append(aligned - distance)
    stats = summarize_delta(deltas)
    return {"ok": True, "alignment": fit, "delta": stats}


def _as_rgb_uint8(image) -> Any:
    """HxWx3 uint8 from a float or uint8 RGB(A) array. Imports numpy locally."""
    import numpy as np

    arr = np.asarray(image)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("reference image must be HxWx3")
    rgb = arr[:, :, :3]
    if rgb.dtype != np.uint8:
        rgb = np.clip(rgb, 0.0, 1.0)
        rgb = (rgb * 255.0).astype(np.uint8)
    return np.ascontiguousarray(rgb)


def estimate_relative_depth(image) -> Any:
    """Relative depth for an RGB image. Raises RuntimeError when the extra is missing.

    The returned array is float64, same height and width as `image`. Larger
    values follow the model; `delta_from_maps` flips disparity so the fit is
    metric camera distance.
    """
    status = depth_status()
    if not status["available"]:
        raise RuntimeError(status["message"])
    import numpy as np

    rgb = _as_rgb_uint8(image)
    onnx_path = os.environ.get("BLENDER_MCP_DEPTH_ONNX", "").strip()
    if status.get("onnx") and onnx_path:
        depth = _onnx_depth(rgb, onnx_path)
    else:
        depth = _torch_depth(rgb, status["device"])
    if depth.shape[0] != rgb.shape[0] or depth.shape[1] != rgb.shape[1]:
        depth = _resize_map(depth, rgb.shape[1], rgb.shape[0])
    return np.asarray(depth, dtype=np.float64)


def _resize_map(depth, width: int, height: int):
    import numpy as np

    src = np.asarray(depth, dtype=np.float64)
    if src.shape == (height, width):
        return src
    ys = np.linspace(0, src.shape[0] - 1, height).astype(np.int32)
    xs = np.linspace(0, src.shape[1] - 1, width).astype(np.int32)
    return src[ys][:, xs]


def _torch_depth(rgb, device: str):
    global _PIPE
    import numpy as np
    from PIL import Image

    torch, _transformers = _torch_transformers()
    if _PIPE is None:
        from transformers import pipeline

        model = os.environ.get("BLENDER_MCP_DEPTH_MODEL", "depth-anything/Depth-Anything-V2-Small-hf")
        pipe_device = 0 if device == "cuda" else -1
        _PIPE = pipeline(task="depth-estimation", model=model, device=pipe_device)
    image = Image.fromarray(np.ascontiguousarray(rgb), mode="RGB")
    out = _PIPE(image)
    predicted = out.get("predicted_depth") if isinstance(out, dict) else None
    if predicted is None and isinstance(out, dict) and out.get("depth") is not None:
        predicted = np.asarray(out["depth"], dtype=np.float64)
        return predicted
    if hasattr(predicted, "detach"):
        predicted = predicted.detach().float().cpu().numpy()
    return np.asarray(predicted, dtype=np.float64).squeeze()


def _onnx_depth(rgb, path: str):
    global _ONNX
    import numpy as np

    if _ONNX is None:
        import onnxruntime as ort

        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        available = set(ort.get_available_providers())
        chosen = [item for item in providers if item in available] or ["CPUExecutionProvider"]
        _ONNX = ort.InferenceSession(path, providers=chosen)
    session = _ONNX
    array = np.transpose(rgb.astype(np.float32) / 255.0, (2, 0, 1))[None, ...]
    input_name = session.get_inputs()[0].name
    output = session.run(None, {input_name: array})[0]
    return np.asarray(output, dtype=np.float64).squeeze()


def heatmap_png(deltas: list[float], width: int, height: int, valid: list[bool]) -> bytes | None:
    """Red is flare toward the camera, blue is recess, gray is no overlap."""
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return None
    if width < 1 or height < 1 or len(deltas) != width * height:
        return None
    mag_samples = [abs(deltas[index]) for index, flag in enumerate(valid) if flag]
    if not mag_samples:
        mag = 1.0
    else:
        mag_samples.sort()
        mag = mag_samples[min(len(mag_samples) - 1, int(0.95 * (len(mag_samples) - 1)))]
        mag = max(mag, 1e-6)
    rgb = np.full((height, width, 3), 40, dtype=np.uint8)
    for index, flag in enumerate(valid):
        if not flag:
            continue
        t = max(-1.0, min(1.0, deltas[index] / mag))
        y, x = divmod(index, width)
        if t >= 0.0:
            rgb[y, x] = (40 + int(200 * t), 40, 40)
        else:
            rgb[y, x] = (40, 40, 40 + int(200 * (-t)))
    import io

    buffer = io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def compare_depth(
    reference_rgb,
    model_values: list[float],
    model_width: int,
    model_height: int,
    *,
    anchor: list[bool] | None = None,
) -> dict[str, Any]:
    """Full reference-versus-Z report. `ok` is false when the model extra is missing."""
    status = depth_status()
    z_summary = z_depth_summary(model_values)
    if not status["available"]:
        return {
            "ok": False,
            "available": False,
            "message": status["message"],
            "z_depth": z_summary,
        }
    try:
        relative = estimate_relative_depth(reference_rgb)
    except Exception as exc:
        return {
            "ok": False,
            "available": True,
            "message": f"Depth model failed ({exc}). Blender Z-depth is unchanged.",
            "z_depth": z_summary,
            "device": status.get("device"),
        }
    import numpy as np

    rel = np.asarray(relative, dtype=np.float64)
    flat = rel.reshape(-1).tolist()
    src_h, src_w = int(rel.shape[0]), int(rel.shape[1])
    resized = _resize_nearest(flat, src_w, src_h, model_width, model_height)
    report = delta_from_maps(resized, model_values, anchor=anchor)
    report["z_depth"] = z_summary
    report["device"] = status.get("device")
    report["gpu"] = status.get("gpu")
    report["available"] = True
    if report.get("ok"):
        fit = report["alignment"]
        scale = fit["scale"]
        shift = fit["shift"]
        flipped = fit["flipped"]
        deltas = []
        valid = []
        for index, distance in enumerate(model_values):
            usable = math.isfinite(distance) and distance >= 0.0 and math.isfinite(resized[index])
            valid.append(usable)
            if not usable:
                deltas.append(0.0)
                continue
            sample = -resized[index] if flipped else resized[index]
            deltas.append(scale * sample + shift - distance)
        png = heatmap_png(deltas, model_width, model_height, valid)
        if png:
            report["heatmap_png"] = png
    return report
