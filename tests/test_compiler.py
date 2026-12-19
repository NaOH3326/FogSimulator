from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from portal.app import create_app
from portal.compiler import (
    BuildConfigError, compile_workspace, detect_plan, find_run_command,
    truncate_log,
)
from portal.sandbox import build_sandbox_command, run_sandboxed
from portal.sessions import InvalidSessionState, SessionNotFound
from tests.util import SpawnRecorder, insert_session

ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _local_env(monkeypatch, sdk_dir: Path):
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))


def test_manifest_validation_and_precedence(tmp_path):
    ws = tmp_path / "ws"
    _write(ws / "main.cpp", "int main(){return 0;}\n")
    _write(ws / "build.sh", "exit 9\n")
    _write(ws / "run.sh", "exit 9\n")
    _write(ws / "fogsim.json", json.dumps({
        "language": "cpp",
        "build": ["g++ -std=c++17 main.cpp -o app"],
        "run": "./app",
    }))
    plan = detect_plan(ws)
    assert plan.origin == "manifest" and plan.run_command == "./app"
    assert plan.build_commands == ["g++ -std=c++17 main.cpp -o app"]

    for bad in (
        "{not json",
        json.dumps({"language": "ruby", "build": [], "run": "./a"}),
        json.dumps({"language": "c", "build": [], "run": ""}),
        json.dumps({"language": "c", "build": [123], "run": "./a"}),
    ):
        _write(ws / "fogsim.json", bad)
        with pytest.raises(BuildConfigError):
            detect_plan(ws)


def test_auto_detection_priority_and_errors(tmp_path):
    ws = tmp_path / "ws"
    _write(ws / "main.c", "int main(void){return 0;}\n")
    plan = detect_plan(ws)
    assert plan.origin == "single" and plan.language == "c"
    assert plan.build_commands and "gcc" in plan.build_commands[0]
    assert plan.run_command == "./build/main"

    _write(ws / "Makefile", "all:\n\t@true\n")
    assert detect_plan(ws).origin == "makefile"
    _write(ws / "CMakeLists.txt", "add_executable(main main.c)\n")
    assert detect_plan(ws).origin == "cmake"
    _write(ws / "build.sh", "true\n")
    assert detect_plan(ws).origin == "scripts"
    assert detect_plan(ws).run_command is None and detect_plan(ws).needs_run_scan
    _write(ws / "run.sh", "true\n")
    assert detect_plan(ws).run_command == "bash run.sh"

    py = tmp_path / "py"
    _write(py / "app.py", "print(1)\n")
    plan = detect_plan(py)
    assert plan.language == "python" and plan.build_commands == []
    assert plan.run_command == "python3 -u app.py"

    multi = tmp_path / "multi"
    _write(multi / "a.c", "int main(void){return 0;}\n")
    _write(multi / "b.c", "int main(void){return 0;}\n")
    with pytest.raises(BuildConfigError):
        detect_plan(multi)

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(BuildConfigError):
        detect_plan(empty)


def test_sandbox_command_isolates_env_and_paths(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    sdk = tmp_path / "sdk"
    sdk.mkdir()
    monkeypatch.setenv("FOGSIM_PASSWORD", "secret")
    monkeypatch.setattr(
        "portal.sandbox._which",
        lambda name: f"/usr/bin/{name}" if name in ("bwrap", "nsjail") else None)
    argv, cwd, env = build_sandbox_command(
        "bwrap", ws, sdk, "echo hi", timeout_s=2.0)
    assert "--unshare-all" in argv and "--die-with-parent" in argv
    assert str(ws.resolve()) in argv and str(sdk.resolve()) in argv
    assert env is not None and "FOGSIM_PASSWORD" not in env
    assert argv[argv.index("--") + 1] == "/bin/bash"
    assert "FOGSIM_PASSWORD" not in " ".join(argv)
    assert "FOGSIM_INCLUDE_DIR" in argv

    ns_argv, ns_cwd, ns_env = build_sandbox_command(
        "nsjail", ws, sdk, "echo hi", timeout_s=2.0, memory_mb=256)
    assert ns_cwd is None and ns_env is not None
    assert "-Mo" in ns_argv and "--chroot" in ns_argv
    assert "--rlimit_as" in ns_argv and "--time_limit" in ns_argv
    assert "FOGSIM_PASSWORD" not in " ".join(ns_argv)

    local_argv, local_cwd, local_env = build_sandbox_command(
        "local", ws, sdk, "echo hi")
    assert local_cwd == str(ws.resolve())
    assert "echo hi" in local_argv[-1] and "ulimit -t" in local_argv[-1]
    assert local_env["FOGSIM_SDK_DIR"] == str(sdk.resolve())


def test_compile_single_c_links_prebuilt_sdk(tmp_path, monkeypatch, sdk_dir):
    _local_env(monkeypatch, sdk_dir)
    ws = tmp_path / "ws"
    _write(ws / "main.c", (
        '#include "c_api.h"\n'
        "int main(void) { return c_api_get_fb(0) == ERR_HANDLE_NULL ? 0 : 1; }\n"
    ))
    log = tmp_path / "compile.log"
    res = compile_workspace(ws, log, sdk_dir=sdk_dir)
    assert res.ok and res.status == "ok", res.log
    assert res.run_command == "./build/main"
    assert res.backend == "local"
    assert (ws / "build" / "main").is_file()
    assert log.read_text() == res.log
    assert "$ mkdir -p build" in res.log and "[build ok] run: ./build/main" in res.log
    proc = subprocess.run([str(ws / "build" / "main")], capture_output=True)
    assert proc.returncode == 0, proc.stderr


def test_compile_failure_writes_clean_log(tmp_path, monkeypatch, sdk_dir):
    _local_env(monkeypatch, sdk_dir)
    ws = tmp_path / "ws"
    _write(ws / "bad.c", "int main(void) { this is not C; }\n")
    log = tmp_path / "compile.log"
    res = compile_workspace(ws, log, sdk_dir=sdk_dir)
    assert not res.ok and res.status == "compile_error"
    assert res.returncode != 0 and not res.timed_out
    assert "compile failed with exit code" in res.log
    assert "error:" in res.log
    assert log.read_text() == res.log


def test_compile_timeout_kills_build_process_group(tmp_path, monkeypatch, sdk_dir):
    _local_env(monkeypatch, sdk_dir)
    ws = tmp_path / "ws"
    _write(ws / "build.sh", "sleep 5\n")
    _write(ws / "run.sh", "true\n")
    res = compile_workspace(ws, tmp_path / "compile.log", sdk_dir=sdk_dir,
                            timeout_s=0.3)
    assert not res.ok and res.status == "timeout" and res.timed_out
    assert "compile timeout after 0.3s" in res.log
    assert res.duration_ms < 3000


def test_build_script_ansi_and_log_truncation(tmp_path, monkeypatch, sdk_dir):
    _local_env(monkeypatch, sdk_dir)
    ws = tmp_path / "ws"
    _write(ws / "build.sh", "printf '\\033[31mred\\033[0m\\n'\n")
    _write(ws / "run.sh", "echo run\n")
    res = compile_workspace(ws, tmp_path / "compile.log", sdk_dir=sdk_dir)
    assert res.ok and res.run_command == "bash run.sh"
    assert "red" in res.log and "\x1b" not in res.log
    assert "$ bash build.sh" in res.log
    txt = truncate_log("x" * 1000 + "TAIL", 120)
    assert txt.endswith("TAIL") and "truncated" in txt
    assert len(txt.encode("utf-8")) <= 120


def test_python_single_file_has_no_build_step(tmp_path, monkeypatch, sdk_dir):
    _local_env(monkeypatch, sdk_dir)
    ws = tmp_path / "ws"
    _write(ws / "app.py", "print('hello')\n")
    res = compile_workspace(ws, tmp_path / "compile.log", sdk_dir=sdk_dir)
    assert res.ok and res.status == "ok"
    assert res.run_command == "python3 -u app.py"
    assert "$ (no build step)" in res.log


def test_manifest_build_and_run(tmp_path, monkeypatch, sdk_dir):
    _local_env(monkeypatch, sdk_dir)
    ws = tmp_path / "ws"
    _write(ws / "main.cpp", "int main(){return 0;}\n")
    _write(ws / "fogsim.json", json.dumps({
        "language": "cpp",
        "build": ["g++ -std=c++17 main.cpp -o app"],
        "run": "./app",
    }))
    res = compile_workspace(ws, tmp_path / "compile.log", sdk_dir=sdk_dir)
    assert res.ok and res.run_command == "./app"
    assert (ws / "app").is_file()


def test_cmake_and_makefile_auto_run_scan(tmp_path, monkeypatch, sdk_dir):
    if not (shutil.which("cmake") and shutil.which("ninja") and shutil.which("make")):
        pytest.skip("build tools not installed")
    _local_env(monkeypatch, sdk_dir)
    ws = tmp_path / "cmake"
    _write(ws / "main.c", '#include <stdio.h>\nint main(void){puts("ok");return 0;}\n')
    _write(ws / "CMakeLists.txt",
           "cmake_minimum_required(VERSION 3.16)\n"
           "project(demo C)\nadd_executable(hello main.c)\n")
    res = compile_workspace(ws, tmp_path / "cmake.log", sdk_dir=sdk_dir)
    assert res.ok, res.log
    assert res.run_command == "./build/hello"
    assert (ws / "build" / "hello").is_file()

    mk = tmp_path / "make"
    _write(mk / "main.c", "int main(void){return 0;}\n")
    _write(mk / "Makefile", "all: hello\nhello: main.c\n\tgcc main.c -o hello\n")
    res2 = compile_workspace(mk, tmp_path / "make.log", sdk_dir=sdk_dir)
    assert res2.ok, res2.log
    assert res2.run_command == "./hello"


def test_manager_upload_and_compile(manager, monkeypatch, tmp_path, sdk_dir):
    _local_env(monkeypatch, sdk_dir)
    manager._spawn = SpawnRecorder(pid=333001)
    sid = insert_session(manager, sid="bbbb0001", status="running")["id"]
    manager.session_dir(sid).mkdir(parents=True, exist_ok=True)
    assert manager.workspace_dir(sid) == manager.session_dir(sid) / "workspace"
    with pytest.raises(InvalidSessionState):
        manager.compile_sid(sid)
    info = manager.upload_workspace(sid, b"print('ok')\n", "app.py")
    assert info["files"] == 1 and info["kind"] == "file"
    result = manager.compile_sid(sid)
    assert result["ok"] and result["run_command"] == "python3 -u app.py"
    assert (manager.session_dir(sid) / "compile.log").is_file()
    build = json.loads((manager.session_dir(sid) / "build.json").read_text())
    assert build["status"] == "ok" and build["plan"]["language"] == "python"
    # Re-upload removes stale build metadata until the next compile.
    manager.upload_workspace(sid, b"int main(void){return 0;}\n", "main.c")
    assert not (manager.session_dir(sid) / "compile.log").exists()
    assert not (manager.session_dir(sid) / "build.json").exists()
    with pytest.raises(SessionNotFound):
        manager.upload_workspace("missing", b"x", "x.c")


def test_python_sdk_wrapper_available_in_sandbox(tmp_path, monkeypatch, sdk_dir):
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    ws = tmp_path / "ws"
    _write(ws / "app.py", "from user.api import py_api\nprint(py_api.ERR_OK)\n")
    res = run_sandboxed(workspace=ws, sdk_dir=sdk_dir, script="python3 -u app.py",
                        timeout_s=5.0, backend="local")
    assert res.ok, res.output
    assert res.output.strip() == "0"


def test_bwrap_compile_when_available(tmp_path, monkeypatch, sdk_dir):
    bwrap = shutil.which("bwrap")
    if not bwrap:
        pytest.skip("bwrap not installed")
    probe = subprocess.run(
        [bwrap, "--ro-bind", "/", "/", "--unshare-all", "--", "/bin/true"],
        capture_output=True)
    if probe.returncode != 0:
        pytest.skip("bwrap namespaces unavailable in this environment")
    monkeypatch.setenv("FOGSIM_SANDBOX", "bwrap")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))
    ws = tmp_path / "ws"
    _write(ws / "main.c", '#include "c_api.h"\nint main(void){return 0;}\n')
    res = compile_workspace(ws, tmp_path / "compile.log", sdk_dir=sdk_dir)
    assert res.ok, res.log
    assert res.backend == "bwrap"
    assert (ws / "build" / "main").is_file()


def test_app_upload_compile_and_compile_log_route(data_dir, shm_root, monkeypatch, sdk_dir):
    _local_env(monkeypatch, sdk_dir)
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    app = create_app(data_dir=str(data_dir))
    with TestClient(app, follow_redirects=False) as client:
        assert client.post("/login", data={"password": "pw"}).status_code == 303
        mgr = app.state.manager
        mgr._spawn = SpawnRecorder(pid=444001)
        r = client.post("/sessions/new", data={"world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303
        sid = r.headers["location"].removeprefix("/s/")
        r = client.post(f"/s/{sid}/compile")
        assert r.status_code == 409
        r = client.post(f"/s/{sid}/upload", files={
            "file": ("app.py", b"print('hello')\n", "text/plain")})
        assert r.status_code == 303
        assert (mgr.workspace_dir(sid) / "app.py").is_file()
        assert not (mgr.session_dir(sid) / "build.json").exists()
        r = client.post(f"/s/{sid}/compile")
        assert r.status_code == 303
        log = client.get(f"/s/{sid}/logs/compile.log")
        assert log.status_code == 200 and "no build step" in log.text
        page = client.get(f"/s/{sid}")
        assert f"/s/{sid}/upload" in page.text and f"/s/{sid}/compile" in page.text
        assert 'id="code-panel"' in page.text and "<summary>" not in page.text
