from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from portal.app import create_app
from portal.runner import ProgramProcess
from portal.sessions import InvalidSessionState
from tests.util import (
    SpawnRecorder, insert_session, make_state_buffer, start_gateway_thread,
    wait_for,
)
from core.state import StateBuffer

ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def gateway(manager):
    gw, stop = start_gateway_thread(manager)
    try:
        yield gw
    finally:
        stop()


def test_program_process_local_output_timeout_and_stop(tmp_path, monkeypatch, sdk_dir):
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))
    ws = tmp_path / "ws"
    ws.mkdir()
    _write(ws / "app.py", (
        "import os\n"
        "print('hello-runner', flush=True)\n"
        "print('session=' + os.environ.get('FOGSIM_SESSION', ''), flush=True)\n"
        "print('sock=' + os.environ.get('FOGSIM_API_SOCK', ''), flush=True)\n"
    ))
    sock = tmp_path / "api.sock"
    pp = ProgramProcess(workspace=ws, api_socket_path=sock, session="sid-1",
                        run_command="python3 -u app.py", timeout_s=5,
                        backend="local").start()
    res = pp.wait()
    assert res.ok and res.status == "ok", res
    assert "hello-runner" in res.output
    assert "session=sid-1" in res.output
    assert f"sock={sock}" in res.output

    _write(ws / "slow.py", "import time\ntime.sleep(5)\n")
    pp2 = ProgramProcess(workspace=ws, api_socket_path=sock, session="sid-1",
                         run_command="python3 -u slow.py", timeout_s=0.3,
                         backend="local").start()
    res2 = pp2.wait()
    assert res2.status == "timeout" and res2.timed_out
    assert res2.duration_ms < 3000

    pp3 = ProgramProcess(workspace=ws, api_socket_path=sock, session="sid-1",
                         run_command="python3 -u slow.py", timeout_s=10,
                         backend="local").start()
    time.sleep(0.1)
    pp3.stop()
    res3 = pp3.wait()
    assert res3.status == "stopped"


def test_bwrap_program_mounts_only_api_socket(tmp_path, monkeypatch, sdk_dir):
    bwrap = shutil.which("bwrap")
    if not bwrap:
        pytest.skip("bwrap not installed")
    probe = subprocess.run(
        [bwrap, "--ro-bind", "/", "/", "--unshare-all", "--", "/bin/true"],
        capture_output=True)
    if probe.returncode != 0:
        pytest.skip("bwrap namespaces unavailable")
    monkeypatch.setenv("FOGSIM_SANDBOX", "bwrap")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))
    sock_path = tmp_path / "api.sock"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_path))
    srv.listen(1)
    srv.settimeout(5.0)
    received = {}

    def serve():
        try:
            conn, _ = srv.accept()
            with conn:
                received["data"] = conn.recv(32)
                conn.sendall(b"pong")
        except Exception as exc:
            received["error"] = str(exc)
        finally:
            srv.close()

    th = threading.Thread(target=serve, daemon=True)
    th.start()
    ws = tmp_path / "ws"
    _write(ws / "app.py", (
        "import os, socket\n"
        "s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
        "s.connect(os.environ['FOGSIM_API_SOCK'])\n"
        "s.sendall(b'ping')\n"
        "print('reply=' + s.recv(16).decode(), flush=True)\n"
        "print('session=' + os.environ.get('FOGSIM_SESSION', ''), flush=True)\n"
        "print('data=' + str(os.path.exists('/data')), flush=True)\n"
    ))
    pp = ProgramProcess(workspace=ws, api_socket_path=sock_path, session="sid-b",
                        run_command="python3 -u app.py", timeout_s=10).start()
    res = pp.wait()
    th.join(timeout=2.0)
    assert res.ok, res.output + str(received)
    assert "reply=pong" in res.output
    assert "session=sid-b" in res.output
    assert "data=False" in res.output
    assert received.get("data") == b"ping"


def test_manager_auto_run_program_and_shell(manager, gateway, monkeypatch, sdk_dir):
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))
    sid = insert_session(manager, sid="eeee0001", status="running")["id"]
    manager.session_dir(sid).mkdir(parents=True, exist_ok=True)
    buf = make_state_buffer(manager, sid, 128, 72, free_w=8, free_h=6)
    ext = StateBuffer.open(manager.state_path(sid))
    assert wait_for(lambda: os.path.exists(manager.api_socket_path(sid)), 3.0)
    source = (
        "from user.api import py_api\n"
        "print('program-started', flush=True)\n"
        "cfg = py_api.CApiSimConfig()\n"
        "p = py_api.CApiServoParam(config=cfg)\n"
        "r = py_api.CApiServoRuntime()\n"
        "h = py_api.CApiServoHandle()\n"
        "assert py_api.c_api_servo_init(p, r, h) == py_api.ERR_OK\n"
        "r.angle_deg = 2.25\n"
        "assert py_api.c_api_set_servo(h) == py_api.ERR_OK\n"
        "print('program-done', flush=True)\n"
    )
    (manager.workspace_dir(sid)).mkdir(parents=True, exist_ok=True)
    _write(manager.workspace_dir(sid) / "app.py", source)
    upload = manager.upload_workspace(sid, source.encode(), "app.py")
    assert upload["files"] == 1
    compiled = manager.compile_sid(sid)
    assert compiled["ok"] and compiled["run_command"] == "python3 -u app.py"
    info = manager.start_program(sid, timeout_s=5.0)
    assert info["status"] == "starting"
    final = manager.wait_program(sid, timeout=8.0)
    assert final is not None and final["status"] == "ok", final
    assert final["run_command"] == "python3 -u app.py"
    assert wait_for(lambda: abs(ext.read_input().servo_deg - 2.25) < 1e-6)
    assert "program-started" in (manager.session_dir(sid) / "controller.log").read_text()
    shell = manager.shell_text(sid)
    assert "=== compile (ok) ===" in shell
    assert "program-started" in shell and "program-done" in shell
    assert "[run ok]" in shell
    # Running/compiling code is independent of the simulator lifecycle.
    assert "[simulation] stopped" not in shell
    assert manager.get_by_sid(sid)["status"] == "running"
    assert manager.stop_program(sid) is False

    manager.upload_workspace(sid, b"int main(void) { bad syntax }\n", "bad.c")
    with pytest.raises(InvalidSessionState):
        manager.start_program(sid)
    failed = manager.compile_sid(sid)
    assert not failed["ok"]
    with pytest.raises(InvalidSessionState):
        manager.start_program(sid)
    ext.close()
    buf.close()


def test_session_upload_then_compile_and_manual_run(
        data_dir, shm_root, monkeypatch, sdk_dir):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_API_KEY", "secret-key")
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    app = create_app(data_dir=str(data_dir))
    with TestClient(app, follow_redirects=False) as client:
        assert client.post("/login", data={"password": "pw"}).status_code == 303
        mgr = app.state.manager
        mgr._spawn = SpawnRecorder(pid=555001)
        r = client.post("/sessions/new",
                        data={"world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303
        sid = r.headers["location"].removeprefix("/s/")
        mgr.update_status(sid, "running", ("starting",))
        r = client.post(
            f"/s/{sid}/upload",
            files={"file": ("app.py", b"print('manual-run-ok', flush=True)\n",
                            "text/plain")},
        )
        assert r.status_code == 303
        assert not (mgr.session_dir(sid) / "build.json").exists()
        assert mgr.program_info(sid) is None
        assert client.post(f"/s/{sid}/run").status_code == 409
        assert client.post(f"/s/{sid}/compile").status_code == 303
        shell = client.get(f"/s/{sid}/shell")
        assert shell.status_code == 200
        assert "=== compile (ok) ===" in shell.text
        assert "manual-run-ok" not in shell.text
        assert mgr.get_by_sid(sid)["status"] == "running"
        # Manual Run executes the compiled program without touching simulator state.
        r = client.post(f"/s/{sid}/run")
        assert r.status_code == 303
        assert wait_for(
            lambda: (mgr.program_info(sid) or {}).get("status") == "ok", 8.0)
        info = mgr.program_info(sid)
        assert info["run_command"] == "python3 -u app.py"
        assert mgr.get_by_sid(sid)["status"] == "running"
        ctrl = client.get(f"/s/{sid}/logs/controller.log")
        assert ctrl.status_code == 200 and "manual-run-ok" in ctrl.text
        shell = client.get(f"/s/{sid}/shell")
        assert shell.status_code == 200 and "manual-run-ok" in shell.text
        shell_key = client.get(
            f"/s/{sid}/shell", headers={"Authorization": "Bearer secret-key"})
        assert shell_key.status_code == 200 and "manual-run-ok" in shell_key.text

        r = client.post(
            f"/s/{sid}/upload",
            files={"file": ("bad.c", b"int main(void) { bad }\n", "text/plain")},
        )
        assert r.status_code == 303
        assert not (mgr.session_dir(sid) / "build.json").exists()
        assert client.post(f"/s/{sid}/run").status_code == 409
        assert client.post(f"/s/{sid}/compile").status_code == 303
        assert mgr.program_info(sid) is None
        assert mgr.get_by_sid(sid)["status"] == "running"
        shell2 = client.get(f"/s/{sid}/shell")
        assert "compile_error" in shell2.text and "error:" in shell2.text
        assert client.post(f"/s/{sid}/run").status_code == 409


def test_stop_program_without_touching_simulation_and_rerun(
        data_dir, shm_root, monkeypatch, sdk_dir):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    app = create_app(data_dir=str(data_dir))
    with TestClient(app, follow_redirects=False) as client:
        assert client.post("/login", data={"password": "pw"}).status_code == 303
        mgr = app.state.manager
        mgr._spawn = SpawnRecorder(pid=555002)
        r = client.post("/sessions/new",
                        data={"world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303
        sid = r.headers["location"].removeprefix("/s/")
        mgr.update_status(sid, "running", ("starting",))
        src = b"import time\nprint('long-started', flush=True)\ntime.sleep(30)\n"
        assert client.post(f"/s/{sid}/upload",
                           files={"file": ("app.py", src, "text/plain")}).status_code == 303
        assert client.post(f"/s/{sid}/compile").status_code == 303
        for _ in range(2):
            assert client.post(f"/s/{sid}/run").status_code == 303
            assert wait_for(
                lambda: (mgr.program_info(sid) or {}).get("status") == "running",
                5.0)
            assert client.post(f"/s/{sid}/stop-program").status_code == 303
            info = mgr.wait_program(sid, timeout=5.0)
            assert info["status"] == "stopped", info
            assert mgr.get_by_sid(sid)["status"] == "running"
        shell = client.get(f"/s/{sid}/shell").text
        assert "[program] stopped by user" in shell
        assert shell.count("=== run: python3 -u app.py ===") >= 2
