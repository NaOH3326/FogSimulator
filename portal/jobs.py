"""Headless HTTP jobs: upload -> compile -> headless run -> shell/logs."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from typing import Any, Dict, List, Optional

from .envutil import env_float, env_int
from .sessions import SessionError, SessionManager
from .timeutil import parse_iso, utc_now


class JobLimitExceeded(SessionError):
    pass


class JobRateLimitExceeded(JobLimitExceeded):
    pass


def submit_rate_limit() -> int:
    return env_int("FOGSIM_HEADLESS_RATE_LIMIT", 60, lo=1)


class JobNotFound(SessionError):
    pass


def max_active_jobs() -> int:
    return env_int("FOGSIM_MAX_HEADLESS_JOBS", 2, lo=1)


def job_ttl() -> float:
    return env_float("FOGSIM_JOB_TTL", 3600.0, lo=1.0)


def job_keep() -> int:
    return env_int("FOGSIM_JOB_KEEP", 50, lo=1)


def job_cleanup_interval() -> float:
    return env_float("FOGSIM_JOB_CLEANUP_INTERVAL", 60.0, lo=1.0)


JOB_ACTIVE = ("preparing", "running", "queued")
LOG_FILES = ("compile.log", "controller.log", "shell.log",
             "worker.log", "webots.log", "events.log")
JOB_PUBLIC_FIELDS = (
    "job_id", "status", "phase", "sid", "world", "vehicle", "envconfig",
    "mode", "timeout_s", "created_at", "started_at", "finished_at",
    "exit_code", "timed_out", "error", "run_command", "duration_ms",
)


class HeadlessJobManager:
    def __init__(self, sessions: SessionManager):
        self.sessions = sessions
        self.jobs_dir = sessions.data_dir / "headless_jobs"
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._tasks: Dict[str, asyncio.Task] = {}
        self._cleanup_task: Optional[asyncio.Task] = None
        self._submit_times: Dict[str, List[float]] = {}

    def allow_submit(self, identity: str) -> None:
        """Sliding-window per-identity submission rate limit (per minute)."""
        now = time.monotonic()
        times = [t for t in self._submit_times.get(identity, []) if now - t < 60.0]
        if len(times) >= submit_rate_limit():
            self._submit_times[identity] = times
            raise JobRateLimitExceeded(
                f"rate limit exceeded ({submit_rate_limit()}/min)")
        times.append(now)
        self._submit_times[identity] = times

    def load(self) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        for path in sorted(self.jobs_dir.glob("*.json")):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            jid = job.get("job_id")
            if not isinstance(jid, str) or not jid:
                continue
            if job.get("status") in JOB_ACTIVE:
                job["status"] = "failed"
                job["phase"] = "finished"
                job["error"] = "portal restarted"
                job["finished_at"] = utc_now()
                self._persist(jid, job)
            self._jobs[jid] = job

    def _persist(self, jid: str, job: Dict[str, Any]) -> None:
        try:
            self.jobs_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.jobs_dir / f".{jid}.tmp"
            tmp.write_text(json.dumps(job, indent=2), encoding="utf-8")
            os.replace(tmp, self.jobs_dir / f"{jid}.json")
        except OSError:
            pass

    def _get(self, jid: str) -> Dict[str, Any]:
        job = self._jobs.get(jid)
        if job is None:
            raise JobNotFound("job not found")
        return job

    def public(self, job: Dict[str, Any]) -> Dict[str, Any]:
        return {k: job.get(k) for k in JOB_PUBLIC_FIELDS}

    def get(self, jid: str) -> Dict[str, Any]:
        return self.public(self._get(jid))

    def result_payload(self, jid: str) -> Dict[str, Any]:
        job = self._get(jid)
        base = f"/api/v1/headless/runs/{jid}"
        data = self.public(job)
        data["urls"] = {
            "self": base, "result": f"{base}/result",
            "shell": f"{base}/shell", "logs": f"{base}/logs",
            "cancel": f"{base}/cancel",
        }
        data["shell_bytes"] = len(self.shell_text(jid).encode("utf-8"))
        return data

    def active_count(self) -> int:
        return sum(1 for j in self._jobs.values() if j.get("status") in JOB_ACTIVE)

    def shell_text(self, jid: str) -> str:
        job = self._get(jid)
        sid = job.get("sid")
        if not sid:
            return ""
        return self.sessions.shell_text(str(sid))

    def log_names(self, jid: str) -> List[Dict[str, Any]]:
        job = self._get(jid)
        sid = job.get("sid")
        if not sid:
            return []
        sdir = self.sessions.session_dir(str(sid))
        out = []
        for name in LOG_FILES:
            path = sdir / name
            if path.is_file():
                try:
                    out.append({"name": name, "bytes": path.stat().st_size})
                except OSError:
                    pass
        return out

    def log_text(self, jid: str, name: str) -> Optional[str]:
        if name not in LOG_FILES:
            return None
        job = self._get(jid)
        sid = job.get("sid")
        if not sid:
            return None
        path = self.sessions.session_dir(str(sid)) / name
        if not path.is_file():
            return None
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    async def _discard_preparing(self, sid: Optional[str]) -> None:
        if not sid:
            return
        try:
            row = self.sessions.get_by_sid(sid)
            if row is not None and row["status"] == "preparing":
                self.sessions.update_status(
                    sid, "failed", ("preparing",), message="job setup failed",
                    stopped_at=utc_now())
            row = self.sessions.get_by_sid(sid)
            if row is not None and row["status"] not in (
                    "starting", "running", "paused", "stopping"):
                self.sessions.delete_session(sid)
        except Exception:
            pass

    async def create_job(self, *, world: str, vehicle: str,
                         envconfig: Optional[str], filename: str, data: bytes,
                         webots_mode: Optional[str] = None,
                         timeout_s: Optional[float] = None) -> Dict[str, Any]:
        if self.active_count() >= max_active_jobs():
            raise JobLimitExceeded(
                f"too many active headless jobs (limit {max_active_jobs()})")
        jid = secrets.token_hex(8)
        sid: Optional[str] = None
        try:
            row = await asyncio.to_thread(
                self.sessions.create_session, world, vehicle, envconfig,
                start_worker=False, webots_mode=webots_mode)
            sid = row["id"]
            await asyncio.to_thread(
                self.sessions.upload_workspace, sid, data, filename)
            compile_result = await asyncio.to_thread(self.sessions.compile_sid, sid)
        except Exception:
            await self._discard_preparing(sid)
            raise
        job: Dict[str, Any] = {
            "job_id": jid, "status": "preparing", "phase": "compile",
            "sid": sid, "world": world, "vehicle": vehicle,
            "envconfig": envconfig,
            "mode": webots_mode or os.environ.get("WEBOTS_MODE", "realtime"),
            "timeout_s": timeout_s, "created_at": utc_now(), "started_at": None,
            "finished_at": None, "exit_code": None, "timed_out": False,
            "error": None, "run_command": compile_result.get("run_command"),
            "duration_ms": None,
        }
        self._jobs[jid] = job
        if not compile_result.get("ok"):
            cs = str(compile_result.get("status") or "compile_error")
            job["status"] = "compile_timeout" if cs == "timeout" else cs
            job["phase"] = "finished"
            job["error"] = compile_result.get("error")
            job["finished_at"] = utc_now()
            try:
                self.sessions.update_status(
                    sid, "failed", ("preparing",),
                    message=f"compile {compile_result.get('status')}",
                    stopped_at=utc_now())
            except Exception:
                pass
            self._persist(jid, job)
            return self.public(job)
        job["phase"] = "starting"
        job["status"] = "queued"
        try:
            await asyncio.to_thread(
                self.sessions.start_simulation, sid, webots_mode)
        except Exception as exc:
            job["status"] = "failed"
            job["phase"] = "finished"
            job["error"] = str(exc)
            job["finished_at"] = utc_now()
            self._persist(jid, job)
            return self.public(job)
        self._persist(jid, job)
        self._tasks[jid] = asyncio.create_task(self._run_job(jid))
        return self.public(job)

    async def cancel_job(self, jid: str) -> Dict[str, Any]:
        job = self._get(jid)
        if job.get("status") not in JOB_ACTIVE:
            return self.result_payload(jid)
        job["cancel_requested"] = True
        sid = job.get("sid")
        if sid:
            try:
                await asyncio.to_thread(self.sessions.stop_program, str(sid), True)
            except Exception:
                pass
            try:
                await self.sessions.stop_sid(str(sid))
            except Exception:
                pass
        task = self._tasks.get(jid)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 3.0
        while job.get("status") in JOB_ACTIVE and loop.time() < deadline:
            await asyncio.sleep(0.05)
            if task is not None and task.done():
                break
        if job.get("status") in JOB_ACTIVE:
            if task is not None and not task.done():
                task.cancel()
            job["status"] = "cancelled"
            job["phase"] = "finished"
            job["error"] = "cancelled by user"
            job["timed_out"] = False
            job["finished_at"] = utc_now()
            self._persist(jid, job)
        return self.result_payload(jid)

    async def _run_job(self, jid: str) -> None:
        job = self._jobs.get(jid)
        if job is None:
            return
        sid = str(job["sid"])
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + max(60.0, self.sessions.start_timeout + 15.0)
            while True:
                row = await asyncio.to_thread(self.sessions.get_by_sid, sid)
                if row is None:
                    raise RuntimeError("session missing")
                status = row["status"]
                if status == "running":
                    break
                if status in ("failed", "stopped"):
                    raise RuntimeError(
                        f"session {status}: {row.get('message') or ''}".strip())
                if loop.time() >= deadline:
                    raise RuntimeError("simulation start timeout")
                await asyncio.sleep(0.1)
            if job.get("cancel_requested"):
                raise RuntimeError("cancelled by user")
            job["phase"] = "running"
            job["status"] = "running"
            job["started_at"] = utc_now()
            self._persist(jid, job)
            result = await asyncio.to_thread(
                self.sessions.run_program_blocking, sid, job.get("timeout_s"))
            job["phase"] = "finished"
            if job.get("cancel_requested"):
                job["status"] = "cancelled"
                job["error"] = "cancelled by user"
            else:
                job["status"] = result.get("status") or "runtime_error"
                job["error"] = result.get("error")
            job["exit_code"] = result.get("returncode")
            job["timed_out"] = bool(result.get("timed_out"))
            job["duration_ms"] = result.get("duration_ms")
            job["finished_at"] = utc_now()
        except asyncio.CancelledError:
            job["status"] = "cancelled" if job.get("cancel_requested") else "failed"
            job["phase"] = "finished"
            job["error"] = "cancelled by user" if job.get("cancel_requested") else "job cancelled"
            job["finished_at"] = utc_now()
            raise
        except Exception as exc:
            job["phase"] = "finished"
            if job.get("cancel_requested"):
                job["status"] = "cancelled"
                job["error"] = "cancelled by user"
            else:
                job["status"] = "runtime_error" if job.get("started_at") else "failed"
                job["error"] = str(exc)
            job["finished_at"] = utc_now()
        finally:
            self._persist(jid, job)
            try:
                row = await asyncio.to_thread(self.sessions.get_by_sid, sid)
                if row is not None and row["status"] not in ("stopped", "failed"):
                    await self.sessions.stop_sid(sid)
            except Exception:
                pass
            self._tasks.pop(jid, None)

    def cleanup_expired(self, now: Optional[float] = None) -> int:
        now = time.time() if now is None else float(now)
        ttl = job_ttl()
        keep = job_keep()
        finished = [
            j for j in self._jobs.values()
            if j.get("status") not in JOB_ACTIVE
        ]
        finished.sort(
            key=lambda j: parse_iso(j.get("finished_at") or j.get("created_at")),
            reverse=True)
        removed = 0
        for idx, job in enumerate(finished):
            ts = parse_iso(job.get("finished_at") or j.get("created_at"))
            if idx < keep and not (ts and now - ts > ttl):
                continue
            jid = job.get("job_id")
            sid = job.get("sid")
            if sid:
                try:
                    row = self.sessions.get_by_sid(str(sid))
                    if row is not None:
                        if row["status"] in ("starting", "running", "paused",
                                             "stopping", "preparing"):
                            continue
                        self.sessions.delete_session(str(sid))
                except Exception:
                    pass
            try:
                (self.jobs_dir / f"{jid}.json").unlink()
            except OSError:
                pass
            self._jobs.pop(str(jid), None)
            removed += 1
        return removed

    async def cleanup_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(job_cleanup_interval())
                try:
                    self.cleanup_expired()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
        except asyncio.CancelledError:
            pass

    def start_cleanup(self) -> None:
        if self._cleanup_task is None or self._cleanup_task.done():
            self._cleanup_task = asyncio.create_task(self.cleanup_loop())

    async def shutdown(self) -> None:
        task = self._cleanup_task
        self._cleanup_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        tasks = list(self._tasks.values())
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
