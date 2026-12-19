"""Session exception hierarchy shared by manager, store and program modules."""

from __future__ import annotations


class SessionError(RuntimeError):
    pass


class SessionNotFound(SessionError):
    pass


class SessionLimitExceeded(SessionError):
    pass


class InvalidSessionState(SessionError):
    pass
