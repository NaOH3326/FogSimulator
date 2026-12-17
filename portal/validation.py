"""Shared validation helpers for world/vehicle JSON and names."""

from __future__ import annotations

import math
import re
from typing import Any, Iterable, List, Optional

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
TOKEN_RE = NAME_RE


class ValidationError(ValueError):
    def __init__(self, errors: Iterable[str]):
        self.errors: List[str] = list(errors)
        super().__init__("; ".join(self.errors))


def is_finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


def is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def valid_name(name: Any) -> bool:
    return isinstance(name, str) and bool(NAME_RE.fullmatch(name))


def check_finite(errors: List[str], value: Any, label: str) -> None:
    if not is_finite(value):
        errors.append(f"{label} must be a finite number")


def check_positive(errors: List[str], value: Any, label: str) -> None:
    if not is_finite(value) or float(value) <= 0:
        errors.append(f"{label} must be > 0")


def check_nonneg(errors: List[str], value: Any, label: str) -> None:
    if not is_finite(value) or float(value) < 0:
        errors.append(f"{label} must be >= 0")


def raise_if(errors: List[str]) -> None:
    if errors:
        raise ValidationError(errors)
