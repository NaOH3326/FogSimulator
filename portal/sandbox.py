"""Sandboxed command execution for compilation (nsjail / bubblewrap / local)."""

from __future__ import annotations

import functools
import math
import os
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SANDBOX_MODES = ("auto", "nsjail", "bwrap", "local")
DEFAULT_MAX_OUTPUT_BYTES = 1024 * 1024


class SandboxError(RuntimeError):
    pass


@dataclass
class ExecResult:
    returncode: int
    output: str
    timed_out: bool
    backend: str
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


def _which(name: str) -> Optional[str]:
    return shutil.which(name)


def _probe(name: str, exe: str) -> bool:
    if name == "bwrap":
        cmd = [exe, "--ro-bind", "/", "/", "--unshare-all", "--", "/bin/true"]
    elif name == "nsjail":
        # Container runtimes generally reject procfs mounts; use the same
        # --disable_proc mode as the real compile sandbox for the probe.
        cmd = [exe, "-Mo", "--quiet", "--chroot", "/", "--disable_proc",
               "--", "/bin/true"]
    else:
        return False
    try:
        result = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=3.0, check=False,
        )
        return result.returncode == 0
    except Exception:
        return False


@functools.lru_cache(maxsize=1)
def _auto_backend() -> str:
    for name in ("nsjail", "bwrap"):
        exe = _which(name)
        if exe and _probe(name, exe):
            return name
    raise SandboxError(
        "no usable sandbox backend: neither nsjail nor bubblewrap works; "
        "set FOGSIM_SANDBOX=nsjail|bwrap|local (local is for development only)")


def clear_backend_cache() -> None:
    _auto_backend.cache_clear()


def resolve_backend(mode: Optional[str] = None) -> str:
    mode = (mode or os.environ.get("FOGSIM_SANDBOX", "auto")).strip().lower() or "auto"
    if mode == "auto":
        return _auto_backend()
    if mode == "local":
        return "local"
    if mode in ("nsjail", "bwrap"):
        if not _which(mode):
            raise SandboxError(f"sandbox backend '{mode}' is not installed")
        return mode
    raise SandboxError(f"unknown FOGSIM_SANDBOX mode: {mode!r}")


def _inner_env(inner_workspace: str, inner_sdk: str,
               extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    sdk = inner_sdk.rstrip("/") or "/opt/fogsim"
    ws = inner_workspace.rstrip("/") or "/workspace"
    env = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": "/tmp",
        "TMPDIR": "/tmp",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "dumb",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "FOGSIM_SDK_DIR": sdk,
        "FOGSIM_INCLUDE_DIR": f"{sdk}/include",
        "FOGSIM_LIB_DIR": f"{sdk}/lib",
        "C_INCLUDE_PATH": f"{sdk}/include",
        "CPLUS_INCLUDE_PATH": f"{sdk}/include",
        "LIBRARY_PATH": f"{sdk}/lib",
        "LD_LIBRARY_PATH": f"{sdk}/lib",
        "PYTHONPATH": f"{sdk}/python:{ws}",
        "SIM_API_LIB": f"{sdk}/lib/libsim_api.so",
    }
    if extra:
        env.update({str(k): str(v) for k, v in extra.items()})
    return env


def _inner_argv(script: str) -> List[str]:
    return ["/bin/bash", "--noprofile", "--norc", "-euo", "pipefail", "-c", script]


def _limit_prefix(timeout_s: float, memory_mb: int, cpu_s: Optional[int],
                  fsize_mb: int, max_procs: int) -> str:
    cpu = int(cpu_s) if cpu_s is not None else max(1, int(math.ceil(timeout_s)))
    return (
        f"ulimit -t {cpu} 2>/dev/null || true\n"
        f"ulimit -v {int(memory_mb) * 1024} 2>/dev/null || true\n"
        # RLIMIT_FSIZE is measured in 512-byte blocks in bash.
        f"ulimit -f {int(fsize_mb) * 2048} 2>/dev/null || true\n"
        "ulimit -n 256 2>/dev/null || true\n"
    )


def build_sandbox_command(
    backend: str,
    workspace: Path,
    sdk_dir: Path,
    script: str,
    *,
    timeout_s: float = 30.0,
    memory_mb: int = 1024,
    cpu_s: Optional[int] = None,
    fsize_mb: int = 200,
    max_procs: int = 64,
    extra_env: Optional[Dict[str, str]] = None,
    workspace_readonly: bool = False,
    api_socket_path: Optional[Path] = None,
    fogsim_session: Optional[str] = None,
) -> Tuple[List[str], Optional[str], Optional[Dict[str, str]]]:
    """Build (argv, cwd, env) for the selected backend."""
    workspace = Path(workspace).resolve()
    sdk_dir = Path(sdk_dir).resolve()
    script = _limit_prefix(timeout_s, memory_mb, cpu_s, fsize_mb, max_procs) + script
    inner = _inner_argv(script)

    def runtime_env(inner_sock: str) -> Dict[str, str]:
        extra = dict(extra_env or {})
        if api_socket_path is not None:
            extra["FOGSIM_API_SOCK"] = inner_sock
        if fogsim_session is not None:
            extra["FOGSIM_SESSION"] = fogsim_session
        return extra

    if backend == "local":
        sock = str(Path(api_socket_path).resolve()) if api_socket_path else ""
        env = _inner_env(str(workspace), str(sdk_dir), runtime_env(sock))
        env["PATH"] = os.environ.get("PATH", env["PATH"])
        return inner, str(workspace), env

    env = _inner_env(
        "/workspace", "/opt/fogsim",
        runtime_env("/run/fogsim/api.sock" if api_socket_path is not None else ""))
    if backend == "bwrap":
        exe = _which("bwrap")
        if not exe:
            raise SandboxError("bubblewrap (bwrap) is not installed")
        argv = [exe, "--die-with-parent", "--unshare-all",
                "--ro-bind", "/usr", "/usr"]
        # Ubuntu usrmerge: bind the top-level system links without exposing
        # /data, /home, /root, or any host session directory.
        for name in ("bin", "sbin", "lib", "lib64"):
            path = Path("/") / name
            if path.is_symlink():
                argv += ["--symlink", os.readlink(path), f"/{name}"]
            elif path.is_dir():
                argv += ["--ro-bind", str(path), f"/{name}"]
        if Path("/etc").is_dir():
            argv += ["--ro-bind", "/etc", "/etc"]
        # Do not mount procfs: container runtimes often reject proc mounts,
        # and compilation does not require /proc. Keep the host /proc hidden.
        argv += ["--dev", "/dev", "--tmpfs", "/tmp"]
        if sdk_dir.is_dir():
            argv += ["--dir", "/opt/fogsim",
                     "--ro-bind", str(sdk_dir), "/opt/fogsim"]
        argv += ["--ro-bind" if workspace_readonly else "--bind",
                 str(workspace), "/workspace"]
        if api_socket_path is not None:
            # Mount only the session API socket, never state.bin.
            argv += ["--dir", "/run/fogsim",
                     "--bind", str(Path(api_socket_path).resolve()),
                     "/run/fogsim/api.sock"]
        if Path("/dev/shm").exists():
            argv += ["--tmpfs", "/dev/shm"]
        argv += ["--clearenv"]
        for key, value in env.items():
            argv += ["--setenv", key, value]
        argv += ["--chdir", "/workspace", "--", *inner]
        parent_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": "/tmp", "LANG": "C.UTF-8",
        }
        return argv, None, parent_env

    if backend == "nsjail":
        exe = _which("nsjail")
        if not exe:
            raise SandboxError("nsjail is not installed")
        if cpu_s is None:
            cpu_s = max(1, int(math.ceil(timeout_s)))
        timeout_int = max(1, int(math.ceil(timeout_s)))
        # Use env -i inside the jail so only the explicit environment survives.
        env_argv = ["/usr/bin/env", "-i"]
        env_argv += [f"{k}={v}" for k, v in env.items()]
        env_argv += inner
        argv = [
            exe, "-Mo", "--quiet", "--chroot", "/", "--cwd", "/workspace",
            "--hostname", "fogsim",
            "--time_limit", str(timeout_int),
            "--rlimit_as", str(int(memory_mb)),
            "--rlimit_cpu", str(int(cpu_s)),
            "--rlimit_nofile", "256",
            "--rlimit_nproc", str(int(max_procs)),
            "--rlimit_fsize", str(int(fsize_mb)),
            # Docker containers cannot mount procfs; hide the host /proc with
            # an empty tmpfs instead of leaving it visible in the jail.
            "--disable_proc",
        ]
        if sdk_dir.is_dir():
            argv += ["--bindmount_ro", f"{sdk_dir}:/opt/fogsim"]
        argv += ["--bindmount_ro" if workspace_readonly else "--bindmount",
                 f"{workspace}:/workspace"]
        if api_socket_path is not None:
            # Dockerfile provides the empty /run/fogsim/api.sock mountpoint.
            argv += ["--bindmount",
                     f"{Path(api_socket_path).resolve()}:/run/fogsim/api.sock"]
        argv += ["--tmpfsmount", "/tmp", "--tmpfsmount", "/proc"]
        for hidden in ("/data", "/dev/shm"):
            if Path(hidden).exists():
                argv += ["--tmpfsmount", hidden]
        argv += ["--", *env_argv]
        parent_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": "/tmp", "LANG": "C.UTF-8",
        }
        return argv, None, parent_env
    raise SandboxError(f"unknown sandbox backend: {backend!r}")


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def run_sandboxed(
    *,
    workspace: Path,
    sdk_dir: Optional[Path] = None,
    script: str,
    timeout_s: float = 30.0,
    memory_mb: int = 1024,
    cpu_s: Optional[int] = None,
    fsize_mb: int = 200,
    max_procs: int = 64,
    extra_env: Optional[Dict[str, str]] = None,
    backend: Optional[str] = None,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
) -> ExecResult:
    """Execute a bash script in the sandbox and capture merged stdout/stderr."""
    sdk = Path(sdk_dir) if sdk_dir is not None else Path(
        os.environ.get("FOGSIM_SDK_DIR", "/opt/fogsim"))
    backend_name = resolve_backend(backend)
    argv, cwd, env = build_sandbox_command(
        backend_name, Path(workspace), sdk, script,
        timeout_s=timeout_s, memory_mb=memory_mb, cpu_s=cpu_s,
        fsize_mb=fsize_mb, max_procs=max_procs, extra_env=extra_env,
    )
    # Capture to a temp file instead of a pipe so unbounded output cannot
    # deadlock or exhaust memory; only the tail is retained for logs.
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(
                argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True,
            )
        except OSError as exc:
            raise SandboxError(f"failed to start sandbox ({backend_name}): {exc}")
        timed_out = False
        try:
            returncode = proc.wait(timeout=max(0.1, float(timeout_s)))
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_group(proc)
            try:
                returncode = proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                returncode = -signal.SIGKILL
        out.seek(0, os.SEEK_END)
        total = out.tell()
        keep = max(1, int(max_output_bytes))
        read_len = min(total, keep)
        out.seek(max(0, total - read_len))
        data = out.read(read_len)
    return ExecResult(
        returncode=int(returncode), output=data.decode("utf-8", "replace"),
        timed_out=timed_out, backend=backend_name, truncated=total > read_len,
    )

