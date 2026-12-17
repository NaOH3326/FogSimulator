"""Compatibility shim: the canonical Python SDK lives in user/fogsim_api.py."""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from user.fogsim_api import *  # noqa: E402,F401,F403
from user.fogsim_api import FogSimClient, FogSimDevice, _ERR_NAMES  # noqa: E402,F401
