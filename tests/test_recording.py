from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from portal.app import create_app
from tests.util import (
    insert_session, make_state_buffer, wait_for,
)
from worker.state import FrameMeta, StateBuffer


pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None,
                                reason="ffmpeg not installed")


def _feed_frames(ext, w, h, count=20, delay=0.03):
    pixel = bytes([40, 120, 200]) * (w * h)

    def run():
        for i in range(count):
            ext.processed.write(FrameMeta(
                epoch=0, seq=i + 1, valid=1, width=w, height=h,
                format=0, mode=0, quality=80, bytes=len(pixel)), pixel)
            time.sleep(delay)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th


def test_recording_start_stop_and_list(manager, tmp_path):
    sid = insert_session(manager, sid="ffff0001", status="running")["id"]
    manager.session_dir(sid).mkdir(parents=True, exist_ok=True)
    buf = make_state_buffer(manager, sid, 64, 48, free_w=32, free_h=24)
    ext = StateBuffer.open(manager.state_path(sid))
    th = _feed_frames(ext, 64, 48)
    info = manager.recording.start(sid, fps=10, max_duration=3,
                                   max_bytes=50 * 1024 * 1024)
    assert info["status"] == "active" and info["name"].endswith(".mp4")
    assert wait_for(lambda: (manager.recording.active(sid) or {}).get("frames", 0) >= 3,
                    5.0), manager.recording.active(sid)
    stopped = manager.recording.stop(sid)
    th.join(timeout=2.0)
    assert stopped is not None and stopped["status"] == "stopped", stopped
    assert stopped["frames"] >= 3 and stopped["bytes"] > 0
    path = manager.session_dir(sid) / "recordings" / stopped["name"]
    assert path.is_file()
    data = path.read_bytes()
    assert len(data) == stopped["bytes"] and data[4:8] == b"ftyp"
    meta = json.loads((path.parent / (stopped["name"] + ".json")).read_text())
    assert meta["status"] == "stopped" and meta["frames"] == stopped["frames"]
    listed = manager.recording.list(sid)
    assert len(listed) == 1 and listed[0]["url"].endswith(stopped["name"])
    assert manager.recording.active(sid) is None

    # Starting a second recording and halting simulation stops it cleanly.
    ext.processed.write(FrameMeta(epoch=0, seq=50, valid=1, width=64,
                                  height=48, format=0, mode=0, quality=80,
                                  bytes=64 * 48 * 3),
                        bytes([1, 2, 3]) * (64 * 48))
    info2 = manager.recording.start(sid, fps=10, max_duration=3)
    assert wait_for(lambda: (manager.recording.active(sid) or {}).get("frames", 0) >= 1,
                    3.0)
    updated = manager.halt_simulation(sid, "idle", "test halt")
    assert updated["status"] == "idle"
    assert manager.recording.active(sid) is None
    assert len(manager.recording.list(sid)) == 2
    ext.close()
    buf.close()


def test_recording_http_routes(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    app = create_app(data_dir=str(data_dir))
    with TestClient(app, follow_redirects=False) as client:
        assert client.post("/login", data={"password": "pw"}).status_code == 303
        mgr = app.state.manager
        mgr.monitor_once = lambda: None
        sid = insert_session(mgr, sid="ffff0002", status="running")["id"]
        mgr.session_dir(sid).mkdir(parents=True, exist_ok=True)
        buf = make_state_buffer(mgr, sid, 64, 48, free_w=32, free_h=24)
        ext = StateBuffer.open(mgr.state_path(sid))
        th = _feed_frames(ext, 64, 48)
        r = client.post(f"/s/{sid}/recordings/start")
        assert r.status_code == 303
        assert wait_for(
            lambda: (mgr.recording.active(sid) or {}).get("frames", 0) >= 2, 5.0)
        r = client.post(f"/s/{sid}/recordings/stop")
        assert r.status_code == 303
        th.join(timeout=2.0)
        r = client.get(f"/s/{sid}/recordings")
        assert r.status_code == 200
        data = r.json()
        assert data["active"] is None and len(data["recordings"]) == 1
        rec = data["recordings"][0]
        dl = client.get(rec["url"])
        assert dl.status_code == 200
        assert dl.headers["content-type"].startswith("video/mp4")
        assert len(dl.content) > 0 and dl.content[4:8] == b"ftyp"
        assert client.get(f"/s/{sid}/recordings/..mp4").status_code == 404
        assert client.get(f"/s/{sid}/recordings/notfound.mp4").status_code == 404
        page = client.get(f"/s/{sid}")
        assert rec["name"] in page.text and "Start Recording" in page.text
        for marker in ("views-grid", "views-row bottom", "shell-card",
                       "algo-card", 'id="shell-view"'):
            assert marker in page.text
        ext.close()
        buf.close()