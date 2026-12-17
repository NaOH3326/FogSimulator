"""Environment / sensor-disturbance config (envconfig) v1.

Single source of truth shared by the portal validator, worldgen, postproc and
car_bridge scene emitter. All fields are optional; an absent envconfig (or
``ideal_envconfig()``) means an ideal world with zero extra disturbances.
"""

from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
FOG_TYPES = ("LINEAR", "EXPONENTIAL", "EXPONENTIAL2")

IDEAL: Dict[str, Any] = {
    "schema_version": 1,
    "id": "ideal",
    "description": "Ideal environment (no added disturbances)",
    "seed": 0,
    "fog": {
        "enabled": False,
        "visibility_m": 10.0,
        "color_rgb": [235, 240, 245],
        "fog_type": "EXPONENTIAL2",
    },
    "lighting": {
        "exposure_ev": 0.0,
        "sky_color": [0.55, 0.65, 0.78],
        "directional_intensity": 1.0,
        "directional_color": [1.0, 1.0, 1.0],
        "tint_rgb": [1.0, 1.0, 1.0],
        "flicker_hz": 0.0,
        "flicker_depth": 0.0,
    },
    "camera": {
        "exposure_ev": 0.0,
        "gamma": 1.0,
        "blur_sigma_px": 0.0,
        "motion_blur_length_px": 0.0,
        "motion_blur_angle_deg": 0.0,
        "noise_gaussian_sigma": 0.0,
        "salt_pepper_prob": 0.0,
        "jpeg_quality_cap": 100,
        "dropout_prob": 0.0,
        "latency_ms": 0.0,
    },
    "imu": {
        "extra_accel_noise": 0.0,
        "extra_gyro_noise": 0.0,
        "bias_walk_accel": [0.0, 0.0, 0.0],
        "bias_walk_gyro": [0.0, 0.0, 0.0],
        "scale_error": [1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
        "dropout_prob": 0.0,
        "latency_ms": 0.0,
    },
}


def ideal_envconfig() -> Dict[str, Any]:
    return copy.deepcopy(IDEAL)


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _check_num(errors: List[str], value: Any, label: str,
               lo: Optional[float] = None, hi: Optional[float] = None) -> None:
    if not _num(value):
        errors.append(f"{label} must be a finite number")
        return
    f = float(value)
    if lo is not None and f < lo:
        errors.append(f"{label} must be >= {lo}")
    if hi is not None and f > hi:
        errors.append(f"{label} must be <= {hi}")


def _check_rgb(errors: List[str], value: Any, label: str, lo: float, hi: float,
               integer: bool = False) -> None:
    if not (isinstance(value, list) and len(value) == 3):
        errors.append(f"{label} must be a list of 3 numbers")
        return
    for i, c in enumerate(value):
        if integer:
            if not _int(c) or not (lo <= c <= hi):
                errors.append(f"{label}[{i}] must be an integer in [{int(lo)}, {int(hi)}]")
        else:
            _check_num(errors, c, f"{label}[{i}]", lo, hi)


def _check_vec(errors: List[str], value: Any, label: str, n: int,
               lo: Optional[float] = None, hi: Optional[float] = None) -> None:
    if not (isinstance(value, list) and len(value) == n):
        errors.append(f"{label} must be a list of {n} numbers")
        return
    for i, x in enumerate(value):
        _check_num(errors, x, f"{label}[{i}]", lo, hi)


def validate_envconfig(data: Any, name: Optional[str] = None) -> List[str]:
    """Validate envconfig JSON data; returns a list of error strings."""
    errors: List[str] = []
    if not isinstance(data, dict):
        return ["envconfig must be a JSON object"]
    allowed_root = {"schema_version", "id", "description", "seed",
                    "fog", "lighting", "camera", "imu"}
    for k in data:
        if k not in allowed_root:
            errors.append(f"unknown field: {k}")
    if data.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    eid = data.get("id")
    if not isinstance(eid, str) or not _NAME_RE.fullmatch(eid):
        errors.append("id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    elif name is not None and eid != name:
        errors.append("id must equal envconfig name")
    if "description" in data and not isinstance(data["description"], str):
        errors.append("description must be a string")
    if "seed" in data and (not _int(data["seed"]) or data["seed"] < 0):
        errors.append("seed must be a non-negative integer")

    sections = {
        "fog": {"enabled", "visibility_m", "color_rgb", "fog_type"},
        "lighting": {"exposure_ev", "sky_color", "directional_intensity",
                     "directional_color", "tint_rgb", "flicker_hz", "flicker_depth"},
        "camera": {"exposure_ev", "gamma", "blur_sigma_px", "motion_blur_length_px",
                   "motion_blur_angle_deg", "noise_gaussian_sigma", "salt_pepper_prob",
                   "jpeg_quality_cap", "dropout_prob", "latency_ms"},
        "imu": {"extra_accel_noise", "extra_gyro_noise", "bias_walk_accel",
                "bias_walk_gyro", "scale_error", "dropout_prob", "latency_ms"},
    }
    for sec, keys in sections.items():
        val = data.get(sec)
        if val is None:
            continue
        if not isinstance(val, dict):
            errors.append(f"{sec} must be an object")
            continue
        for k in val:
            if k not in keys:
                errors.append(f"unknown field: {sec}.{k}")

    fog = data.get("fog") if isinstance(data.get("fog"), dict) else {}
    if "enabled" in fog and not isinstance(fog["enabled"], bool):
        errors.append("fog.enabled must be a boolean")
    if "visibility_m" in fog:
        _check_num(errors, fog["visibility_m"], "fog.visibility_m", 0.01, 1000.0)
    if "color_rgb" in fog:
        _check_rgb(errors, fog["color_rgb"], "fog.color_rgb", 0, 255, integer=True)
    if "fog_type" in fog and fog["fog_type"] not in FOG_TYPES:
        errors.append(f"fog.fog_type must be one of {list(FOG_TYPES)}")

    light = data.get("lighting") if isinstance(data.get("lighting"), dict) else {}
    if "exposure_ev" in light:
        _check_num(errors, light["exposure_ev"], "lighting.exposure_ev", -10.0, 10.0)
    if "sky_color" in light:
        _check_rgb(errors, light["sky_color"], "lighting.sky_color", 0.0, 1.0)
    if "directional_intensity" in light:
        _check_num(errors, light["directional_intensity"],
                   "lighting.directional_intensity", 0.0, 5.0)
    if "directional_color" in light:
        _check_rgb(errors, light["directional_color"], "lighting.directional_color", 0.0, 1.0)
    if "tint_rgb" in light:
        _check_rgb(errors, light["tint_rgb"], "lighting.tint_rgb", 0.0, 4.0)
    if "flicker_hz" in light:
        _check_num(errors, light["flicker_hz"], "lighting.flicker_hz", 0.0, 50.0)
    if "flicker_depth" in light:
        _check_num(errors, light["flicker_depth"], "lighting.flicker_depth", 0.0, 1.0)

    cam = data.get("camera") if isinstance(data.get("camera"), dict) else {}
    for key, lo, hi in (
        ("exposure_ev", -10.0, 10.0), ("gamma", 0.01, 5.0),
        ("blur_sigma_px", 0.0, 50.0), ("motion_blur_length_px", 0.0, 200.0),
        ("motion_blur_angle_deg", -360.0, 360.0),
        ("noise_gaussian_sigma", 0.0, 128.0), ("salt_pepper_prob", 0.0, 1.0),
        ("dropout_prob", 0.0, 1.0), ("latency_ms", 0.0, 10000.0),
    ):
        if key in cam:
            _check_num(errors, cam[key], f"camera.{key}", lo, hi)
    if "jpeg_quality_cap" in cam:
        q = cam["jpeg_quality_cap"]
        if not _int(q) or not (1 <= q <= 100):
            errors.append("camera.jpeg_quality_cap must be an integer in [1, 100]")

    imu = data.get("imu") if isinstance(data.get("imu"), dict) else {}
    for key, lo, hi in (("extra_accel_noise", 0.0, 100.0),
                        ("extra_gyro_noise", 0.0, 100.0),
                        ("dropout_prob", 0.0, 1.0),
                        ("latency_ms", 0.0, 10000.0)):
        if key in imu:
            _check_num(errors, imu[key], f"imu.{key}", lo, hi)
    for key in ("bias_walk_accel", "bias_walk_gyro"):
        if key in imu:
            _check_vec(errors, imu[key], f"imu.{key}", 3, 0.0, 10.0)
    if "scale_error" in imu:
        _check_vec(errors, imu["scale_error"], "imu.scale_error", 6, 0.01, 10.0)
    return errors


def resolve_envconfig(data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Deep-merge supplied data onto the ideal defaults (no validation)."""
    out = ideal_envconfig()
    if not isinstance(data, dict):
        return out
    for key in ("schema_version", "id", "description", "seed"):
        if key in data:
            out[key] = copy.deepcopy(data[key])
    for sec in ("fog", "lighting", "camera", "imu"):
        val = data.get(sec)
        if isinstance(val, dict):
            for k, v in val.items():
                if k in out[sec]:
                    out[sec][k] = copy.deepcopy(v)
    return out


def load_envconfig_file(path: Path) -> Dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    errors = validate_envconfig(data)
    if errors:
        raise ValueError("; ".join(errors))
    return resolve_envconfig(data)
