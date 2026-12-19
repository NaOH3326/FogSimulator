"""Shared terminal/log text cleanup and tail truncation helpers."""

from __future__ import annotations

import re
from typing import Optional

ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])")


def clean_output(text: str) -> str:
    """Normalize newlines, strip ANSI escapes and non-printable control chars."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = ANSI_RE.sub("", text)
    return "".join(
        ch for ch in text
        if ch == "\n" or ch == "\t" or (ord(ch) >= 32 and ord(ch) != 127))


def truncate_tail(text: str, limit: Optional[int] = None,
                  default_limit: int = 1024 * 1024) -> str:
    """Limit text to its tail in UTF-8 bytes with a clear truncation marker."""
    limit = int(limit or default_limit)
    data = text.encode("utf-8", "replace")
    if len(data) <= limit:
        return text
    marker = f"[... truncated {len(data) - limit} bytes ...]\n".encode("utf-8")
    if limit <= len(marker):
        return data[-limit:].decode("utf-8", "replace")
    tail_len = limit - len(marker)
    tail = data[-tail_len:].decode("utf-8", "replace")
    return marker.decode("utf-8") + tail
