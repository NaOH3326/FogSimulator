"""Envconfig validation, storage and atomic upload."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .validation import ValidationError, valid_name
from worker.envconfig import IDEAL, ideal_envconfig, resolve_envconfig, validate_envconfig

MAX_ENVCONFIG_BYTES = 1024 * 1024

# Declarative schema for the /envconfigs interactive disturbance builder.
# Every numeric field renders as a synced range slider + number input.
BUILDER_SECTIONS: List[Dict[str, Any]] = [
    {
        "section": "fog", "title": "雾 / Fog",
        "desc": "仅作用于车载相机后处理（按地面深度近似）；Free View 保持清晰。",
        "fields": [
            {"key": "enabled", "kind": "bool", "label": "启用雾"},
            {"key": "visibility_m", "kind": "num", "label": "能见度 visibility_m", "unit": "m",
             "min": 0.1, "max": 100.0, "step": 0.1},
            {"key": "fog_type", "kind": "select", "label": "雾模型 fog_type",
             "options": ["LINEAR", "EXPONENTIAL", "EXPONENTIAL2"]},
            {"key": "color_rgb", "kind": "vec", "label": "雾颜色 color_rgb", "n": 3,
             "comp_labels": ["R", "G", "B"], "min": 0, "max": 255, "step": 1, "int": True},
        ],
    },
    {
        "section": "lighting", "title": "光照 / Lighting",
        "desc": "环境光、方向光与传感器端曝光/闪烁/偏色扰动。",
        "fields": [
            {"key": "exposure_ev", "kind": "num", "label": "曝光量 exposure_ev",
             "min": -5.0, "max": 5.0, "step": 0.05},
            {"key": "directional_intensity", "kind": "num", "label": "方向光强度",
             "min": 0.0, "max": 3.0, "step": 0.05},
            {"key": "flicker_hz", "kind": "num", "label": "闪烁频率 flicker_hz", "unit": "Hz",
             "min": 0.0, "max": 20.0, "step": 0.5},
            {"key": "flicker_depth", "kind": "num", "label": "闪烁深度 flicker_depth",
             "min": 0.0, "max": 1.0, "step": 0.01},
            {"key": "tint_rgb", "kind": "vec", "label": "偏色 tint_rgb", "n": 3,
             "comp_labels": ["R", "G", "B"], "min": 0.0, "max": 4.0, "step": 0.01},
            {"key": "sky_color", "kind": "vec", "label": "天空色 sky_color", "n": 3,
             "comp_labels": ["R", "G", "B"], "min": 0.0, "max": 1.0, "step": 0.01},
            {"key": "directional_color", "kind": "vec", "label": "方向光颜色", "n": 3,
             "comp_labels": ["R", "G", "B"], "min": 0.0, "max": 1.0, "step": 0.01},
        ],
    },
]



BUILDER_SECTIONS.extend([
    {
        "section": "camera", "title": "相机 / Camera",
        "desc": "噪声、模糊、丢帧、压缩质量与曝光扰动（仅影响 GET_FB / processed）。",
        "fields": [
            {"key": "exposure_ev", "kind": "num", "label": "相机曝光 exposure_ev",
             "min": -5.0, "max": 5.0, "step": 0.05},
            {"key": "gamma", "kind": "num", "label": "Gamma", "min": 0.2, "max": 3.0, "step": 0.01},
            {"key": "blur_sigma_px", "kind": "num", "label": "高斯模糊 sigma", "unit": "px",
             "min": 0.0, "max": 10.0, "step": 0.05},
            {"key": "motion_blur_length_px", "kind": "num", "label": "运动模糊长度", "unit": "px",
             "min": 0.0, "max": 50.0, "step": 1.0},
            {"key": "motion_blur_angle_deg", "kind": "num", "label": "运动模糊角度", "unit": "°",
             "min": -180.0, "max": 180.0, "step": 5.0},
            {"key": "noise_gaussian_sigma", "kind": "num", "label": "高斯噪声 sigma",
             "min": 0.0, "max": 50.0, "step": 0.5},
            {"key": "salt_pepper_prob", "kind": "num", "label": "椒盐噪声概率",
             "min": 0.0, "max": 1.0, "step": 0.001},
            {"key": "jpeg_quality_cap", "kind": "int", "label": "JPEG 质量上限",
             "min": 1, "max": 100, "step": 1},
            {"key": "dropout_prob", "kind": "num", "label": "丢帧概率",
             "min": 0.0, "max": 1.0, "step": 0.005},
            {"key": "latency_ms", "kind": "num", "label": "延迟 latency（保留）", "unit": "ms",
             "min": 0.0, "max": 2000.0, "step": 10.0},
        ],
    },
    {
        "section": "imu", "title": "IMU / 惯性测量单元",
        "desc": "额外噪声、尺度误差、bias 随机游走与丢样。",
        "fields": [
            {"key": "extra_accel_noise", "kind": "num", "label": "额外加速度噪声",
             "min": 0.0, "max": 5.0, "step": 0.01},
            {"key": "extra_gyro_noise", "kind": "num", "label": "额外角速度噪声",
             "min": 0.0, "max": 5.0, "step": 0.005},
            {"key": "dropout_prob", "kind": "num", "label": "IMU 丢样概率",
             "min": 0.0, "max": 1.0, "step": 0.005},
            {"key": "latency_ms", "kind": "num", "label": "IMU 延迟（保留）", "unit": "ms",
             "min": 0.0, "max": 2000.0, "step": 10.0},
            {"key": "bias_walk_accel", "kind": "vec", "label": "bias 随机游走（加速度）", "n": 3,
             "comp_labels": ["ax", "ay", "az"], "min": 0.0, "max": 1.0, "step": 0.001},
            {"key": "bias_walk_gyro", "kind": "vec", "label": "bias 随机游走（角速度）", "n": 3,
             "comp_labels": ["gx", "gy", "gz"], "min": 0.0, "max": 1.0, "step": 0.001},
            {"key": "scale_error", "kind": "vec", "label": "尺度误差 scale_error", "n": 6,
             "comp_labels": ["ax", "ay", "az", "gx", "gy", "gz"],
             "min": 0.5, "max": 1.5, "step": 0.001},
        ],
    },
])


def builder_schema() -> List[Dict[str, Any]]:
    """Schema enriched with IDEAL defaults for template rendering / JS."""
    out: List[Dict[str, Any]] = []
    for section in BUILDER_SECTIONS:
        sec = section["section"]
        fields = []
        for f in section["fields"]:
            item = dict(f)
            item["default"] = IDEAL[sec][f["key"]]
            fields.append(item)
        out.append({**section, "fields": fields})
    return out


def validate_envconfig_data(data: Any, name: Optional[str] = None) -> None:
    errors = validate_envconfig(data, name=name)
    if errors:
        raise ValidationError(errors)


def _form_str(form: Any, key: str, default: str = "") -> str:
    v = form.get(key, default)
    return default if v is None else str(v)


def _parse_number(form: Any, path: str, default: Any, label: str, integer: bool) -> Any:
    raw = form.get(path)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        if integer:
            return int(str(raw).strip())
        return float(str(raw).strip())
    except Exception:
        kind = "integer" if integer else "number"
        raise ValidationError([f"{label} ({path}) must be a {kind}"])


def envconfig_from_form(form: Any) -> Dict[str, Any]:
    """Build and validate a resolved envconfig from /envconfigs form fields."""
    name = _form_str(form, "name").strip()
    data = ideal_envconfig()
    data["id"] = name
    data["description"] = _form_str(form, "description").strip()
    seed_raw = _form_str(form, "seed", "0").strip() or "0"
    try:
        seed = int(seed_raw)
    except Exception:
        raise ValidationError(["seed must be a non-negative integer"])
    data["seed"] = seed

    for section in BUILDER_SECTIONS:
        sec = section["section"]
        for field in section["fields"]:
            key = field["key"]
            path = f"{sec}.{key}"
            default = IDEAL[sec][key]
            kind = field["kind"]
            if kind == "bool":
                data[sec][key] = _form_str(form, path).strip().lower() in (
                    "1", "true", "on", "yes")
            elif kind == "select":
                val = _form_str(form, path, str(default)).strip()
                if val not in field["options"]:
                    raise ValidationError([f"{field['label']} must be one of {field['options']}"])
                data[sec][key] = val
            elif kind == "vec":
                vals = []
                for i in range(int(field["n"])):
                    comp_path = f"{path}.{i}"
                    vals.append(_parse_number(
                        form, comp_path, default[i], field["label"],
                        integer=bool(field.get("int"))))
                data[sec][key] = vals
            else:
                data[sec][key] = _parse_number(
                    form, path, default, field["label"],
                    integer=(kind == "int"))

    errors = validate_envconfig(data)
    if errors:
        raise ValidationError(errors)
    return resolve_envconfig(data)


def create_envconfig_from_form(data_dir: Path, form: Any) -> Path:
    """Parse the builder form, serialize resolved JSON and store atomically."""
    name = _form_str(form, "name").strip()
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    env = envconfig_from_form(form)
    overwrite = _form_str(form, "overwrite").strip().lower() in ("1", "true", "on", "yes")
    payload = json.dumps(env, ensure_ascii=False, indent=2).encode("utf-8")
    return upload_envconfig(data_dir, name, payload, overwrite=overwrite)


def validate_envconfig_file(path: Path) -> Dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise ValidationError(["envconfig file is missing"])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValidationError([f"envconfig is not valid JSON: {exc}"])
    validate_envconfig_data(data, name=path.stem)
    return resolve_envconfig(data)


def upload_envconfig(data_dir: Path, name: str, content: bytes,
                     overwrite: bool = False) -> Path:
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    if len(content) > MAX_ENVCONFIG_BYTES:
        raise ValidationError(["uploaded file exceeds 1MiB limit"])
    try:
        data = json.loads(content.decode("utf-8"))
    except Exception as exc:
        raise ValidationError([f"envconfig is not valid JSON: {exc}"])
    validate_envconfig_data(data, name=name)
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    dest = root / f"{name}.json"
    if dest.exists() and not overwrite:
        raise ValidationError([f"envconfig '{name}' already exists (set overwrite=1)"])
    tmp = root / f".{name}.tmp-{uuid.uuid4().hex[:8]}"
    tmp.write_bytes(content)
    try:
        os.replace(tmp, dest)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return dest


def list_envconfigs(data_dir: Path) -> List[Dict[str, Any]]:
    root = Path(data_dir)
    out = []
    if not root.is_dir():
        return out
    for path in sorted(root.glob("*.json")):
        if path.name.startswith("."):
            continue
        item: Dict[str, Any] = {"name": path.stem, "valid": True,
                                "errors": [], "envconfig": None, "summary": None,
                                "description": ""}
        try:
            env = validate_envconfig_file(path)
            item["envconfig"] = env
            item["description"] = env.get("description", "")
            cam = env.get("camera", {})
            imu = env.get("imu", {})
            fog = env.get("fog", {})
            light = env.get("lighting", {})
            item["summary"] = {
                "description": env.get("description", ""),
                "seed": env.get("seed", 0),
                "fog": bool(fog.get("enabled")),
                "visibility_m": fog.get("visibility_m"),
                "fog_type": fog.get("fog_type"),
                "exposure_ev": float(light.get("exposure_ev", 0.0)) + float(cam.get("exposure_ev", 0.0)),
                "camera_noise": cam.get("noise_gaussian_sigma"),
                "camera_blur": cam.get("blur_sigma_px"),
                "jpeg_quality_cap": cam.get("jpeg_quality_cap"),
                "imu_noise": imu.get("extra_accel_noise"),
                "imu_gyro_noise": imu.get("extra_gyro_noise"),
                "dropout": (cam.get("dropout_prob") or imu.get("dropout_prob")),
            }
        except ValidationError as exc:
            item["valid"] = False
            item["errors"] = exc.errors
        except Exception as exc:
            item["valid"] = False
            item["errors"] = [str(exc)]
        out.append(item)
    return out
