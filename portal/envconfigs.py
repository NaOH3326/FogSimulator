"""Envconfig validation, storage and atomic upload."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .validation import ValidationError, valid_name
from worker.envconfig import resolve_envconfig, validate_envconfig

MAX_ENVCONFIG_BYTES = 1024 * 1024


def validate_envconfig_data(data: Any, name: Optional[str] = None) -> None:
    errors = validate_envconfig(data, name=name)
    if errors:
        raise ValidationError(errors)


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
                                "errors": [], "envconfig": None, "summary": None}
        try:
            env = validate_envconfig_file(path)
            item["envconfig"] = env
            cam = env.get("camera", {})
            imu = env.get("imu", {})
            fog = env.get("fog", {})
            item["summary"] = {
                "fog": bool(fog.get("enabled")),
                "visibility_m": fog.get("visibility_m"),
                "camera_noise": cam.get("noise_gaussian_sigma"),
                "imu_noise": imu.get("extra_accel_noise"),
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
