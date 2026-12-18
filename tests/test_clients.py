from __future__ import annotations

import os
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from tests.util import (
    insert_session, make_state_buffer, start_gateway_thread, wait_for,
)
from user.api import py_api
from user.api.py_api import sim_backend
from worker.state import FMT_JPEG, FrameMeta, StateBuffer

ROOT = Path(__file__).resolve().parents[1]


def _jpeg(w=64, h=36, gray=False):
    arr = np.full((h, w), 120, dtype=np.uint8) if gray else np.full((h, w, 3), (20, 150, 220), dtype=np.uint8)
    ok, enc = cv2.imencode(".jpg", arr, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    assert ok
    return enc.tobytes()


@pytest.fixture
def gateway(manager):
    gw, stop = start_gateway_thread(manager)
    try:
        yield gw
    finally:
        stop()


def _close_runtime(runtime):
    ctx = getattr(runtime, "sim_ctx", 0)
    if ctx:
        sim_backend.sim_close(ctx)
        runtime.sim_ctx = 0


def test_python_c_api_errors_and_compile(manager, gateway, tmp_path):
    insert_session(manager, sid="cccc0004", status="running")
    buf = make_state_buffer(manager, "cccc0004", 128, 72, free_w=8, free_h=6)
    ext = StateBuffer.open(manager.state_path("cccc0004"))
    sock = manager.api_socket_path("cccc0004")
    assert wait_for(lambda: os.path.exists(sock), 3.0)
    jpg = _jpeg(64, 36)
    ext.fb.write(FrameMeta(epoch=0, seq=7, capture_ns=555, valid=1,
                           width=64, height=36, format=FMT_JPEG, mode=0,
                           quality=80), jpg)
    ext.write_imu(0, 1, (0.0, 0.0, 9.81), (0.0, 0.0, 0.1), 123)

    cfg = py_api.CApiSimConfig(socket_path=sock, session="cccc0004")
    servo_p = py_api.CApiServoParam(config=cfg)
    servo_r = py_api.CApiServoRuntime()
    servo_h = py_api.CApiServoHandle()
    assert py_api.c_api_servo_init(servo_p, servo_r, servo_h) == py_api.ERR_OK

    imu_p = py_api.CApiImuParam(config=cfg)
    imu_r = py_api.CApiImuRuntime()
    imu_h = py_api.CApiImuHandle()
    assert py_api.c_api_imu_init(imu_p, imu_r, imu_h) == py_api.ERR_OK
    assert py_api.c_api_get_imu(imu_h) == py_api.ERR_OK
    assert imu_r.az == pytest.approx(9.81, abs=1e-4) and imu_r.ts_ns == 123

    fb_p = py_api.CApiFbParam(config=cfg, width=64, height=48, gray=0, quality=80)
    fb_r = py_api.CApiFbRuntime()
    fb_h = py_api.CApiFbHandle()
    assert py_api.c_api_fb_init(fb_p, fb_r, fb_h) == py_api.ERR_OK
    assert py_api.c_api_get_fb(fb_h) == py_api.ERR_INVALID_PARAM
    assert py_api.c_api_get_imu(imu_h) == py_api.ERR_OK

    fb_p.height = 36
    fb_p.gray = 1
    fb_p.quality = 70
    assert py_api.c_api_get_fb(fb_h) == py_api.ERR_QUEUE_EMPTY
    cfg_req = ext.read_cam_config_request()
    assert (cfg_req.width, cfg_req.height, cfg_req.mode, cfg_req.quality) == (64, 36, 1, 70)

    ext.fb.write(FrameMeta(epoch=0, seq=8, capture_ns=556, valid=1,
                           width=64, height=36, format=FMT_JPEG, mode=0,
                           quality=80), jpg)
    assert py_api.c_api_get_fb(fb_h) == py_api.ERR_OK
    assert fb_r.seq == 8 and bytes(fb_r.buf[:fb_r.bytes]) == jpg

    servo_r.angle_deg = 2.5
    assert py_api.c_api_set_servo(servo_h) == py_api.ERR_OK
    assert wait_for(lambda: abs(ext.read_input().servo_deg - 2.5) < 1e-6)

    _close_runtime(servo_r)
    _close_runtime(imu_r)
    _close_runtime(fb_r)

    lap = tmp_path / "lap_demo"
    r = subprocess.run([
        "gcc", "-std=c99", "-O2", "-Wall", "-Wextra",
        "-DC_API_BACKEND_SIM",
        "-I", str(ROOT / "user" / "api" / "c_api"),
        "-I", str(ROOT / "user" / "api" / "sim_api"),
        str(ROOT / "user" / "examples" / "c" / "lap_demo.c"),
        str(ROOT / "user" / "api" / "c_api" / "sim" / "c_api_sim.c"),
        str(ROOT / "user" / "api" / "sim_api" / "sim_api.c"),
        "-pthread", "-o", str(lap), "-lm",
    ], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not r.stderr.strip(), r.stderr
    assert lap.exists()

    ext.close()
    buf.close()
