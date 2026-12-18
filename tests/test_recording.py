from __future__ import annotations

import json
import shutil
import threading
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from portal.app import create_app
from tests.util import (
    insert_session, make_state_buffer, wait_for,
)
from worker.state import FMT_JPEG, FrameMeta, StateBuffer


pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None,
                                reason="ffmpeg not installed")


def _jpeg_bytes(width=32, height=24):
    img = np.zeros((height, width, 3), dtype=np.uint8)
    img[:, :, 1] = 120
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return bytes(buf)


def _feed_frames(ext, w, h, *, free_w=32, free_h=24, count=20, delay=0.03):
    cam_pixel = bytes([40, 120, 200]) * (w * h)
    free_pixel = bytes([20, 80, 160]) * (free_w * free_h)
    jpg = _jpeg_bytes()

    def run():
        for i in range(count):
            seq = i + 1
            ext.processed.write(FrameMeta(
                epoch=0, seq=seq, valid=1, width=w, height=h,
                format=0, mode=0, quality=80, bytes=len(cam_pixel)), cam_pixel)
            ext.free.write(FrameMeta(
                epoch=0, seq=seq, valid=1, width=free_w, height=free_h,
                format=0, mode=0, quality=80, bytes=len(free_pixel)), free_pixel)
            ext.user.write(FrameMeta(
                epoch=0, seq=seq, valid=1, width=32, height=24,
                format=FMT_JPEG, mode=0, quality=80, bytes=len(jpg)), jpg)
            time.sleep(delay)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th


def _group_ready(manager, sid, min_frames=3):
    group = manager.recording.active(sid)
    if not group:
        return False
    recs = group.get("recordings", [])
    by_label = {r.get("label"): r for r in recs}
    return all(
        by_label.get(label, {}).get("frames", 0) >= min_frames
        for label in ("free", "cam", "algo")
    )


def test_recording_records_three_views_and_lists_downloads(manager):
    sid = insert_session(manager, sid="ffff0001", status="running")["id"]
    manager.session_dir(sid).mkdir(parents=True, exist_ok=True)
    buf = make_state_buffer(manager, sid, 64, 48, free_w=32, free_h=24)
    ext = StateBuffer.open(manager.state_path(sid))
    th = _feed_frames(ext, 64, 48)
    info = manager.recording.start(sid, fps=10, max_duration=3,
                                   max_bytes=50 * 1024 * 1024)
    assert info["group"].startswith("rec_")
    assert {r["label"] for r in info["recordings"]} == {"free", "cam", "algo"}
    assert all(r["name"].endswith(".mp4") for r in info["recordings"])
    assert wait_for(lambda: _group_ready(manager, sid, 3), 5.0), \
        manager.recording.active(sid)
    stopped = manager.recording.stop(sid)
    th.join(timeout=2.0)
    assert stopped is not None
    recs = {r["label"]: r for r in stopped["recordings"]}
    assert set(recs) == {"free", "cam", "algo"}
    for label, rec in recs.items():
        assert rec["status"] == "stopped", (label, rec)
        assert rec["frames"] >= 3 and rec["bytes"] > 0
        assert rec["group"] == info["group"] and rec["view"]
        path = manager.session_dir(sid) / "recordings" / rec["name"]
        assert path.is_file()
        data = path.read_bytes()
        assert len(data) == rec["bytes"] and data[4:8] == b"ftyp"
        meta = json.loads(
            (path.parent / (rec["name"] + ".json")).read_text())
        assert meta["status"] == "stopped" and meta["label"] == label
    listed = manager.recording.list(sid)
    assert len(listed) == 3
    assert {r["label"] for r in listed} == {"free", "cam", "algo"}
    assert all(r["url"].endswith(r["name"]) for r in listed)
    assert manager.recording.active(sid) is None

    # A second group plus halt_simulation still stops all three cleanly.
    th2 = _feed_frames(ext, 64, 48)
    info2 = manager.recording.start(sid, fps=10, max_duration=3)
    assert wait_for(lambda: _group_ready(manager, sid, 1), 3.0)
    updated = manager.halt_simulation(sid, "idle", "test halt")
    assert updated["status"] == "idle"
    assert manager.recording.active(sid) is None
    assert len(manager.recording.list(sid)) == 6
    th2.join(timeout=2.0)
    ext.close()
    buf.close()


def test_recording_http_routes_three_views(data_dir, shm_root, monkeypatch):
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
        assert wait_for(lambda: _group_ready(mgr, sid, 2), 5.0), \
            mgr.recording.active(sid)
        r = client.post(f"/s/{sid}/recordings/stop")
        assert r.status_code == 303
        th.join(timeout=2.0)
        r = client.get(f"/s/{sid}/recordings")
        assert r.status_code == 200
        data = r.json()
        assert data["active"] is None
        assert len(data["recordings"]) == 3
        by_label = {rec["label"]: rec for rec in data["recordings"]}
        assert set(by_label) == {"free", "cam", "algo"}
        for rec in by_label.values():
            dl = client.get(rec["url"])
            assert dl.status_code == 200
            assert dl.headers["content-type"].startswith("video/mp4")
            assert len(dl.content) > 0 and dl.content[4:8] == b"ftyp"
        assert client.get(f"/s/{sid}/recordings/..mp4").status_code == 404
        assert client.get(f"/s/{sid}/recordings/notfound.mp4").status_code == 404
        page = client.get(f"/s/{sid}")
        assert "Start Recording" in page.text
        for label in ("free", "cam", "algo"):
            assert by_label[label]["name"] in page.text
        for marker in ("views-grid", "views-row bottom", "shell-card",
                       "algo-card", 'id="shell-view"'):
            assert marker in page.text
        ext.close()
        buf.close()

