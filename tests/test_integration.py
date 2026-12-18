"""Real Webots integration tests (skipped unless FOGSIM_RUN_WEBOTS=1).

Run inside the container:
  FOGSIM_RUN_WEBOTS=1 docker compose exec fogsim pytest -m integration
These tests start a real Xvfb + Webots session and a temporary gateway.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import time

import pytest

from user.api.py.fogsim_api import FogSimClient
from portal.sessions import SessionManager
from tests.util import start_gateway_thread


def _webots_available() -> bool:
    home = os.environ.get("WEBOTS_HOME", "/usr/local/webots")
    return bool(shutil.which("webots") or os.path.exists(os.path.join(home, "webots")))


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not _webots_available() or os.environ.get("FOGSIM_RUN_WEBOTS") == "0",
        reason="requires Webots container (set FOGSIM_RUN_WEBOTS=1 inside container)",
    ),
]


def test_full_session_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(tmp_path / "shm"))
    manager = SessionManager(data_dir=str(tmp_path / "data"))
    manager.init_db()
    manager.seed_samples()
    manager.reconcile()
    port, stop_gateway = start_gateway_thread(manager)
    manager.api_port = port
    row = None
    try:
        row, existing = manager.create_session(
            "itest", "national2025", "demo_car", "foggy_demo")
        assert not existing
        assert row["envconfig"] == "foggy_demo"
        deadline = time.time() + 60
        while time.time() < deadline:
            manager.monitor_once()
            row = manager.get_by_sid(row["id"])
            if row["status"] in ("running", "failed"):
                break
            time.sleep(0.5)
        assert row["status"] == "running", row.get("message")

        c = FogSimClient()
        c.connect("127.0.0.1", port, "itest")
        assert c.cam_init(320, 180, gray=False, quality=80) == (320, 180, 0, 80)
        deadline = time.time() + 15.0
        meta = None
        jpeg = b""
        while time.time() < deadline:
            try:
                meta, jpeg = c.get_framebuffer()
            except Exception:
                time.sleep(0.1)
                continue
            if (meta.width == 320 and meta.height == 180 and meta.format == 1
                    and meta.bytes > 0 and meta.mode == 0 and meta.quality <= 80):
                break
            time.sleep(0.1)
        assert meta is not None and (meta.width, meta.height) == (320, 180)
        assert meta.format == 1 and meta.mode == 0 and meta.quality <= 80
        assert len(jpeg) == meta.bytes and jpeg[:2] == b"\xff\xd8"
        assert jpeg[-2:] == b"\xff\xd9"
        imu = c.get_imu()
        assert imu.az == pytest.approx(9.81, abs=2.0)
        # Optional lower-controller debug return channel.
        c.send_processed(jpeg)
        deadline = time.time() + 3.0
        got_user = False
        buf = manager.pool.get(row["id"], manager.state_path(row["id"]))
        while time.time() < deadline:
            try:
                u = buf.user.read()
                if u.meta.valid and u.pixels == jpeg:
                    got_user = True
                    break
            except Exception:
                pass
            time.sleep(0.05)
        assert got_user
        c.set_motorspeed(0.5, 0.5)
        c.set_servo(10.0)
        time.sleep(0.8)
        meta2, _ = c.get_framebuffer()
        assert meta2.seq >= meta.seq
        manager.reset_token("itest")
        time.sleep(0.5)
        assert buf.user.read().meta.valid == 0
        manager.pause_token("itest", True)
        time.sleep(0.5)
        manager.monitor_once()
        assert manager.get_by_sid(row["id"])["status"] in ("paused", "running")
        manager.pause_token("itest", False)
        time.sleep(0.3)
        c.close()
    finally:
        if row is not None:
            asyncio.run(manager.stop_sid(row["id"], wait_worker=8.0, term_wait=3.0))
        stop_gateway()
        manager.pool.close_all()

