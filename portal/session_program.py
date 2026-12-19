"""User-program lifecycle mixin (start/stop/execute/wait)."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from . import runner
from .session_errors import InvalidSessionState, SessionNotFound
from .textutil import truncate_tail
from .timeutil import utc_now


class ProgramState:
    def __init__(self, run_command: str, timeout_s: Optional[float] = None):
        self.run_command = run_command
        self.timeout_s = timeout_s
        self.stop_event = threading.Event()
        self.process: Optional[runner.ProgramProcess] = None
        self.thread: Optional[threading.Thread] = None


_ProgramState = ProgramState


class ProgramMixin:
    def _write_run_json(self, sid: str, payload: Dict[str, Any]) -> None:
        sdir = self.session_dir(sid)
        tmp = sdir / ".run.json.tmp"
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, sdir / "run.json")

    def program_info(self, sid: str) -> Optional[Dict[str, Any]]:
        path = self.session_dir(sid) / "run.json"
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                return None
        with self._program_mu:
            state = self._programs.get(sid)
        if state is not None:
            return {"sid": sid, "status": "starting",
                    "run_command": state.run_command}
        return None

    def stop_program(self, sid: str, wait: bool = True) -> bool:
        with self._program_mu:
            state = self._programs.pop(sid, None)
        if state is None:
            return False
        state.stop_event.set()
        if state.process is not None:
            try:
                state.process.stop()
            except Exception:
                pass
        th = state.thread
        if wait and th is not None and th is not threading.current_thread():
            try:
                th.join(timeout=5.0)
            except Exception:
                pass
        return True

    def _wait_until_ready(self, sid: str, state: _ProgramState) -> Optional[str]:
        deadline = time.monotonic() + max(10.0, self.start_timeout + 15.0)
        while True:
            if state.stop_event.is_set():
                return "stopped"
            row = self.get_by_sid(sid)
            if row is None:
                return "session missing"
            status = row["status"]
            if status in ("running", "paused"):
                return None
            if status in ("failed", "stopped", "preparing", "idle"):
                return f"session is {status}"
            if status == "stopping":
                return "stopped"
            if time.monotonic() >= deadline:
                return "simulation start timeout"
            time.sleep(0.1)

    def _execute_program(self, sid: str, state: _ProgramState) -> Dict[str, Any]:
        started_at = utc_now()
        try:
            (self.session_dir(sid) / "controller.log").write_text(
                "", encoding="utf-8")
        except OSError:
            pass
        self._write_run_json(sid, {
            "sid": sid, "status": "waiting", "run_command": state.run_command,
            "started_at": started_at,
        })
        self.append_shell(sid, f"\n=== run: {state.run_command} ===")
        error = self._wait_until_ready(sid, state)
        if error:
            status = "stopped" if error == "stopped" else "runtime_error"
            payload = {
                "sid": sid, "ok": False, "status": status, "returncode": -1,
                "timed_out": False, "duration_ms": 0, "error": error,
                "run_command": state.run_command, "started_at": started_at,
                "finished_at": utc_now(), "log_path": "controller.log",
            }
            self._write_run_json(sid, payload)
            self.append_shell(sid, f"[run {status}] {error}")
            with self._program_mu:
                if self._programs.get(sid) is state:
                    self._programs.pop(sid, None)
            return payload
        sdir = self.session_dir(sid)
        ws = self.workspace_dir(sid)
        sock = Path(self.api_socket_path(sid))
        pp = runner.ProgramProcess(
            workspace=ws, api_socket_path=sock, session=sid,
            run_command=state.run_command, timeout_s=state.timeout_s,
            output_path=sdir / "controller.log")
        with self._program_mu:
            if state.stop_event.is_set():
                payload = {
                    "sid": sid, "ok": False, "status": "stopped", "returncode": -1,
                    "timed_out": False, "duration_ms": 0, "error": "stopped",
                    "run_command": state.run_command, "started_at": started_at,
                    "finished_at": utc_now(), "log_path": "controller.log",
                }
                self._write_run_json(sid, payload)
                self.append_shell(sid, "[run stopped]")
                if self._programs.get(sid) is state:
                    self._programs.pop(sid, None)
                return payload
            state.process = pp
        try:
            pp.start()
        except Exception as exc:
            payload = {
                "sid": sid, "ok": False, "status": "runtime_error",
                "returncode": -1, "timed_out": False, "duration_ms": 0,
                "error": str(exc), "run_command": state.run_command,
                "started_at": started_at, "finished_at": utc_now(),
                "log_path": "controller.log",
            }
            with self._program_mu:
                if self._programs.get(sid) is state:
                    self._programs.pop(sid, None)
            self._write_run_json(sid, payload)
            self.append_shell(sid, f"[run runtime_error] {exc}")
            return payload
        self._write_run_json(sid, {
            "sid": sid, "status": "running", "run_command": state.run_command,
            "started_at": started_at, "pid": pp.pid,
            "backend": pp.backend_name,
        })
        res = pp.wait()
        output = truncate_tail(res.output, runner.run_log_bytes()) if res.output else ""
        try:
            (sdir / "controller.log").write_text(output, encoding="utf-8")
        except OSError:
            pass
        if output:
            self.append_shell(sid, output)
        payload = {
            "sid": sid, "run_command": state.run_command,
            **res.to_dict(), "started_at": started_at,
            "finished_at": utc_now(), "log_path": "controller.log",
        }
        self._write_run_json(sid, payload)
        tail = f"[run {res.status}] rc={res.returncode} duration_ms={res.duration_ms}"
        if res.error:
            tail += f" {res.error}"
        self.append_shell(sid, tail)
        with self._program_mu:
            if self._programs.get(sid) is state:
                self._programs.pop(sid, None)
        return payload

    def _program_thread_main(self, sid: str, state: _ProgramState) -> None:
        try:
            self._execute_program(sid, state)
        finally:
            with self._program_mu:
                if self._programs.get(sid) is state:
                    self._programs.pop(sid, None)

    def _program_run_command(self, sid: str) -> str:
        row = self.get_active_by_sid(sid)
        if row is None:
            raise SessionNotFound("no active session")
        ws = self.workspace_dir(sid)
        if not ws.is_dir():
            raise InvalidSessionState("workspace is empty; upload code first")
        build_path = self.session_dir(sid) / "build.json"
        if not build_path.is_file():
            raise InvalidSessionState("code is not compiled; compile first")
        try:
            build = json.loads(build_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise InvalidSessionState(f"invalid build metadata: {exc}")
        if not build.get("ok") or not build.get("run_command"):
            raise InvalidSessionState("last compile failed; compile first")
        if row["status"] not in ("starting", "running", "paused"):
            raise InvalidSessionState(
                f"simulation is {row['status']}; reset/start simulation first")
        return str(build["run_command"])

    def start_program(self, sid: str, timeout_s: Optional[float] = None) -> Dict[str, Any]:
        """Start the compiled program in the background (auto-run entry)."""
        run_command = self._program_run_command(sid)
        self.stop_program(sid, wait=True)
        state = _ProgramState(run_command, timeout_s)
        with self._program_mu:
            self._programs[sid] = state
            th = threading.Thread(
                target=self._program_thread_main, args=(sid, state),
                daemon=True, name=f"fogsim-run-{sid}")
            state.thread = th
            th.start()
        return {"sid": sid, "status": "starting", "run_command": run_command}

    def wait_program(self, sid: str, timeout: Optional[float] = None
                     ) -> Optional[Dict[str, Any]]:
        with self._program_mu:
            state = self._programs.get(sid)
        if state is not None and state.thread is not None and \
                state.thread is not threading.current_thread():
            state.thread.join(timeout)
        return self.program_info(sid)

    def run_program_blocking(self, sid: str, timeout_s: Optional[float] = None
                             ) -> Dict[str, Any]:
        """Run the compiled program synchronously (used by headless jobs)."""
        run_command = self._program_run_command(sid)
        self.stop_program(sid, wait=True)
        state = _ProgramState(run_command, timeout_s)
        with self._program_mu:
            self._programs[sid] = state
        try:
            return self._execute_program(sid, state)
        finally:
            with self._program_mu:
                if self._programs.get(sid) is state:
                    self._programs.pop(sid, None)
