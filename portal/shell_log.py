"""Read/append helpers for the per-session shell.log (bounded tail)."""

from __future__ import annotations

import threading
from pathlib import Path

from .envutil import env_int
from .textutil import clean_output, truncate_tail

_SHELL_LOCK = threading.Lock()


def shell_log_limit() -> int:
    default = 2 * 1024 * 1024
    value = env_int("FOGSIM_SHELL_LOG_BYTES", default)
    return value if value > 0 else default


def append_shell(sdir: Path, text: str) -> None:
    if not text:
        return
    clean = clean_output(text)
    if not clean:
        return
    path = Path(sdir) / "shell.log"
    with _SHELL_LOCK:
        try:
            existing = (path.read_text(encoding="utf-8", errors="replace")
                        if path.is_file() else "")
        except OSError:
            existing = ""
        if existing and not existing.endswith("\n"):
            existing += "\n"
        combined = existing + clean
        if not combined.endswith("\n"):
            combined += "\n"
        combined = truncate_tail(combined, shell_log_limit())
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(combined, encoding="utf-8")
        except OSError:
            pass


def read_shell(sdir: Path) -> str:
    path = Path(sdir) / "shell.log"
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    except OSError:
        return ""
