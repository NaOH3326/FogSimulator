"""Shared environment variable parsing helpers."""

from __future__ import annotations

import os
from typing import Optional


def env_int(name: str, default: int, *,
            lo: Optional[int] = None, hi: Optional[int] = None) -> int:
    try:
        value = int(os.environ.get(name, "") or default)
    except Exception:
        value = int(default)
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def env_float(name: str, default: float, *,
              lo: Optional[float] = None, hi: Optional[float] = None) -> float:
    try:
        value = float(os.environ.get(name, "") or default)
    except Exception:
        value = float(default)
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value
