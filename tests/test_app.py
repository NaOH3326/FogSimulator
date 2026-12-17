from __future__ import annotations

import json

from fastapi.testclient import TestClient

from portal.app import create_app
from tests.util import SpawnRecorder


def test_portal_smoke(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_API_PORT", "0")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    monkeypatch.setenv("FOGSIM_ALGO_TIMEOUT_MS", "1000")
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

        # Envconfig management + session form optional selection.
        page = client.get("/envconfigs")
        assert page.status_code == 200
        assert 'id="envconfig-builder"' in page.text and 'type="range"' in page.text
        assert 'name="fog.visibility_m"' in page.text
        assert 'name="camera.noise_gaussian_sigma"' in page.text
        assert 'name="imu.scale_error.5"' in page.text
        assert "foggy_demo" in page.text and "Ideal 重置" in page.text
        js = client.get("/static/envconfig.js")
        assert js.status_code == 200 and "collectConfig" in js.text
        assert "aspect-ratio: 16 / 9" in css
        env_data = {
            "schema_version": 1, "id": "foggy", "seed": 7,
            "fog": {"enabled": True, "visibility_m": 3.0},
            "camera": {"noise_gaussian_sigma": 5.0},
            "imu": {"extra_accel_noise": 0.2},
        }
        r = client.post("/envconfigs/upload", data={"name": "foggy"},
                        files={"envconfig_json": ("envconfig.json",
                                                  json.dumps(env_data).encode(),
                                                  "application/json")})
        assert r.status_code == 303
        r = client.get("/envconfigs")
        assert r.status_code == 200 and "foggy" in r.text
        r = client.post("/envconfigs/upload", data={"name": "bad"},
                        files={"envconfig_json": ("envconfig.json",
                                                  b'{"schema_version":1,"id":"bad","fog":{"visibility_m":-1}}',
                                                  "application/json")})
        assert r.status_code == 400
        # Interactive builder creates a validated envconfig from form fields.
        mgr = app.state.manager
        build_data = {
            "name": "formfog", "description": "from builder", "seed": "11",
            "fog.enabled": "1", "fog.visibility_m": "3.2",
            "fog.fog_type": "LINEAR",
            "fog.color_rgb.0": "210", "fog.color_rgb.1": "220",
            "fog.color_rgb.2": "230",
            "camera.noise_gaussian_sigma": "6", "camera.jpeg_quality_cap": "75",
            "imu.extra_accel_noise": "0.1",
        }
        r = client.post("/envconfigs/create", data=build_data)
        assert r.status_code == 303
        assert r.headers["location"] == "/envconfigs?created=formfog"
        built = json.loads((mgr.envconfigs_dir / "formfog.json").read_text())
        assert built["id"] == "formfog" and built["seed"] == 11
        assert built["fog"]["enabled"] is True and built["fog"]["visibility_m"] == 3.2
        assert built["camera"]["noise_gaussian_sigma"] == 6.0
        assert built["camera"]["jpeg_quality_cap"] == 75
        r = client.get("/envconfigs?created=formfog")
        assert r.status_code == 200 and "formfog" in r.text and "已保存" in r.text
        r = client.post("/envconfigs/create", data=build_data)
        assert r.status_code == 400
        r = client.post("/envconfigs/create", data={**build_data, "overwrite": "1"})
        assert r.status_code == 303
        r = client.post("/envconfigs/create",
                        data={**build_data, "name": "badform", "fog.visibility_m": "0"})
        assert r.status_code == 400

        mgr = app.state.manager
        mgr._spawn = SpawnRecorder(pid=777001)
        r = client.post("/sessions/new", data={
            "token": "smoke", "world": "demo", "vehicle": "demo_car",
            "envconfig": "foggy"})
        assert r.status_code == 303 and r.headers["location"] == "/s/smoke"
        row = mgr.get_active_by_token("smoke")
        assert row is not None and row["status"] == "starting"
        assert row["envconfig"] == "foggy"
        snap = json.loads((mgr.session_dir(row["id"]) / "envconfig.json").read_text())
        assert snap["fog"]["enabled"] is True and snap["fog"]["visibility_m"] == 3.0
        assert snap["camera"]["noise_gaussian_sigma"] == 5.0
        assert snap["imu"]["extra_accel_noise"] == 0.2
        r = client.get("/s/smoke")
        assert r.status_code == 200 and "smoke" in r.text and "Free View" in r.text
        assert "/s/smoke/cam.mjpg" in r.text and "/s/smoke/free.mjpg" in r.text
        assert "/s/smoke/user.mjpg" in r.text and "NO SIGNAL" in r.text
        assert "下位机回传" in r.text
        r = client.get("/s/smoke/status")
        assert r.status_code == 200 and "starting" in r.text
        r = client.get("/s/smoke/session.json")
        assert r.status_code == 200
        info = r.json()
        assert info["host"] == "testserver" and info["api_port"] > 0
        assert info["token"] == "smoke" and info["world"] == "demo"
        assert info["envconfig"] == "foggy"
        st = client.get("/s/smoke/user/state")
        assert st.status_code == 200
        js = st.json()
        assert js["has_signal"] is False and js["connected"] is False
        assert js["timeout_ms"] == 1000
        assert client.get("/s/smoke/logs/worker.log").status_code == 200
        assert client.get("/s/smoke/logs/../secret").status_code == 404
        r = client.post("/sessions/new", data={
            "token": "smoke", "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303 and r.headers["location"] == "/s/smoke?existing=1"
        r = client.post("/sessions/new", data={
            "token": "..", "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 400
        r = client.post("/sessions/new", data={
            "token": "noenv", "world": "demo", "vehicle": "demo_car",
            "envconfig": "missing"})
        assert r.status_code == 400
        r = client.post("/s/smoke/view", json={"op": "orbit", "dx": 1, "dy": 0})
        assert r.status_code == 409
        r = client.post("/s/smoke/pause")
        assert r.status_code == 409
        assert client.get("/s/nope").status_code == 404

        # Active session cannot be deleted without explicit stop confirmation.
        sid = row["id"]
        r = client.post(f"/sessions/{sid}/delete")
        assert r.status_code == 409
        # Finish the fake session, then delete its record + files.
        mgr._update_status(sid, "failed", ("starting",), message="test done")
        mgr._active_procs.pop(sid, None)
        sdir = mgr.session_dir(sid)
        assert sdir.exists()
        r = client.post(f"/sessions/{sid}/delete")
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert mgr.get_by_sid(sid) is None and not sdir.exists()
        # Token is reusable immediately after deleting the record.
        r = client.post("/sessions/new", data={
            "token": "smoke", "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303
        row2 = mgr.get_active_by_token("smoke")
        assert row2 is not None and row2["id"] != sid
        # Stop & Delete active session via route.
        mgr._active_procs[row2["id"]].rc = 0
        r = client.post(f"/sessions/{row2['id']}/delete", data={"stop": "1"})
        assert r.status_code == 303
        assert mgr.get_by_sid(row2["id"]) is None

        # Clear-finished removes all stopped/failed records.
        r = client.post("/sessions/new", data={
            "token": "old1", "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303
        row3 = mgr.get_active_by_token("old1")
        mgr._update_status(row3["id"], "failed", ("starting",), message="done")
        mgr._active_procs.pop(row3["id"], None)
        r = client.post("/sessions/clear-finished")
        assert r.status_code == 303
        assert mgr.get_by_sid(row3["id"]) is None
