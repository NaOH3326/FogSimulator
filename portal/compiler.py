"""Workspace build detection and compilation orchestration."""

from __future__ import annotations

import json
import os
import re
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .sandbox import SandboxError, run_sandboxed

DEFAULT_COMPILE_TIMEOUT = 30.0
DEFAULT_COMPILE_LOG_BYTES = 512 * 1024
MAX_MANIFEST_BYTES = 64 * 1024
MAX_COMMANDS = 16
MAX_COMMAND_CHARS = 4096

SOURCE_LANGUAGES = {
    ".c": "c",
    ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".c++": "cpp",
    ".py": "python",
}
LANGUAGE_ALIASES = {
    "c": "c",
    "cpp": "cpp", "c++": "cpp", "cxx": "cpp",
    "python": "python", "py": "python", "python3": "python",
}
ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])")


class BuildConfigError(ValueError):
    pass


@dataclass
class BuildPlan:
    language: str
    origin: str
    build_commands: List[str] = field(default_factory=list)
    run_command: Optional[str] = None
    needs_run_scan: bool = False
    source: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "language": self.language,
            "origin": self.origin,
            "build_commands": list(self.build_commands),
            "run_command": self.run_command,
            "needs_run_scan": self.needs_run_scan,
            "source": self.source,
        }


@dataclass
class CompileResult:
    ok: bool
    status: str
    returncode: int
    timed_out: bool
    log: str
    plan: Optional[BuildPlan]
    run_command: Optional[str]
    duration_ms: int
    backend: str
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "returncode": self.returncode,
            "timed_out": self.timed_out,
            "plan": self.plan.to_dict() if self.plan is not None else None,
            "run_command": self.run_command,
            "duration_ms": self.duration_ms,
            "backend": self.backend,
            "error": self.error,
            "log_path": "compile.log",
            "log_bytes": len(self.log.encode("utf-8")),
        }


def compile_timeout() -> float:
    try:
        value = float(os.environ.get("FOGSIM_COMPILE_TIMEOUT", "") or DEFAULT_COMPILE_TIMEOUT)
    except Exception:
        return DEFAULT_COMPILE_TIMEOUT
    return value if value > 0 else DEFAULT_COMPILE_TIMEOUT


def compile_log_bytes() -> int:
    try:
        value = int(os.environ.get("FOGSIM_COMPILE_LOG_BYTES", "") or DEFAULT_COMPILE_LOG_BYTES)
    except Exception:
        return DEFAULT_COMPILE_LOG_BYTES
    return value if value > 0 else DEFAULT_COMPILE_LOG_BYTES


def _clean_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = ANSI_RE.sub("", text)
    return "".join(
        ch for ch in text
        if ch == "\n" or ch == "\t" or (ord(ch) >= 32 and ord(ch) != 127))


def truncate_log(text: str, limit: Optional[int] = None) -> str:
    """Limit a log to its tail while keeping a clear truncation marker."""
    limit = int(limit or compile_log_bytes())
    data = text.encode("utf-8", "replace")
    if len(data) <= limit:
        return text
    marker = f"[... truncated {len(data) - limit} bytes ...]\n".encode("utf-8")
    if limit <= len(marker):
        return data[-limit:].decode("utf-8", "replace")
    tail_len = limit - len(marker)
    tail = data[-tail_len:].decode("utf-8", "replace")
    return marker.decode("utf-8") + tail


def _parse_command_list(value: Any, field_name: str) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        if len(value) > MAX_COMMANDS:
            raise BuildConfigError(f"fogsim.json {field_name} has too many commands")
        items = value
    else:
        raise BuildConfigError(f"fogsim.json {field_name} must be a string or list")
    out: List[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise BuildConfigError(f"fogsim.json {field_name} contains an empty command")
        if len(item) > MAX_COMMAND_CHARS:
            raise BuildConfigError(f"fogsim.json {field_name} command is too long")
        if "\x00" in item:
            raise BuildConfigError(f"fogsim.json {field_name} contains NUL")
        out.append(item)
    return out


def _parse_manifest(workspace: Path) -> Optional[BuildPlan]:
    path = workspace / "fogsim.json"
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file():
        raise BuildConfigError("fogsim.json must be a regular file")
    data = path.read_bytes()
    if len(data) > MAX_MANIFEST_BYTES:
        raise BuildConfigError("fogsim.json is too large")
    try:
        raw = json.loads(data.decode("utf-8"))
    except Exception as exc:
        raise BuildConfigError(f"fogsim.json is not valid JSON: {exc}")
    if not isinstance(raw, dict):
        raise BuildConfigError("fogsim.json must be a JSON object")
    lang_raw = raw.get("language")
    if not isinstance(lang_raw, str) or not lang_raw.strip():
        raise BuildConfigError("fogsim.json requires a language string")
    language = LANGUAGE_ALIASES.get(lang_raw.strip().lower())
    if language is None:
        raise BuildConfigError("fogsim.json language must be c, cpp, or python")
    build_commands = _parse_command_list(raw.get("build"), "build")
    run = raw.get("run")
    if not isinstance(run, str) or not run.strip():
        raise BuildConfigError("fogsim.json requires a non-empty run command")
    if len(run) > MAX_COMMAND_CHARS:
        raise BuildConfigError("fogsim.json run command is too long")
    if "\x00" in run:
        raise BuildConfigError("fogsim.json run command contains NUL")
    return BuildPlan(
        language=language, origin="manifest",
        build_commands=build_commands, run_command=run,
        needs_run_scan=False,
    )


def _root_sources(workspace: Path) -> List[Path]:
    if not workspace.is_dir():
        return []
    out = []
    for entry in workspace.iterdir():
        if entry.is_file() and not entry.is_symlink() and entry.suffix in SOURCE_LANGUAGES:
            out.append(entry)
    return sorted(out, key=lambda p: p.name)


def _single_plan(source: Path) -> BuildPlan:
    language = SOURCE_LANGUAGES[source.suffix]
    name = source.name
    if language == "python":
        return BuildPlan(
            language="python", origin="single", build_commands=[],
            run_command=f"python3 -u {shlex.quote(name)}",
            needs_run_scan=False, source=name,
        )
    stem = source.stem
    out_path = f"build/{stem}"
    quoted = shlex.quote(name)
    if language == "c":
        compiler, std = "gcc", "-std=c11"
    else:
        compiler, std = "g++", "-std=c++17"
    command = (
        f"mkdir -p build && {compiler} {std} -O2 -Wall -Wextra -DC_API_BACKEND_SIM "
        f'-I"$FOGSIM_INCLUDE_DIR" {quoted} '
        f'-L"$FOGSIM_LIB_DIR" -lfogsim_c_api -lsim_api '
        f'-Wl,-rpath,"$FOGSIM_LIB_DIR" -pthread -lm -o {shlex.quote(out_path)}'
    )
    return BuildPlan(
        language=language, origin="single", build_commands=[command],
        run_command=f"./{out_path}" if " " not in out_path else shlex.quote(f"./{out_path}"),
        needs_run_scan=False, source=name,
    )


def detect_plan(workspace: Path) -> BuildPlan:
    workspace = Path(workspace)
    if not workspace.is_dir():
        raise BuildConfigError("workspace directory is missing")
    manifest = _parse_manifest(workspace)
    if manifest is not None:
        return manifest
    sources = _root_sources(workspace)
    single = sources[0] if len(sources) == 1 else None
    language = SOURCE_LANGUAGES[single.suffix] if single is not None else "unknown"
    source_name = single.name if single is not None else None
    build_sh = workspace / "build.sh"
    run_sh = workspace / "run.sh"
    if build_sh.is_file() or run_sh.is_file():
        build_cmds = ["bash build.sh"] if build_sh.is_file() else []
        run_cmd = "bash run.sh" if run_sh.is_file() else None
        return BuildPlan(
            language=language, origin="scripts", build_commands=build_cmds,
            run_command=run_cmd, needs_run_scan=run_cmd is None,
            source=source_name,
        )
    if (workspace / "CMakeLists.txt").is_file():
        return BuildPlan(
            language=language, origin="cmake",
            build_commands=[
                "cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release",
                "cmake --build build -j2",
            ],
            run_command=None, needs_run_scan=True, source=source_name,
        )
    if any((workspace / name).is_file()
           for name in ("Makefile", "makefile", "GNUmakefile")):
        return BuildPlan(
            language=language, origin="makefile", build_commands=["make -j2"],
            run_command=None, needs_run_scan=True, source=source_name,
        )
    if single is not None:
        return _single_plan(single)
    if sources:
        names = ", ".join(p.name for p in sources[:8])
        raise BuildConfigError(
            f"multiple source files found ({names}); add fogsim.json, "
            "build.sh/run.sh, CMakeLists.txt, or Makefile")
    raise BuildConfigError(
        "no build configuration found: add fogsim.json, build.sh/run.sh, "
        "CMakeLists.txt, Makefile, or one source file")


def _cmake_executables(workspace: Path) -> List[str]:
    path = workspace / "CMakeLists.txt"
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    names = re.findall(r"\badd_executable\s*\(\s*([A-Za-z0-9_.+-]+)", text)
    return list(dict.fromkeys(names))


def find_run_command(workspace: Path) -> str:
    """Locate a single compiled ELF executable in the workspace."""
    workspace = Path(workspace)
    candidates: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(workspace):
        dirnames[:] = sorted(
            d for d in dirnames
            if not d.startswith(".") and d not in ("__pycache__", "CMakeFiles")
        )
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(workspace)
            if any(part in ("CMakeFiles", "__pycache__", ".git") for part in rel.parts):
                continue
            if name in ("build.sh", "run.sh"):
                continue
            if path.is_symlink() or not path.is_file():
                continue
            if name.endswith((".so", ".a", ".o", ".pyc", ".cmake")) or ".so." in name:
                continue
            if not os.access(path, os.X_OK):
                continue
            try:
                with open(path, "rb") as fh:
                    if fh.read(4) != b"\x7fELF":
                        continue
            except OSError:
                continue
            candidates.append(rel)
    if len(candidates) == 1:
        return shlex.quote("./" + candidates[0].as_posix())
    if len(candidates) > 1:
        cmake_names = _cmake_executables(workspace)
        matches = [c for c in candidates
                   if c.parent == Path("build") and c.name in cmake_names]
        if len(matches) == 1:
            return shlex.quote("./" + matches[0].as_posix())
        shown = ", ".join(c.as_posix() for c in candidates[:8])
        raise BuildConfigError(
            f"multiple executables found ({shown}); specify run in fogsim.json "
            "or add run.sh")
    raise BuildConfigError(
        "build succeeded but no executable was found; specify run in "
        "fogsim.json or add run.sh")


def compile_workspace(
    workspace: Path,
    log_path: Path,
    *,
    sdk_dir: Optional[Path] = None,
    timeout_s: Optional[float] = None,
    backend: Optional[str] = None,
    extra_env: Optional[Dict[str, str]] = None,
) -> CompileResult:
    """Detect the build plan, compile in the sandbox and write ``compile.log``."""
    start = time.monotonic()
    workspace = Path(workspace)
    log_path = Path(log_path)
    sdk = Path(sdk_dir) if sdk_dir is not None else Path(
        os.environ.get("FOGSIM_SDK_DIR", "/opt/fogsim"))
    timeout = float(timeout_s) if timeout_s is not None else compile_timeout()

    def finish(*, ok: bool, status: str, returncode: int = -1,
               timed_out: bool = False, plan: Optional[BuildPlan] = None,
               run_command: Optional[str] = None, error: Optional[str] = None,
               lines: Optional[List[str]] = None, backend_name: str = "none"
               ) -> CompileResult:
        text = _clean_text("\n".join(lines or []) + "\n")
        text = truncate_log(text)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(text, encoding="utf-8")
        return CompileResult(
            ok=ok, status=status, returncode=int(returncode),
            timed_out=timed_out, log=text, plan=plan, run_command=run_command,
            duration_ms=int((time.monotonic() - start) * 1000),
            backend=backend_name, error=error,
        )

    if not workspace.is_dir():
        msg = "workspace directory is missing"
        return finish(ok=False, status="config_error", error=msg,
                      lines=[f"[build config error] {msg}"])
    try:
        plan = detect_plan(workspace)
    except BuildConfigError as exc:
        return finish(ok=False, status="config_error", error=str(exc),
                      lines=[f"[build config error] {exc}"])

    lines: List[str] = []
    backend_name = backend or os.environ.get("FOGSIM_SANDBOX", "auto")
    if plan.build_commands:
        lines.extend(f"$ {cmd}" for cmd in plan.build_commands)
        script = "\n".join(plan.build_commands)
        try:
            res = run_sandboxed(
                workspace=workspace, sdk_dir=sdk, script=script,
                timeout_s=timeout, backend=backend, extra_env=extra_env,
            )
        except SandboxError as exc:
            lines.append(f"[sandbox error] {exc}")
            return finish(ok=False, status="sandbox_error", error=str(exc),
                          plan=plan, lines=lines)
        backend_name = res.backend
        if res.truncated:
            lines.append("[earlier output truncated]")
        if res.output:
            lines.append(res.output.rstrip("\n"))
        if res.timed_out:
            msg = f"compile timeout after {timeout:g}s"
            lines.append(f"[{msg}]")
            return finish(ok=False, status="timeout", returncode=res.returncode,
                          timed_out=True, plan=plan, error=msg, lines=lines,
                          backend_name=backend_name)
        if res.returncode != 0:
            msg = f"compile failed with exit code {res.returncode}"
            lines.append(f"[{msg}]")
            return finish(ok=False, status="compile_error",
                          returncode=res.returncode, plan=plan, error=msg,
                          lines=lines, backend_name=backend_name)
    else:
        lines.append("$ (no build step)")

    run_command = plan.run_command
    if run_command is None:
        try:
            run_command = find_run_command(workspace)
        except BuildConfigError as exc:
            lines.append(f"[run config error] {exc}")
            return finish(ok=False, status="run_config_error", plan=plan,
                          error=str(exc), lines=lines, backend_name=backend_name)
        plan.run_command = run_command
        plan.needs_run_scan = False

    lines.append(f"[build ok] run: {run_command}")
    return finish(ok=True, status="ok", returncode=0, plan=plan,
                  run_command=run_command, lines=lines, backend_name=backend_name)



