from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from portal.app import create_app
from tests.util import SpawnRecorder


def test_portal_smoke(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_API_PORT", "0")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    app = create_app(data_dir=str(data_dir))
    with TestClient(app, follow_redirects=False) as client:
        r = client.get("/")
        assert r.status_code in (302, 303, 307) and r.headers["location"] == "/login"
        r = client.post("/login", data={"password": "wrong"})
        assert r.status_code == 401
        r = client.post("/login", data={"password": "pw"})
        assert r.status_code == 303
        r = client.get("/")
        assert r.status_code == 200 and "FogSim" in r.text and "demo" in r.text
        assert "designed by" in r.text and "钠的水溶液" in r.text
        css = client.get("/static/style.css").text
        assert ".views { display: flex; flex-direction: column;" in css
        r = client.get("/worlds")
        assert r.status_code == 200 and "demo" in r.text
        assert "/worlds/demo/track.png" in r.text
        assert client.get("/worlds/demo/track.png").status_code == 200
        r = client.get("/vehicles")
        assert r.status_code == 200 and "demo_car" in r.text
        assert client.get("/static/htmx.min.js").status_code == 200

        mgr = app.state.manager
        mgr._spawn = SpawnRecorder(pid=777001)
        r = client.post("/sessions/new", data={
            "token": "smoke", "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303 and r.headers["location"] == "/s/smoke"
        row = mgr.get_active_by_token("smoke")
        assert row is not None and row["status"] == "starting"
        r = client.get("/s/smoke")
        assert r.status_code == 200 and "smoke" in r.text and "Free View" in r.text
        assert "/s/smoke/cam.mjpg" in r.text and "/s/smoke/free.mjpg" in r.text
        r = client.get("/s/smoke/status")
        assert r.status_code == 200 and "starting" in r.text
        r = client.get("/s/smoke/session.json")
        assert r.status_code == 200
        info = r.json()
        assert info["host"] == "testserver" and info["api_port"] > 0
        assert info["token"] == "smoke" and info["world"] == "demo"
        assert client.get("/s/smoke/logs/worker.log").status_code == 200
        assert client.get("/s/smoke/logs/../secret").status_code == 404
        r = client.post("/sessions/new", data={
            "token": "smoke", "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303 and r.headers["location"] == "/s/smoke?existing=1"
        r = client.post("/sessions/new", data={
            "token": "..", "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 400
        r = client.post("/s/smoke/view", json={"op": "orbit", "dx": 1, "dy": 0})
        assert r.status_code == 409
        r = client.post("/s/smoke/pause")
        assert r.status_code == 409
        assert client.get("/s/nope").status_code == 404
        # mark failed so app shutdown doesn't try to stop a fake process
        mgr._update_status(row["id"], "failed", ("starting",), message="test done")
        mgr._active_procs.pop(row["id"], None)
