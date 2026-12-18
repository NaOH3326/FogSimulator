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

from user.api import py_api
from user.api.py_api import sim_backend
from portal.sessions import SessionManager
from tests.util import start_gateway_thread, wait_for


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


def _close_runtime(rt):
    ctx = getattr(rt, "sim_ctx", 0)
    if ctx:
        sim_backend.sim_close(ctx)
        rt.sim_ctx = 0


def test_full_session_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(tmp_path / "shm"))
    manager = SessionManager(data_dir=str(tmp_path / "data"))
    manager.init_db()
    manager.seed_samples()
    manager.reconcile()
    gateway, stop_gateway = start_gateway_thread(manager)
    row = None
    runtimes = []
    try:
        row = manager.create_session("national2025", "demo_car", "foggy_demo")
        assert row["envconfig"] == "foggy_demo"
        deadline = time.time() + 60
        while time.time() < deadline:
            manager.monitor_once()
            row = manager.get_by_sid(row["id"])
            if row["status"] in ("running", "failed"):
                break
            time.sleep(0.5)
        assert row["status"] == "running", row.get("message")

        sock_path = manager.api_socket_path(row["id"])
        assert wait_for(lambda: os.path.exists(sock_path), 5.0)
        cfg = py_api.CApiSimConfig(socket_path=sock_path, session=row["id"])
        motor_p, motor_r, motor_h = py_api.CApiMotorParam(config=cfg), py_api.CApiMotorRuntime(), py_api.CApiMotorHandle()
        servo_p, servo_r, servo_h = py_api.CApiServoParam(config=cfg), py_api.CApiServoRuntime(), py_api.CApiServoHandle()
        imu_p, imu_r, imu_h = py_api.CApiImuParam(config=cfg), py_api.CApiImuRuntime(), py_api.CApiImuHandle()
        fb_p = py_api.CApiFbParam(config=cfg, width=320, height=180, gray=0, quality=80)
        fb_r, fb_h = py_api.CApiFbRuntime(), py_api.CApiFbHandle()
        proc_p, proc_r, proc_h = py_api.CApiProcessedParam(config=cfg), py_api.CApiProcessedRuntime(), py_api.CApiProcessedHandle()
        runtimes = [motor_r, servo_r, imu_r, fb_r, proc_r]
        assert py_api.c_api_motor_init(motor_p, motor_r, motor_h) == py_api.ERR_OK
        assert py_api.c_api_servo_init(servo_p, servo_r, servo_h) == py_api.ERR_OK
        assert py_api.c_api_imu_init(imu_p, imu_r, imu_h) == py_api.ERR_OK
        assert py_api.c_api_fb_init(fb_p, fb_r, fb_h) == py_api.ERR_OK
        assert py_api.c_api_processed_init(proc_p, proc_r, proc_h) == py_api.ERR_OK

        jpeg = b""
        deadline = time.time() + 15.0
        while time.time() < deadline:
            rc = py_api.c_api_get_fb(fb_h)
            if rc == py_api.ERR_QUEUE_EMPTY:
                time.sleep(0.1)
                continue
            assert rc == py_api.ERR_OK, rc
            jpeg = bytes(fb_r.buf[:fb_r.bytes])
            if (fb_r.width == 320 and fb_r.height == 180 and fb_r.mode == 0
                    and fb_r.quality <= 80 and fb_r.bytes > 0):
                break
            time.sleep(0.1)
        assert (fb_r.width, fb_r.height) == (320, 180)
        assert fb_r.mode == 0 and fb_r.quality <= 80
        assert len(jpeg) == fb_r.bytes and jpeg[:2] == b"\xff\xd8"
        assert jpeg[-2:] == b"\xff\xd9"
        assert py_api.c_api_get_imu(imu_h) == py_api.ERR_OK
        assert imu_r.az == pytest.approx(9.81, abs=2.0)
        proc_r.jpeg = jpeg
        proc_r.len = len(jpeg)
        proc_r.width = fb_r.width
        proc_r.height = fb_r.height
        proc_r.gray = 0
        proc_r.quality = 80
        proc_r.seq = fb_r.seq
        proc_r.capture_ns = fb_r.capture_ns
        assert py_api.c_api_send_processed(proc_h) == py_api.ERR_OK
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
        motor_r.left_mps = 0.5
        motor_r.right_mps = 0.5
        servo_r.angle_deg = 10.0
        assert py_api.c_api_set_motorspeed(motor_h) == py_api.ERR_OK
        assert py_api.c_api_set_servo(servo_h) == py_api.ERR_OK
        time.sleep(0.8)
        seq_before = fb_r.seq
        assert py_api.c_api_get_fb(fb_h) == py_api.ERR_OK
        assert fb_r.seq >= seq_before
        manager.reset_sid(row["id"])
        time.sleep(0.5)
        assert buf.user.read().meta.valid == 0
        manager.pause_sid(row["id"], True)
        time.sleep(0.5)
        manager.monitor_once()
        assert manager.get_by_sid(row["id"])["status"] in ("paused", "running")
        manager.pause_sid(row["id"], False)
        time.sleep(0.3)
    finally:
        for rt in runtimes:
            _close_runtime(rt)
        if row is not None:
            asyncio.run(manager.stop_sid(row["id"], wait_worker=8.0, term_wait=3.0))
        stop_gateway()
        manager.pool.close_all()
