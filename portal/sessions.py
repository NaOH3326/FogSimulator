"""Session lifecycle: SQLite state machine, worker spawn, monitor, stop/reconcile."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import buffers, compiler, envconfigs, workspace
from .validation import ValidationError
from .vehicles import validate_vehicle_file
from .worlds import validate_vehicle_fits_world, validate_world_dir
from worker.envconfig import ideal_envconfig
from worker.state import StateBuffer, StateBufferError

ACTIVE_STATUSES = ("starting", "running", "paused", "stopping")


class SessionError(RuntimeError):
    pass


class SessionNotFound(SessionError):
    pass


class SessionConflict(SessionError):
    pass


class SessionLimitExceeded(SessionError):
    pass


class InvalidSessionState(SessionError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: Optional[str]) -> float:
    if not value:
        return 0.0
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        try:
            return float(value)
        except Exception:
            return 0.0


class SessionManager:
    def __init__(self, data_dir: Optional[str] = None, app_root: Optional[str] = None):
        self.data_dir = Path(data_dir or os.environ.get("FOGSIM_DATA_DIR", "/data"))
        self.worlds_dir = self.data_dir / "worlds"
        self.vehicles_dir = self.data_dir / "vehicles"
        self.envconfigs_dir = self.data_dir / "envconfigs"
        self.sessions_dir = self.data_dir / "sessions"
        self.db_path = self.data_dir / "fogsim.db"
        self.app_root = Path(app_root or Path(__file__).resolve().parents[1])
        self.max_sessions = int(os.environ.get("MAX_SESSIONS", "0") or 0)
        try:
            self.api_port = int(os.environ.get("FOGSIM_API_PORT", "31000") or 31000)
        except ValueError:
            self.api_port = 31000
        self.start_timeout = float(os.environ.get("FOGSIM_START_TIMEOUT", "120"))
        self.heartbeat_timeout = 5.0
        self.stall_timeout = 5.0
        self.pool = buffers.BufferPool()
        self._monitor_task: Optional[asyncio.Task] = None
        self._spawn = subprocess.Popen
        self._time = time.time
        self._sleep = asyncio.sleep
        self._active_procs: Dict[str, subprocess.Popen] = {}
        self._op_locks: Dict[str, threading.Lock] = {}
        self._op_locks_guard = threading.Lock()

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
            cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
            if "token" in cols:
                self._migrate_token_schema(conn)
                cols = {r[1] for r in conn.execute(
                    "PRAGMA table_info(sessions)").fetchall()}
            if "envconfig" not in cols:
                conn.execute("ALTER TABLE sessions ADD COLUMN envconfig TEXT")
            if "api_token" not in cols:
                conn.execute("ALTER TABLE sessions ADD COLUMN api_token TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_api_token "
                "ON sessions(api_token) WHERE api_token IS NOT NULL")

    @staticmethod
    def _migrate_token_schema(conn: sqlite3.Connection) -> None:
        cols = [c for c in (
            "id", "api_token", "world", "vehicle", "envconfig", "status",
            "pgid", "worker_pid", "created_at", "started_at", "stopped_at",
            "message",
        )]
        old_cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        use_cols = [c for c in cols if c in old_cols]
        conn.execute("ALTER TABLE sessions RENAME TO sessions_token_old")
        conn.execute("""
            CREATE TABLE sessions(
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
            )
        """)
        names = ",".join(use_cols)
        conn.execute(f"INSERT INTO sessions({names}) SELECT {names} FROM sessions_token_old")
        conn.execute("DROP TABLE sessions_token_old")

    def seed_samples(self) -> None:
        """Startup: copy missing bundled samples from ``samples/``."""
        if os.environ.get("FOGSIM_SEED_SAMPLES", "1") == "0":
            return
        root = self.app_root / "samples"
        try:
            src = root / "worlds"
            if src.is_dir():
                for d in src.iterdir():
                    if d.is_dir() and not d.name.startswith("."):
                        dst = self.worlds_dir / d.name
                        if not dst.exists():
                            shutil.copytree(d, dst)
            src = root / "vehicles"
            if src.is_dir():
                for f in src.glob("*.json"):
                    if f.is_file():
                        dst = self.vehicles_dir / f.name
                        if not dst.exists():
                            shutil.copy2(f, dst)
            src = root / "envconfigs"
            if src.is_dir():
                for f in src.glob("*.json"):
                    if f.is_file():
                        dst = self.envconfigs_dir / f.name
                        if not dst.exists():
                            shutil.copy2(f, dst)
        except Exception:
            pass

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

    def _update_status(self, sid: str, new: str, allowed: Tuple[str, ...],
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

    def session_dir(self, sid: str) -> Path:
        return self.sessions_dir / sid

    def state_path(self, sid: str) -> str:
        return buffers.state_path_for(sid)

    def api_socket_path(self, sid: str) -> str:
        return buffers.api_socket_for(sid)

    def workspace_dir(self, sid: str) -> Path:
        return self.session_dir(sid) / "workspace"

    def _op_lock(self, sid: str) -> threading.Lock:
        with self._op_locks_guard:
            lock = self._op_locks.get(sid)
            if lock is None:
                lock = threading.Lock()
                self._op_locks[sid] = lock
            return lock

    def upload_workspace(self, sid: str, data: bytes, filename: str) -> Dict[str, Any]:
        """Replace the session workspace with an uploaded file/archive."""
        row = self.get_active_by_sid(sid)
        if row is None:
            raise SessionNotFound("no active session")
        sdir = self.session_dir(row["id"])
        with self._op_lock(row["id"]):
            info = workspace.upload_workspace(sdir, data, filename)
            for stale in ("compile.log", "build.json"):
                try:
                    (sdir / stale).unlink()
                except FileNotFoundError:
                    pass
            return {"sid": row["id"], **info.to_dict()}

    def compile_sid(self, sid: str) -> Dict[str, Any]:
        """Compile the current workspace in the sandbox and capture compile.log."""
        row = self.get_active_by_sid(sid)
        if row is None:
            raise SessionNotFound("no active session")
        sdir = self.session_dir(row["id"])
        with self._op_lock(row["id"]):
            ws = self.workspace_dir(row["id"])
            if not ws.is_dir():
                raise InvalidSessionState("workspace is empty; upload code first")
            result = compiler.compile_workspace(
                ws, sdir / "compile.log", sdk_dir=None, timeout_s=None)
            payload = result.to_dict()
            payload["sid"] = row["id"]
            payload["compiled_at"] = utc_now()
            tmp = sdir / ".build.json.tmp"
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, sdir / "build.json")
            return payload

    def _new_sid(self) -> str:
        for _ in range(50):
            sid = secrets.token_hex(6)
            if not self.session_dir(sid).exists():
                return sid
        raise SessionError("could not allocate session id")

    def _new_api_token(self) -> str:
        for _ in range(50):
            token = secrets.token_hex(16)
            with self._connect() as conn:
                if conn.execute(
                        "SELECT 1 FROM sessions WHERE api_token=?",
                        (token,)).fetchone() is None:
                    return token
        raise SessionError("could not allocate api token")

    def _find_world(self, name: str) -> Path:
        if not isinstance(name, str) or not name or "/" in name or name in (".", ".."):
            raise ValidationError(["invalid world name"])
        d = self.worlds_dir / name
        if not d.is_dir():
            raise ValidationError([f"world '{name}' not found"])
        return d

    def _find_vehicle(self, name: str) -> Path:
        if not isinstance(name, str) or not name or "/" in name or name in (".", ".."):
            raise ValidationError(["invalid vehicle name"])
        p = self.vehicles_dir / f"{name}.json"
        if not p.is_file():
            raise ValidationError([f"vehicle '{name}' not found"])
        return p

    def _resolve_envconfig(self, name: Optional[str]) -> tuple[Optional[str], Dict[str, Any]]:
        if not name:
            return None, ideal_envconfig()
        if not isinstance(name, str) or "/" in name or "\\" in name or name in (".", ".."):
            raise ValidationError(["invalid envconfig name"])
        p = self.envconfigs_dir / f"{name}.json"
        if not p.is_file():
            raise ValidationError([f"envconfig '{name}' not found"])
        return name, envconfigs.validate_envconfig_file(p)

    def _spawn_worker(self, sid: str, world_name: str, vehicle_name: str) -> int:
        sid_dir = self.session_dir(sid)
        log_path = sid_dir / "worker.log"
        env = os.environ.copy()
        for key in ("FOGSIM_API_HOST", "FOGSIM_API_PORT", "FOGSIM_TCP_API",
                    "FOGSIM_API_TOKEN"):
            env.pop(key, None)
        env["FOGSIM_SID"] = sid
        env["FOGSIM_SESSION"] = sid
        env["FOGSIM_API_SOCK"] = self.api_socket_path(sid)
        env.setdefault("WEBOTS_MODE", os.environ.get("WEBOTS_MODE", "realtime"))
        env["PYTHONPATH"] = str(self.app_root) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        log_file = open(log_path, "ab", buffering=0)
        try:
            proc = self._spawn(
                [sys.executable, "-m", "worker.session", str(sid_dir)],
                cwd=str(self.app_root), env=env,
                stdout=log_file, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except Exception:
            log_file.close()
            raise
        # Keep the log fd open in the child; parent can close its copy.
        try:
            log_file.close()
        except Exception:
            pass
        self._active_procs[sid] = proc
        return int(proc.pid)

    def create_session(self, world_name: str, vehicle_name: str,
                       envconfig_name: Optional[str] = None
                       ) -> Dict[str, Any]:
        """Create a session and spawn its simulation worker.

        Raises ValidationError / SessionLimitExceeded / SessionError.
        """
        if self.max_sessions > 0:
            active = [s for s in self.active_sessions() if s["status"] in ("starting", "running", "paused")]
            if len(active) >= self.max_sessions:
                raise SessionLimitExceeded(
                    f"session limit reached ({self.max_sessions})")

        world_dir = self._find_world(world_name)
        vehicle_path = self._find_vehicle(vehicle_name)
        world = validate_world_dir(world_dir)
        vehicle = validate_vehicle_file(vehicle_path)
        validate_vehicle_fits_world(world, vehicle)
        env_label, env_snapshot = self._resolve_envconfig(envconfig_name)

        sid = self._new_sid()
        api_token = self._new_api_token()
        sid_dir = self.session_dir(sid)
        sid_dir.mkdir(parents=True, exist_ok=False)
        try:
            shutil.copy2(world_dir / "world.json", sid_dir / "world.json")
            shutil.copy2(world_dir / "track.png", sid_dir / "track.png")
            shutil.copy2(vehicle_path, sid_dir / "vehicle.json")
            (sid_dir / "envconfig.json").write_text(
                json.dumps(env_snapshot, indent=2), encoding="utf-8")
            (sid_dir / "session.json").write_text(json.dumps({
                "sid": sid,
                "api_token": api_token,
                "api_port": self.api_port,
                "world": world_name, "vehicle": vehicle_name,
                "envconfig": env_label,
                "state_path": self.state_path(sid),
                "api_sock": self.api_socket_path(sid),
            }, indent=2), encoding="utf-8")
            (sid_dir / "events.log").touch()
            now = utc_now()
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO sessions(id, api_token, world, vehicle, envconfig, status, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (sid, api_token, world_name, vehicle_name, env_label, "starting", now))
            try:
                pid = self._spawn_worker(sid, world_name, vehicle_name)
            except Exception as exc:
                self._update_status(sid, "failed", ("starting",),
                                    message=f"spawn failed: {exc}", stopped_at=utc_now())
                shutil.rmtree(sid_dir, ignore_errors=True)
                raise SessionError(f"failed to spawn worker: {exc}")
            with self._connect() as conn:
                conn.execute(
                    "UPDATE sessions SET pgid=?, worker_pid=? WHERE id=?",
                    (pid, pid, sid))
            return self.get_by_sid(sid)
        except ValidationError:
            shutil.rmtree(sid_dir, ignore_errors=True)
            raise
        except SessionError:
            raise
        except Exception:
            shutil.rmtree(sid_dir, ignore_errors=True)
            raise

    def _cleanup_shm(self, sid: str) -> None:
        self.pool.drop(sid)
        path = Path(self.state_path(sid))
        try:
            if path.parent.name == sid:
                shutil.rmtree(path.parent, ignore_errors=True)
        except Exception:
            pass

    def _proc_alive(self, row: Dict[str, Any]) -> bool:
        sid = row["id"]
        proc = self._active_procs.get(sid)
        if proc is not None:
            try:
                return proc.poll() is None
            except Exception:
                pass
        pid = row.get("worker_pid") or row.get("pgid")
        if not pid:
            return False
        return Path(f"/proc/{int(pid)}").exists()

    @staticmethod
    def _killpg(pgid: Optional[int], sig: int) -> bool:
        if not pgid:
            return False
        try:
            os.killpg(int(pgid), sig)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            return False

    def _fail_session(self, row: Dict[str, Any], message: str) -> None:
        sid = row["id"]
        self._update_status(sid, "failed", ("starting", "running", "paused", "stopping"),
                            message=message, stopped_at=utc_now())
        self._killpg(row.get("pgid"), signal.SIGTERM)
        self._killpg(row.get("pgid"), signal.SIGKILL)
        proc = self._active_procs.pop(sid, None)
        if proc is not None:
            try:
                proc.wait(timeout=0.2)
            except Exception:
                pass
        self._cleanup_shm(sid)

    def _open_buffer(self, sid: str):
        path = self.state_path(sid)
        if not os.path.exists(path):
            return None
        return self.pool.get(sid, path)

    def monitor_once(self) -> None:
        now = self._time()
        if not hasattr(self, "_stall_track"):
            self._stall_track: Dict[str, Tuple[int, float]] = {}
        for row in self.active_sessions():
            sid = row["id"]
            status = row["status"]
            if status == "stopping":
                continue
            if not self._proc_alive(row):
                self._fail_session(row, "worker exited")
                continue
            if status == "starting":
                if now - _parse_iso(row.get("created_at")) > self.start_timeout:
                    self._fail_session(row, f"start timeout ({self.start_timeout:.0f}s)")
                    continue
                try:
                    buf = self._open_buffer(sid)
                except Exception:
                    buf = None
                if buf is None:
                    continue
                try:
                    ready = buf.all_ready()
                    frame = buf.processed.read()
                except Exception:
                    continue
                if ready and frame.meta.valid:
                    self._update_status(sid, "running", ("starting",), started_at=utc_now())
                continue

            # running / paused
            try:
                buf = self._open_buffer(sid)
                if buf is None:
                    self._fail_session(row, "state buffer missing")
                    continue
                sim_state = buf.sim_state()
                sim_state_label = "paused" if sim_state == 1 else "running"
                if sim_state_label != status:
                    self._update_status(sid, sim_state_label, ("running", "paused"))
                    status = sim_state_label
                heartbeat = buf.worker_heartbeat()
                now_ns = int(now * 1e9)
                if heartbeat and (now_ns - heartbeat) > self.heartbeat_timeout * 1e9:
                    self._fail_session(row, "worker heartbeat timeout")
                    continue
                step_ctr, _ = buf.sim_counters()
                prev = self._stall_track.get(sid)
                if prev is None or prev[0] != step_ctr:
                    self._stall_track[sid] = (step_ctr, now)
                elif sim_state == 0 and (now - prev[1]) > self.stall_timeout:
                    self._fail_session(row, "simulation step stalled")
                    continue
            except (StateBufferError, OSError):
                self._fail_session(row, "state buffer unreadable")
                continue
            except Exception:
                continue

    async def monitor_forever(self, interval: float = 0.5) -> None:
        while True:
            try:
                self.monitor_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await self._sleep(interval)

    def start_monitor(self) -> None:
        if self._monitor_task is None or self._monitor_task.done():
            self._monitor_task = asyncio.create_task(self.monitor_forever())

    async def stop_sid(self, sid: str, wait_worker: float = 8.0,
                       term_wait: float = 3.0) -> Dict[str, Any]:
        row = self.get_by_sid(sid)
        if row is None:
            raise SessionNotFound("session not found")
        if row["status"] in ("stopped", "failed"):
            return row
        updated = self._update_status(sid, "stopping", ("starting", "running", "paused"))
        if not updated:
            return self.get_by_sid(sid)
        try:
            buf = self._open_buffer(sid)
            if buf is not None:
                buf.set_stop_flag(1)
        except Exception:
            pass
        deadline = self._time() + wait_worker
        while self._proc_alive(row) and self._time() < deadline:
            await self._sleep(0.1)
        if self._proc_alive(row):
            self._killpg(row.get("pgid"), signal.SIGTERM)
            deadline2 = self._time() + term_wait
            while self._proc_alive(row) and self._time() < deadline2:
                await self._sleep(0.1)
            if self._proc_alive(row):
                self._killpg(row.get("pgid"), signal.SIGKILL)
                await self._sleep(0.1)
        proc = self._active_procs.pop(sid, None)
        if proc is not None:
            try:
                proc.wait(timeout=0.5)
            except Exception:
                pass
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET status='stopped', stopped_at=? "
                "WHERE id=? AND status='stopping'", (utc_now(), sid))
        self._cleanup_shm(sid)
        if hasattr(self, "_stall_track"):
            self._stall_track.pop(sid, None)
        return self.get_by_sid(sid)

    def _require_active(self, sid: str) -> Dict[str, Any]:
        row = self.get_active_by_sid(sid)
        if row is None:
            raise SessionNotFound("no active session")
        return row

    def pause_sid(self, sid: str, paused: bool) -> Dict[str, Any]:
        row = self._require_active(sid)
        if row["status"] not in ("running", "paused"):
            raise InvalidSessionState(f"session is {row['status']}")
        buf = self._open_buffer(row["id"])
        if buf is None:
            raise InvalidSessionState("state buffer not ready")
        buffers.apply_pause(buf, paused)
        return row

    def reset_sid(self, sid: str) -> Dict[str, Any]:
        row = self._require_active(sid)
        if row["status"] not in ("running", "paused"):
            raise InvalidSessionState(f"session is {row['status']}")
        buf = self._open_buffer(row["id"])
        if buf is None:
            raise InvalidSessionState("state buffer not ready")
        buffers.apply_reset(buf)
        return row

    def view_sid(self, sid: str, op: str, dx: float = 0.0, dy: float = 0.0,
                 dz: float = 0.0) -> Dict[str, Any]:
        row = self._require_active(sid)
        if row["status"] not in ("running", "paused"):
            raise InvalidSessionState(f"session is {row['status']}")
        buf = self._open_buffer(row["id"])
        if buf is None:
            raise InvalidSessionState("state buffer not ready")
        buffers.apply_view(buf, op, dx, dy, dz)
        return row

    def set_input(self, sid: str, servo: float = None, left: float = None,
                  right: float = None) -> bool:
        row = self._require_active(sid)
        if row["status"] not in ("running", "paused"):
            raise InvalidSessionState(f"session is {row['status']}")
        buf = self._open_buffer(row["id"])
        if buf is None:
            return False
        return buffers.apply_input(buf, servo, left, right)

    @staticmethod
    def _find_pgid_members(pgid: Optional[int], sid: str) -> List[int]:
        """Find live processes in pgid that carry FOGSIM_SID=<sid> in environ."""
        if not pgid:
            return []
        found: List[int] = []
        marker = f"FOGSIM_SID={sid}".encode() + b"\0"
        try:
            entries = list(Path("/proc").iterdir())
        except Exception:
            return found
        for p in entries:
            if not p.name.isdigit():
                continue
            try:
                stat = (p / "stat").read_text()
                rp = stat.rfind(")")
                rest = stat[rp + 2:].split()
                if len(rest) < 3 or int(rest[2]) != int(pgid):
                    continue
                env = (p / "environ").read_bytes()
                if marker in env or f"FOGSIM_SID={sid}\n".encode() in env:
                    found.append(int(p.name))
            except Exception:
                continue
        return found

    def _cleanup_stale_xvfb(self) -> None:
        # Only do this inside a container (PID 1) or when explicitly enabled:
        # never risk deleting a developer's X locks on the host.
        if os.getpid() != 1 and os.environ.get("FOGSIM_CLEAN_XVFB") != "1":
            return
        try:
            for lock in Path("/tmp").glob(".X*-lock"):
                try:
                    pid = int(lock.read_text().strip().split()[0])
                except Exception:
                    continue
                if not Path(f"/proc/{pid}").exists():
                    try:
                        lock.unlink()
                        disp = lock.name[2:-5]
                        sock = Path("/tmp/.X11-unix") / f"X{disp}"
                        if sock.exists():
                            sock.unlink()
                    except OSError:
                        pass
        except Exception:
            pass

    def reconcile(self) -> None:
        """Startup cleanup: kill orphaned session pgids, fail stale rows, wipe shm."""
        for row in self.active_sessions():
            sid = row["id"]
            members = self._find_pgid_members(row.get("pgid"), sid)
            if members:
                self._killpg(row.get("pgid"), signal.SIGTERM)
                deadline = time.monotonic() + 0.5
                while time.monotonic() < deadline and self._find_pgid_members(row.get("pgid"), sid):
                    time.sleep(0.05)
                if self._find_pgid_members(row.get("pgid"), sid):
                    self._killpg(row.get("pgid"), signal.SIGKILL)
            self._update_status(sid, "failed", ACTIVE_STATUSES,
                                message="portal restarted", stopped_at=utc_now())
            self.pool.drop(sid)
        shm_root = Path(buffers.shm_root())
        if shm_root.is_dir():
            for entry in shm_root.iterdir():
                try:
                    if entry.is_dir():
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink()
                except OSError:
                    pass
        self._cleanup_stale_xvfb()

    def delete_session(self, sid: str) -> bool:
        """Delete one stopped/failed session record and its files.

        Active sessions must be stopped first.
        """
        if not isinstance(sid, str) or not sid or "/" in sid or "\\" in sid or sid in (".", ".."):
            raise SessionNotFound("session not found")
        row = self.get_by_sid(sid)
        if row is None:
            raise SessionNotFound("session not found")
        if row["status"] in ACTIVE_STATUSES:
            raise InvalidSessionState(f"session is {row['status']}; stop it before deleting")
        proc = self._active_procs.pop(sid, None)
        if proc is not None:
            try:
                if proc.poll() is None:
                    self._killpg(row.get("pgid"), signal.SIGKILL)
            except Exception:
                pass
        self._cleanup_shm(sid)
        if hasattr(self, "_stall_track"):
            self._stall_track.pop(sid, None)
        sid_dir = self.session_dir(sid)
        try:
            if sid_dir.resolve().parent != self.sessions_dir.resolve():
                raise SessionError("refusing to delete outside sessions directory")
        except FileNotFoundError:
            pass
        shutil.rmtree(sid_dir, ignore_errors=True)
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM sessions WHERE id=? AND status IN ('stopped','failed')", (sid,))
            return cur.rowcount > 0

    async def delete_by_sid(self, sid: str, stop_active: bool = False) -> bool:
        row = self.get_by_sid(sid)
        if row is None:
            raise SessionNotFound("session not found")
        if row["status"] in ACTIVE_STATUSES:
            if not stop_active:
                raise InvalidSessionState(
                    f"session is {row['status']}; confirm stop & delete")
            await self.stop_sid(row["id"])
            row = self.get_by_sid(row["id"])
            if row is None:
                return True
        return self.delete_session(row["id"])

    def delete_finished(self) -> int:
        removed = 0
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM sessions WHERE status IN ('stopped','failed')"
            ).fetchall()
        for row in rows:
            try:
                if self.delete_session(row["id"]):
                    removed += 1
            except (SessionNotFound, InvalidSessionState):
                continue
        return removed

    def cleanup_retention(self, keep_count: int = 50, keep_days: float = 7.0) -> int:
        now = self._time()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, status, created_at, stopped_at FROM sessions "
                "WHERE status IN ('stopped','failed') ORDER BY created_at DESC"
            ).fetchall()
        removed = 0
        for idx, row in enumerate(rows):
            ts = _parse_iso(row["stopped_at"] or row["created_at"])
            too_old = bool(ts) and (now - ts) > keep_days * 86400.0
            if idx >= keep_count or too_old:
                d = self.session_dir(row["id"])
                if row["id"] in self._active_procs:
                    continue
                if d.exists():
                    shutil.rmtree(d, ignore_errors=True)
                self._cleanup_shm(row["id"])
                with self._connect() as conn:
                    conn.execute("DELETE FROM sessions WHERE id=? AND status IN ('stopped','failed')",
                                 (row["id"],))
                removed += 1
        return removed

    async def shutdown(self) -> None:
        self._stopping = True
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except (asyncio.CancelledError, Exception):
                pass
            self._monitor_task = None
        rows = [r for r in self.active_sessions()
                if r["status"] in ("starting", "running", "paused")]
        if rows:
            await asyncio.gather(*(self.stop_sid(r["id"]) for r in rows),
                                 return_exceptions=True)
        self.pool.close_all()




