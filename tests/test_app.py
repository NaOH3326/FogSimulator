from __future__ import annotations

import json

import cv2
import numpy as np
from fastapi.testclient import TestClient

from portal import auth
from portal.app import create_app
from tests.util import SpawnRecorder


def test_session_ajax_feedback_and_upload_log(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    monkeypatch.setenv("FOGSIM_SANDBOX", "local")
    auth.clear_login_failures()
    app = create_app(data_dir=str(data_dir))
    ajax = {"X-Requested-With": "fetch"}
    with TestClient(app, follow_redirects=False) as client:
        r = client.post("/login", data={"password": "bad"}, headers=ajax)
        assert r.status_code == 401 and r.json()["ok"] is False
        r = client.post("/login", data={"password": "pw"}, headers=ajax)
        assert r.status_code == 200 and r.json()["redirect"] == "/"
        mgr = app.state.manager
        mgr._spawn = SpawnRecorder(pid=661001)
        mgr.monitor_once = lambda: None
        r = client.post("/sessions/new", headers=ajax, data={
            "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 200 and r.json()["ok"] is True
        sid = r.json()["redirect"].removeprefix("/s/")
        mgr.update_status(sid, "running", ("starting",))
        r = client.post(f"/s/{sid}/upload", headers=ajax, files={
            "file": ("app.py", b"print('hi', flush=True)\n", "text/plain")})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True and body["files"] == 1
        assert "已上传 app.py" in body["message"]
        assert "[upload] app.py" in mgr.shell_text(sid)
        r = client.post(f"/s/{sid}/run", headers=ajax)
        assert r.status_code == 409 and r.json()["ok"] is False
        assert "compile" in r.json()["error"]
        r = client.post(f"/s/{sid}/compile", headers=ajax)
        assert r.status_code == 200 and r.json()["ok"] is True
        assert "编译成功" in r.json()["message"]
        r = client.post(f"/s/{sid}/upload", headers=ajax, files={
            "file": ("bad.c", b"int main(void) { bad }\n", "text/plain")})
        assert r.status_code == 200 and r.json()["ok"] is True
        r = client.post(f"/s/{sid}/compile", headers=ajax)
        assert r.status_code == 200 and r.json()["ok"] is False
        assert "编译失败" in r.json()["error"]
        r = client.post(f"/s/{sid}/pause", headers=ajax)
        assert r.status_code == 409 and r.json()["ok"] is False
        page = client.get(f"/s/{sid}")
        assert "app.js" in page.text
        assert "theme.js" in page.text
        assert "background.js" in page.text
        assert "toast-stack" in client.get("/static/style.css").text
        js = client.get("/static/app.js").text
        assert "FogToast" in js and "X-Requested-With" in js
        assert "app.js" in client.get("/login").text
        assert "theme.js" in client.get("/login").text
        assert "background.js" in client.get("/login").text


def test_portal_smoke(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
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
        assert "/static/theme.js?v=" in r.text
        css = client.get("/static/style.css").text
        assert ".views-grid {" in css
        assert ".views-row.bottom {" in css
        assert "@font-face" in css and "Fusion Pixel Mono" in css
        assert ".theme-panel {" in css
        assert ".bg-canvas {" in css and "@keyframes grid-drift" in css
        theme = client.get("/static/theme.js").text
        assert "FogTheme" in theme and "phosphor-green" in theme
        assert "localStorage" in theme and "fogsim:theme-change" in theme
        bg = client.get("/static/background.js").text
        assert "requestAnimationFrame" in bg and "prefers-reduced-motion" in bg
        assert "bg-canvas" in bg
        assert client.get("/static/fonts/fusion-pixel-12px-monospaced-zh_hans.ttf.woff2").status_code == 200
        assert client.get("/static/fonts/fusion-pixel-12px-proportional-zh_hans.ttf.woff2").status_code == 200
        r = client.get("/worlds")
        assert r.status_code == 200 and "demo" in r.text
        assert "theme.js" in r.text
        assert "background.js" in r.text
        assert "/worlds/demo/track.png" in r.text
        assert client.get("/worlds/demo/track.png").status_code == 200
        assert 'id="wg-panel"' in r.text
        assert "/worlds/demo/background" in r.text
        assert "<details class=\"collapsible\" id=\"wg-panel\" >" in r.text
        assert 'id="wg-panel" open' not in r.text
        assert "编辑" in r.text
        edit_page = client.get("/worlds?edit=demo")
        assert edit_page.status_code == 200
        assert "/worlds/demo/edit" in edit_page.text
        assert 'id="wg-edit-data"' in edit_page.text
        assert "保存 World" in edit_page.text
        assert "取消编辑" in edit_page.text and "/worlds?new=1" in edit_page.text
        new_page = client.get("/worlds?new=1")
        assert new_page.status_code == 200
        assert "<details class=\"collapsible\" id=\"wg-panel\" open>" in new_page.text
        assert 'id="wg-edit-data"' not in new_page.text
        assert "取消编辑" not in new_page.text
        meta = {"start": {"x": 0.5, "y": 2.0, "yaw_rad": 0.0},
                "obstacles": [], "qr_codes": [],
                "fog_polygons": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]]}
        r = client.post("/worlds/demo/edit", data={
            "description": "edited", "width_m": "6", "height_m": "4",
            "background": "stars", "world_meta": json.dumps(meta)})
        assert r.status_code == 303
        saved_world = json.loads(
            (app.state.manager.worlds_dir / "demo" / "world.json").read_text())
        assert saved_world["description"] == "edited"
        assert saved_world["track"]["fog_polygons"] == meta["fog_polygons"]
        js = client.get("/static/worldgen.js")
        assert js.status_code == 200 and "onCanvasClick" in js.text
        r = client.get("/vehicles")
        assert r.status_code == 200 and "demo_car" in r.text
        assert 'id="vehicle-gen-panel"' in r.text
        assert 'id="vehicle-gen-panel" open' not in r.text
        vedit = client.get("/vehicles?edit=demo_car")
        assert vedit.status_code == 200 and "/vehicles/demo_car/edit" in vedit.text
        assert "保存 Vehicle" in vedit.text
        assert "取消编辑" in vedit.text and "/vehicles?new=1" in vedit.text
        vnew = client.get("/vehicles?new=1")
        assert vnew.status_code == 200
        assert 'id="vehicle-gen-panel" open' in vnew.text
        assert "取消编辑" not in vnew.text
        r = client.post("/vehicles/demo_car/edit", data={
            "name": "demo_car", "mass_kg": "0.7"})
        assert r.status_code == 303
        edited_vehicle = json.loads(
            (app.state.manager.vehicles_dir / "demo_car.json").read_text())
        assert edited_vehicle["vehicle"]["physics"]["mass_kg"] == 0.7
        assert client.get("/static/htmx.min.js").status_code == 200

        # Envconfig management + session form optional selection.
        page = client.get("/envconfigs")
        assert page.status_code == 200
        assert 'id="envconfig-builder"' in page.text and 'type="range"' in page.text
        assert '<details class="collapsible" id="ec-builder-panel">' in page.text
        assert 'id="ec-builder-panel" open' not in page.text
        assert 'name="fog.visibility_m"' in page.text
        assert 'name="camera.noise_gaussian_sigma"' in page.text
        assert 'name="imu.scale_error.5"' in page.text
        assert "foggy_demo" in page.text and "Ideal 重置" in page.text
        assert "编辑" in page.text
        js = client.get("/static/envconfig.js")
        assert js.status_code == 200 and "collectConfig" in js.text
        assert "editing" in js.text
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
                        data={**build_data, "name": "badform", "fog.visibility_m": "-1"})
        assert r.status_code == 400

        mgr = app.state.manager
        mgr._spawn = SpawnRecorder(pid=777001)
        r = client.post("/sessions/new", data={
            "world": "demo", "vehicle": "demo_car", "envconfig": "foggy"})
        assert r.status_code == 303
        sid = r.headers["location"].removeprefix("/s/")
        row = mgr.get_by_sid(sid)
        assert row is not None and row["status"] == "starting"
        assert row["envconfig"] == "foggy"
        snap = json.loads((mgr.session_dir(sid) / "envconfig.json").read_text())
        assert snap["fog"]["enabled"] is True and snap["fog"]["visibility_m"] == 3.0
        assert snap["camera"]["noise_gaussian_sigma"] == 5.0
        assert snap["imu"]["extra_accel_noise"] == 0.2
        r = client.get(f"/s/{sid}")
        assert r.status_code == 200 and sid in r.text and "Free View" in r.text
        assert "/static/app.js?v=" in r.text
        assert row["api_token"] in r.text and "API" in r.text and "Token" in r.text
        assert f"/s/{sid}/cam.mjpg" in r.text and f"/s/{sid}/free.mjpg" in r.text
        assert f"/s/{sid}/user.mjpg" in r.text and "NO SIGNAL" in r.text
        assert "下位机回传" in r.text
        r = client.get(f"/s/{sid}/status")
        assert r.status_code == 200 and "starting" in r.text
        r = client.get(f"/s/{sid}/session.json")
        assert r.status_code == 200
        info = r.json()
        assert info["sid"] == sid and info["world"] == "demo"
        assert info["envconfig"] == "foggy"
        assert info["api_sock"] == mgr.api_socket_path(sid)
        assert info["api_token"] == row["api_token"]
        assert info["api_port"] == mgr.api_port
        st = client.get(f"/s/{sid}/user/state")
        assert st.status_code == 200
        js = st.json()
        assert js["has_signal"] is False and js["connected"] is False
        assert js["timeout_ms"] == 1000
        assert client.get(f"/s/{sid}/logs/worker.log").status_code == 200
        assert client.get(f"/s/{sid}/logs/events.log").status_code == 200
        assert client.get(f"/s/{sid}/logs/../secret").status_code == 404
        r = client.post("/sessions/new", data={
            "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303
        sid_other = r.headers["location"].removeprefix("/s/")
        assert sid_other != sid
        r = client.post("/sessions/new", data={
            "world": "demo", "vehicle": "demo_car", "envconfig": "missing"})
        assert r.status_code == 400
        r = client.post(f"/s/{sid}/view", json={"op": "orbit", "dx": 1, "dy": 0})
        assert r.status_code == 409
        r = client.post(f"/s/{sid}/pause")
        assert r.status_code == 409
        assert client.get("/s/nope").status_code == 404

        # Active session cannot be deleted without explicit stop confirmation.
        r = client.post(f"/sessions/{sid}/delete")
        assert r.status_code == 409
        # Finish the fake session, then delete its record + files.
        mgr.update_status(sid, "failed", ("starting",), message="test done")
        mgr._active_procs.pop(sid, None)
        sdir = mgr.session_dir(sid)
        assert sdir.exists()
        r = client.post(f"/sessions/{sid}/delete")
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert mgr.get_by_sid(sid) is None and not sdir.exists()
        # A new session gets a new auto-generated sid.
        r = client.post("/sessions/new", data={
            "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303
        sid2 = r.headers["location"].removeprefix("/s/")
        assert sid2 != sid
        row2 = mgr.get_by_sid(sid2)
        assert row2 is not None and row2["status"] == "starting"
        # Stop & Delete active session via route.
        mgr._active_procs[row2["id"]].rc = 0
        r = client.post(f"/sessions/{row2['id']}/delete", data={"stop": "1"})
        assert r.status_code == 303
        assert mgr.get_by_sid(row2["id"]) is None

        # Clear-finished removes all stopped/failed records.
        if sid_other in mgr._active_procs:
            mgr._active_procs[sid_other].rc = 0
        r = client.post("/sessions/new", data={
            "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303
        sid3 = r.headers["location"].removeprefix("/s/")
        mgr.update_status(sid3, "failed", ("starting",), message="done")
        mgr._active_procs[sid3] = mgr._active_procs.get(sid3)
        mgr._active_procs.pop(sid3, None)
        r = client.post("/sessions/clear-finished")
        assert r.status_code == 303
        assert mgr.get_by_sid(sid3) is None

        # Generators: shape world, image world, vehicle + background switch.
        r = client.post("/worlds/generate", data={
            "mode": "shape", "name": "genw", "width_m": "6", "height_m": "4",
            "shape": "oval", "lane_width_m": "0.45", "background": "stars"})
        assert r.status_code == 303 and r.headers["location"] == "/worlds"
        assert (mgr.worlds_dir / "genw" / "world.json").is_file()
        img_bytes = cv2.imencode(".png", np.zeros((20, 30, 3), np.uint8))[1].tobytes()
        meta = json.dumps({
            "start": {"x": 1.0, "y": 1.0, "yaw_rad": 0.0},
            "obstacles": [{
                "id": "ped1", "type": "pedestrian", "x": 2.0, "y": 1.0,
                "diameter_m": 0.4, "height_m": 1.6,
                "motion": {"mode": "loop", "speed_mps": 0.5,
                           "waypoints": [[2.0, 1.0], [3.0, 1.0]]},
            }],
            "fog_polygons": [[[1.0, 2.0], [2.0, 2.0], [2.0, 3.0], [1.0, 3.0]]],
            "qr_codes": [{"id": "qr1", "content": "hi", "x": 2.0, "y": 2.0,
                          "size_m": 0.2, "height_m": 0.2, "yaw_rad": 0.0}],
        })
        r = client.post("/worlds/generate", data={
            "mode": "image", "name": "genimg", "width_m": "4", "height_m": "3",
            "background": "solar_system", "world_meta": meta,
        }, files={"track_image": ("map.png", img_bytes, "image/png")})
        assert r.status_code == 303 and r.headers["location"] == "/worlds"
        saved = json.loads((mgr.worlds_dir / "genimg" / "world.json").read_text())
        assert saved["background"] == "solar_system"
        assert saved["obstacles"][0]["motion"]["mode"] == "loop"
        assert saved["qr_codes"][0]["content"] == "hi"
        assert saved["track"]["fog_polygons"]
        # Generate error re-opens the generator panel.
        r = client.post("/worlds/generate", data={"mode": "image", "name": "noimg"})
        assert r.status_code == 400 and 'id="wg-panel" open' in r.text
        # Per-world background switch.
        r = client.post("/worlds/genw/background", data={"background": "solar_system"})
        assert r.status_code == 303
        assert json.loads((mgr.worlds_dir / "genw" / "world.json").read_text())["background"] == "solar_system"
        r = client.post("/worlds/genw/background", data={"background": "bad"})
        assert r.status_code == 400
        r = client.post("/worlds/nope/background", data={"background": "stars"})
        assert r.status_code == 404
        # Vehicle generator + duplicate overwrite guard.
        r = client.post("/vehicles/generate", data={"name": "gencar", "mass_kg": "0.7"})
        assert r.status_code == 303 and (mgr.vehicles_dir / "gencar.json").is_file()
        r = client.post("/vehicles/generate", data={"name": "gencar", "mass_kg": "0.7"})
        assert r.status_code == 400 and 'id="vehicle-gen-panel" open' in r.text

        # Delete world / vehicle / envconfig entries (and not-found guards).
        r = client.post("/worlds/demo/delete")
        assert r.status_code == 303 and r.headers["location"] == "/worlds"
        assert not (mgr.worlds_dir / "demo").exists()
        assert client.get("/worlds/demo/track.png").status_code == 404
        r = client.post("/worlds/demo/delete")
        assert r.status_code == 404
        r = client.post("/vehicles/demo_car/delete")
        assert r.status_code == 303 and r.headers["location"] == "/vehicles"
        assert not (mgr.vehicles_dir / "demo_car.json").exists()
        r = client.post("/vehicles/demo_car/delete")
        assert r.status_code == 404
        r = client.post("/envconfigs/foggy/delete")
        assert r.status_code == 303 and r.headers["location"] == "/envconfigs"
        assert not (mgr.envconfigs_dir / "foggy.json").exists()
        r = client.post("/envconfigs/foggy/delete")
        assert r.status_code == 404
