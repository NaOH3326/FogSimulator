from __future__ import annotations

import time

from fastapi.testclient import TestClient

from portal.app import create_app


AUTH = {"Authorization": "Bearer secret-key"}


def _fake_running(manager):
    """Replace Webots start with a synchronous preparing -> running transition."""
    def fake_start(sid, webots_mode=None):
        manager.update_status(sid, "running", ("preparing",))
        return manager.get_by_sid(sid)
    manager.start_simulation = fake_start


def _wait_job(client, jid, timeout=8.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        r = client.get(f"/api/v1/headless/runs/{jid}", headers=AUTH)
        assert r.status_code == 200
        last = r.json()
        if last["status"] not in ("queued", "running", "preparing"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {last}")


def test_headless_job_success_shell_logs_and_cleanup(
        data_dir, shm_root, monkeypatch, sdk_dir):
    monkeypatch.setenv("FOGSIM_API_KEY", "secret-key")
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    app = create_app(data_dir=str(data_dir))
    with TestClient(app) as client:
        mgr = app.state.manager
        jobmgr = app.state.job_manager
        _fake_running(mgr)
        source = (
            "print('hello-job', flush=True)\n"
            "print('{\"metric\": 42}', flush=True)\n"
        )
        r = client.post(
            "/api/v1/headless/runs", headers=AUTH,
            data={"world": "demo", "vehicle": "demo_car",
                  "mode": "fast", "timeout_s": "5"},
            files={"file": ("app.py", source.encode(), "text/plain")},
        )
        assert r.status_code in (200, 202), r.text
        job = r.json()
        jid = job["job_id"]
        assert job["sid"]
        assert job["mode"] == "fast"
        final = _wait_job(client, jid)
        assert final["status"] == "ok", final
        assert final["exit_code"] == 0
        assert final["timed_out"] is False
        assert final["error"] in (None, "")
        assert final["run_command"] == "python3 -u app.py"

        result = client.get(f"/api/v1/headless/runs/{jid}/result", headers=AUTH)
        assert result.status_code == 200
        body = result.json()
        assert body["status"] == "ok"
        names = {item["name"] for item in body["logs"]}
        assert {"compile.log", "controller.log", "shell.log"} <= names
        shell = client.get(f"/api/v1/headless/runs/{jid}/shell", headers=AUTH)
        assert shell.status_code == 200
        assert "=== compile (ok) ===" in shell.text
        assert "hello-job" in shell.text and '{"metric": 42}' in shell.text
        assert "[run ok]" in shell.text
        ctrl = client.get(
            f"/api/v1/headless/runs/{jid}/logs/controller.log", headers=AUTH)
        assert ctrl.status_code == 200 and "hello-job" in ctrl.text
        assert client.get(f"/api/v1/headless/runs/{jid}/shell").status_code == 401
        assert client.get("/api/v1/headless/runs/nope", headers=AUTH).status_code == 404

        sid = job["sid"]
        assert mgr.get_by_sid(sid)["status"] == "stopped"
        removed = jobmgr.cleanup_expired(now=time.time() + 99999)
        assert removed >= 1
        assert client.get(f"/api/v1/headless/runs/{jid}", headers=AUTH).status_code == 404
        assert mgr.get_by_sid(sid) is None
        assert not mgr.session_dir(sid).exists()


def test_headless_live_output_and_cancel(
        data_dir, shm_root, monkeypatch, sdk_dir):
    monkeypatch.setenv("FOGSIM_API_KEY", "secret-key")
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    app = create_app(data_dir=str(data_dir))
    with TestClient(app) as client:
        mgr = app.state.manager
        _fake_running(mgr)
        mgr.monitor_once = lambda: None
        source = (
            "import time\n"
            "print('live-first', flush=True)\n"
            "time.sleep(2.5)\n"
            "print('live-second', flush=True)\n"
        )
        r = client.post(
            "/api/v1/headless/runs", headers=AUTH,
            data={"world": "demo", "vehicle": "demo_car",
                  "mode": "fast", "timeout_s": "10"},
            files={"file": ("app.py", source.encode(), "text/plain")},
        )
        assert r.status_code in (200, 202), r.text
        job = r.json()
        jid = job["job_id"]
        seen_live = False
        deadline = time.time() + 5.0
        while time.time() < deadline:
            log = client.get(
                f"/api/v1/headless/runs/{jid}/logs/controller.log", headers=AUTH)
            if log.status_code == 200 and "live-first" in log.text:
                current = client.get(
                    f"/api/v1/headless/runs/{jid}", headers=AUTH).json()
                if current["status"] == "running":
                    seen_live = True
                    break
            time.sleep(0.05)
        assert seen_live, "stdout was not visible while the program was running"
        final = _wait_job(client, jid, timeout=10.0)
        assert final["status"] == "ok", final
        ctrl = client.get(
            f"/api/v1/headless/runs/{jid}/logs/controller.log", headers=AUTH)
        assert "live-first" in ctrl.text and "live-second" in ctrl.text

        r = client.post(
            "/api/v1/headless/runs", headers=AUTH,
            data={"world": "demo", "vehicle": "demo_car",
                  "mode": "fast", "timeout_s": "30"},
            files={"file": ("sleep.py", b"import time\nprint('sleepy', flush=True)\ntime.sleep(30)\n",
                            "text/plain")},
        )
        assert r.status_code in (200, 202), r.text
        job2 = r.json()
        jid2, sid2 = job2["job_id"], job2["sid"]
        deadline = time.time() + 5.0
        while time.time() < deadline:
            state = client.get(
                f"/api/v1/headless/runs/{jid2}", headers=AUTH).json()
            if state["status"] == "running":
                break
            time.sleep(0.05)
        else:
            raise AssertionError("job did not start running")
        c = client.post(f"/api/v1/headless/runs/{jid2}/cancel", headers=AUTH)
        assert c.status_code == 200, c.text
        body = c.json()
        assert body["status"] == "cancelled", body
        assert body["timed_out"] is False
        final2 = client.get(f"/api/v1/headless/runs/{jid2}", headers=AUTH).json()
        assert final2["status"] == "cancelled", final2
        assert mgr.get_by_sid(sid2)["status"] == "stopped"
        again = client.post(f"/api/v1/headless/runs/{jid2}/cancel", headers=AUTH)
        assert again.status_code == 200 and again.json()["status"] == "cancelled"


def test_headless_compile_error_and_auth(data_dir, shm_root, monkeypatch, sdk_dir):
    monkeypatch.setenv("FOGSIM_API_KEY", "secret-key")
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    monkeypatch.setenv("FOGSIM_SDK_DIR", str(sdk_dir))
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    app = create_app(data_dir=str(data_dir))
    with TestClient(app) as client:
        assert client.post(
            "/api/v1/headless/runs",
            data={"world": "demo", "vehicle": "demo_car"},
            files={"file": ("bad.c", b"int main(void) { nope }\n", "text/plain")},
        ).status_code == 401
        r = client.post(
            "/api/v1/headless/runs", headers=AUTH,
            data={"world": "demo", "vehicle": "demo_car"},
            files={"file": ("bad.c", b"int main(void) { nope }\n", "text/plain")},
        )
        assert r.status_code == 200, r.text
        job = r.json()
        assert job["status"] == "compile_error"
        jid = job["job_id"]
        shell = client.get(f"/api/v1/headless/runs/{jid}/shell", headers=AUTH)
        assert shell.status_code == 200
        assert "error:" in shell.text
        # Invalid world/vehicle returns 400 without leaving a session behind.
        r = client.post(
            "/api/v1/headless/runs", headers=AUTH,
            data={"world": "missing", "vehicle": "demo_car"},
            files={"file": ("app.py", b"print(1)\n", "text/plain")},
        )
        assert r.status_code == 400
        jobmgr = app.state.job_manager
        jobmgr.cleanup_expired(now=time.time() + 99999)
        assert client.get(f"/api/v1/headless/runs/{jid}", headers=AUTH).status_code == 404
