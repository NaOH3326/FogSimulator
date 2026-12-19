"""SQLite session store mixin (schema, CRUD and status transitions)."""

from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional, Tuple


class SessionStoreMixin:
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def init_db(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.worlds_dir.mkdir(parents=True, exist_ok=True)
        self.vehicles_dir.mkdir(parents=True, exist_ok=True)
        self.envconfigs_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS sessions(
              id TEXT PRIMARY KEY,
              api_token TEXT,
              world TEXT,
              vehicle TEXT,
              envconfig TEXT,
              status TEXT NOT NULL,
              pgid INTEGER,
              worker_pid INTEGER,
              created_at TEXT,
              started_at TEXT,
              stopped_at TEXT,
              message TEXT
            );
            """)
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_api_token "
                "ON sessions(api_token) WHERE api_token IS NOT NULL")

    def list_sessions(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def active_sessions(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions WHERE status IN ('starting','running','paused','stopping') "
                "ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def get_by_sid(self, sid: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        return dict(row) if row else None

    def get_active_by_sid(self, sid: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE id=? AND status NOT IN ('stopped','failed')",
                (sid,)).fetchone()
        return dict(row) if row else None

    def get_active_by_api_token(self, token: str) -> Optional[Dict[str, Any]]:
        if not isinstance(token, str) or not token:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE api_token=? "
                "AND status NOT IN ('stopped','failed')", (token,)).fetchone()
        return dict(row) if row else None

    def update_status(self, sid: str, new: str, allowed: Tuple[str, ...],
                       message: Optional[str] = None, **fields) -> bool:
        sets = ["status=?"]
        vals: List[Any] = [new]
        for k, v in fields.items():
            sets.append(f"{k}=?")
            vals.append(v)
        if message is not None:
            sets.append("message=?")
            vals.append(message)
        vals.append(sid)
        vals.extend(allowed)
        placeholders = ",".join("?" * len(allowed))
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE sessions SET {', '.join(sets)} WHERE id=? AND status IN ({placeholders})",
                vals)
            return cur.rowcount > 0
