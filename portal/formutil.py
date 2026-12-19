"""Shared HTML form field parsing helpers."""

from __future__ import annotations

import math
from typing import Any, Optional

from .validation import ValidationError


def wants_json(request: Any) -> bool:
    """True for fetch/AJAX form posts that expect a JSON status payload."""
    if str(request.headers.get("x-requested-with", "")).strip().lower() in (
            "fetch", "xmlhttprequest"):
        return True
    accept = str(request.headers.get("accept", "")).lower()
    return "application/json" in accept and "text/html" not in accept


def form_str(form: Any, key: str, default: str = "") -> str:
    v = form.get(key, default)
    return default if v is None else str(v)


def form_bool(form: Any, key: str) -> bool:
    return form_str(form, key).strip().lower() in ("1", "true", "on", "yes")


def form_num(form: Any, key: str, default: float, label: str,
             minimum: Optional[float] = None,
             maximum: Optional[float] = None) -> float:
    raw = form_str(form, key).strip()
    if raw == "":
        value = float(default)
    else:
        try:
            value = float(raw)
        except Exception:
            raise ValidationError([f"{label} must be a number"])
    if not math.isfinite(value):
        raise ValidationError([f"{label} must be finite"])
    if minimum is not None and value < minimum:
        raise ValidationError([f"{label} must be >= {minimum}"])
    if maximum is not None and value > maximum:
        raise ValidationError([f"{label} must be <= {maximum}"])
    return value


def form_int(form: Any, key: str, default: int, label: str,
             minimum: Optional[int] = None,
             maximum: Optional[int] = None) -> int:
    raw = form_str(form, key).strip()
    if raw == "":
        value = int(default)
    else:
        try:
            value = int(raw)
        except Exception:
            raise ValidationError([f"{label} must be an integer"])
    if minimum is not None and value < minimum:
        raise ValidationError([f"{label} must be >= {minimum}"])
    if maximum is not None and value > maximum:
        raise ValidationError([f"{label} must be <= {maximum}"])
    return value


def form_number_value(form: Any, path: str, default: Any, label: str,
                      integer: bool = False) -> Any:
    """Envconfig builder numeric field: blank keeps the ideal default."""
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
