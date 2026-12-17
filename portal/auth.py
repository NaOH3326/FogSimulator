"""Shared-password auth helpers (Starlette signed session cookie)."""

from __future__ import annotations

import hmac
import os
import secrets

from fastapi import Request
from fastapi.responses import RedirectResponse


def shared_password() -> str:
    pw = os.environ.get("FOGSIM_PASSWORD")
    if not pw:
        return "fogsim"
    return pw


def session_secret() -> str:
    return os.environ.get("FOGSIM_SECRET") or secrets.token_hex(32)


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
