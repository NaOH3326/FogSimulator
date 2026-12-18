"""Sandboxed user-program runner for one FogSim session.

The program sees a read-only workspace, a read-only SDK and only the current
session's ``api.sock``. It never sees state.bin, /data or host environment.
"""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

from .sandbox import (
    SandboxError, _kill_group, build_sandbox_command, resolve_backend,
)

DEFAULT_RUN_TIMEOUT = 120.0
DEFAULT_RUN_LOG_BYTES = 1024 * 1024
DEFAULT_RUN_MEMORY_MB = 8192
ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])")


def run_timeout() -> float:
    try:
        value = float(os.environ.get("FOGSIM_RUN_TIMEOUT", "") or DEFAULT_RUN_TIMEOUT)
    except Exception:
        return DEFAULT_RUN_TIMEOUT
    return value if value > 0 else DEFAULT_RUN_TIMEOUT


def run_log_bytes() -> int:
    try:
        value = int(os.environ.get("FOGSIM_CONTROLLER_LOG_BYTES", "")
                    or DEFAULT_RUN_LOG_BYTES)
    except Exception:
        return DEFAULT_RUN_LOG_BYTES
    return value if value > 0 else DEFAULT_RUN_LOG_BYTES


def run_memory_mb() -> int:
    try:
        value = int(os.environ.get("FOGSIM_RUN_MEMORY_MB", "")
                    or DEFAULT_RUN_MEMORY_MB)
    except Exception:
        return DEFAULT_RUN_MEMORY_MB
    return max(256, value)


def clean_output(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = ANSI_RE.sub("", text)
    return "".join(
        ch for ch in text
        if ch == "\n" or ch == "\t" or (ord(ch) >= 32 and ord(ch) != 127))


def truncate_output(text: str, limit: Optional[int] = None) -> str:
    limit = int(limit or run_log_bytes())
    data = text.encode("utf-8", "replace")
    if len(data) <= limit:
        return text
    marker = f"[... truncated {len(data) - limit} bytes ...]\n".encode("utf-8")
    if limit <= len(marker):
        return data[-limit:].decode("utf-8", "replace")
    return marker.decode("utf-8") + data[-(limit - len(marker)):].decode(
        "utf-8", "replace")


@dataclass
class RunResult:
    ok: bool
    status: str  # ok | runtime_error | timeout | stopped
    returncode: int
    timed_out: bool
    output: str
    duration_ms: int
    backend: str
    truncated: bool = False
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        return {
            "ok": self.ok, "status": self.status,
            "returncode": self.returncode, "timed_out": self.timed_out,
            "duration_ms": self.duration_ms, "backend": self.backend,
            "truncated": self.truncated, "error": self.error,
            "output_bytes": len(self.output.encode("utf-8", "replace")),
        }


def _command_script(run_command: str) -> str:
    quoted = shlex.quote(run_command)
    # stdbuf makes C/C++ stdio line-buffered even when stdout is a file;
    # stdbuf's LD_PRELOAD is inherited by child processes. Fall back safely.
    return (
        "if command -v stdbuf >/dev/null 2>&1; then\n"
        f"  exec stdbuf -oL -eL /bin/bash --noprofile --norc -c {quoted}\n"
        "else\n"
        f"  exec /bin/bash --noprofile --norc -c {quoted}\n"
        "fi\n"
    )


class ProgramProcess:
    """Start and supervise one sandboxed user program."""

    def __init__(self, *, workspace: Path, api_socket_path: Path, session: str,
                 run_command: str, sdk_dir: Optional[Path] = None,
                 timeout_s: Optional[float] = None, backend: Optional[str] = None,
                 memory_mb: Optional[int] = None, fsize_mb: int = 200,
                 max_procs: int = 256,
                 max_output_bytes: Optional[int] = None):
        self.workspace = Path(workspace).resolve()
        self.api_socket_path = Path(api_socket_path).resolve()
        self.session = str(session)
        self.run_command = run_command
        self.sdk_dir = Path(sdk_dir) if sdk_dir is not None else Path(
            os.environ.get("FOGSIM_SDK_DIR", "/opt/fogsim"))
        self.timeout_s = float(timeout_s) if timeout_s is not None else run_timeout()
        self.backend_arg = backend
        self.memory_mb = int(memory_mb) if memory_mb is not None else run_memory_mb()
        self.fsize_mb = int(fsize_mb)
        self.max_procs = int(max_procs)
        self.max_output_bytes = int(max_output_bytes or run_log_bytes())
        self._stop_event = threading.Event()
        self._proc: Optional[subprocess.Popen] = None
        self._out = None
        self._started_at = 0.0
        self._backend_name = "unknown"

    @property
    def pid(self) -> Optional[int]:
        return int(self._proc.pid) if self._proc is not None else None

    @property
    def backend_name(self) -> str:
        return self._backend_name

    def stop(self) -> None:
        self._stop_event.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            _kill_group(proc)

    def start(self) -> "ProgramProcess":
        backend_name = resolve_backend(self.backend_arg)
        script = _command_script(self.run_command)
        argv, cwd, env = build_sandbox_command(
            backend_name, self.workspace, self.sdk_dir, script,
            timeout_s=self.timeout_s, memory_mb=self.memory_mb,
            fsize_mb=self.fsize_mb, max_procs=self.max_procs,
            workspace_readonly=True, api_socket_path=self.api_socket_path,
            fogsim_session=self.session,
        )
        self._out = tempfile.TemporaryFile()
        try:
            self._proc = subprocess.Popen(
                argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=self._out, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True,
            )
        except OSError as exc:
            self._out.close()
            self._out = None
            raise SandboxError(f"failed to start program sandbox ({backend_name}): {exc}")
        self._backend_name = backend_name
        self._started_at = time.monotonic()
        return self

    def wait(self, timeout_s: Optional[float] = None) -> RunResult:
        if self._proc is None:
            return RunResult(False, "runtime_error", -1, False, "",
                             0, self._backend_name, error="program not started")
        timeout = float(timeout_s) if timeout_s is not None else self.timeout_s
        timed_out = False
        stopped = False
        deadline = self._started_at + max(0.1, timeout)
        while True:
            if self._stop_event.is_set():
                stopped = True
                _kill_group(self._proc)
                returncode = self._wait_after_kill()
                break
            rc = self._proc.poll()
            if rc is not None:
                returncode = int(rc)
                break
            if time.monotonic() >= deadline:
                timed_out = True
                _kill_group(self._proc)
                returncode = self._wait_after_kill()
                break
            time.sleep(0.02)
        duration_ms = int((time.monotonic() - self._started_at) * 1000)
        output = ""
        truncated = False
        out = self._out
        if out is not None:
            try:
                out.seek(0, os.SEEK_END)
                total = out.tell()
                keep = max(1, self.max_output_bytes)
                read_len = min(total, keep)
                out.seek(max(0, total - read_len))
                data = out.read(read_len)
                output = clean_output(data.decode("utf-8", "replace"))
                truncated = total > read_len
                self._out = None
            except Exception:
                output = ""
            finally:
                try:
                    out.close()
                except Exception:
                    pass
        if stopped:
            status = "stopped"
            error = "stopped"
        elif timed_out:
            status = "timeout"
            error = f"program timeout after {timeout:g}s"
        elif returncode == 0:
            status = "ok"
            error = None
        else:
            status = "runtime_error"
            error = f"program exited with code {returncode}"
        return RunResult(
            ok=(status == "ok"), status=status, returncode=int(returncode),
            timed_out=timed_out, output=output, duration_ms=duration_ms,
            backend=self._backend_name, truncated=truncated, error=error,
        )

    def _wait_after_kill(self) -> int:
        try:
            return int(self._proc.wait(timeout=2.0))
        except subprocess.TimeoutExpired:
            try:
                self._proc.kill()
                return int(self._proc.wait(timeout=1.0))
            except Exception:
                return -signal.SIGKILL

