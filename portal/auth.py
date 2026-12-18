"""Shared-password auth helpers (Starlette signed session cookie)."""

from __future__ import annotations

import hmac
import os
import secrets
import threading
import time
from typing import Dict, List

from fastapi import Request
from fastapi.responses import RedirectResponse


def shared_password() -> str:
    pw = os.environ.get("FOGSIM_PASSWORD")
    if not pw:
        return "fogsim"
    return pw


def session_secret() -> str:
    return os.environ.get("FOGSIM_SECRET") or secrets.token_hex(32)


_LOGIN_FAILURES: Dict[str, List[float]] = {}
_LOGIN_LOCK = threading.Lock()


def _login_limit() -> int:
    try:
        value = int(os.environ.get("FOGSIM_LOGIN_RATE_LIMIT", "") or 10)
    except Exception:
        return 10
    return max(1, value)


def _login_window() -> float:
    try:
        value = float(os.environ.get("FOGSIM_LOGIN_RATE_WINDOW", "") or 300.0)
    except Exception:
        return 300.0
    return max(1.0, value)


def login_allowed(identity: str) -> bool:
    now = time.monotonic()
    window = _login_window()
    with _LOGIN_LOCK:
        times = [t for t in _LOGIN_FAILURES.get(identity, []) if now - t < window]
        _LOGIN_FAILURES[identity] = times
        return len(times) < _login_limit()


def login_failed(identity: str) -> None:
    now = time.monotonic()
    with _LOGIN_LOCK:
        times = [t for t in _LOGIN_FAILURES.get(identity, [])
                 if now - t < _login_window()]
        times.append(now)
        _LOGIN_FAILURES[identity] = times


def login_succeeded(identity: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_FAILURES.pop(identity, None)


def clear_login_failures() -> None:
    with _LOGIN_LOCK:
        _LOGIN_FAILURES.clear()


def check_password(password: str) -> bool:
    return hmac.compare_digest(password or "", shared_password())


def is_logged_in(request: Request) -> bool:
    return bool(request.session.get("auth"))


def login_redirect() -> RedirectResponse:
    return RedirectResponse("/login", status_code=303)


def require_login(request: Request):
    """Returns a RedirectResponse when not logged in, else None."""
    if not is_logged_in(request):
        return login_redirect()
    return None


def api_key_ok(request: Request) -> bool:
    key = os.environ.get("FOGSIM_API_KEY", "")
    if not key:
        return False
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return False
    supplied = header[7:].strip()
    return hmac.compare_digest(supplied, key)


def is_authorized(request: Request) -> bool:
    """Web session cookie or configured API key (for agent/shell HTTP access)."""
    return is_logged_in(request) or api_key_ok(request)
