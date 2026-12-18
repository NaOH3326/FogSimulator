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


def test_python_c_api_gateway(manager, gateway):
    insert_session(manager, sid="cccc0008", status="running")
    buf = make_state_buffer(manager, "cccc0008", 128, 72, free_w=8, free_h=6)
    ext = StateBuffer.open(manager.state_path("cccc0008"))
    sock = manager.api_socket_path("cccc0008")
    assert wait_for(lambda: os.path.exists(sock), 3.0)
    jpg = _jpeg(64, 36)
    ext.fb.write(FrameMeta(epoch=0, seq=7, capture_ns=555, valid=1,
                           width=64, height=36, format=FMT_JPEG, mode=0,
                           quality=80), jpg)
    ext.write_imu(0, 1, (0.0, 0.0, 9.81), (0.0, 0.0, 0.1), 123)
    ext.raw.write(FrameMeta(epoch=0, seq=21, capture_ns=777, width=128,
                            height=72, format=0, valid=1,
                            pose_x=1.5, pose_y=2.25, pose_yaw=-0.5),
                  bytes(128 * 72 * 4))
    ext.set_sim_counters(33, 66000000)

    cfg = py_api.CApiSimConfig(socket_path=sock, session="cccc0008", timeout_s=2.0)
    motor_p = py_api.CApiMotorParam(config=cfg)
    motor_r = py_api.CApiMotorRuntime()
    motor_h = py_api.CApiMotorHandle()
    servo_p = py_api.CApiServoParam(config=cfg)
    servo_r = py_api.CApiServoRuntime()
    servo_h = py_api.CApiServoHandle()
    imu_p = py_api.CApiImuParam(config=cfg)
    imu_r = py_api.CApiImuRuntime()
    imu_h = py_api.CApiImuHandle()
    fb_p = py_api.CApiFbParam(config=cfg, width=0, height=0, gray=0, quality=80)
    fb_r = py_api.CApiFbRuntime()
    fb_h = py_api.CApiFbHandle()
    proc_p = py_api.CApiProcessedParam(config=cfg)
    proc_r = py_api.CApiProcessedRuntime()
    proc_h = py_api.CApiProcessedHandle()
    tele_p = py_api.CApiTelemetryParam(config=cfg)
    tele_r = py_api.CApiTelemetryRuntime()
    tele_h = py_api.CApiTelemetryHandle()

    for fn, args in (
        (py_api.c_api_motor_init, (motor_p, motor_r, motor_h)),
        (py_api.c_api_servo_init, (servo_p, servo_r, servo_h)),
        (py_api.c_api_imu_init, (imu_p, imu_r, imu_h)),
        (py_api.c_api_fb_init, (fb_p, fb_r, fb_h)),
        (py_api.c_api_processed_init, (proc_p, proc_r, proc_h)),
        (py_api.c_api_telemetry_init, (tele_p, tele_r, tele_h)),
    ):
        assert fn(*args) == py_api.ERR_OK
    assert motor_h.object_param is motor_p and motor_h.object_runtime is motor_r

    assert py_api.c_api_get_imu(imu_h) == py_api.ERR_OK
    assert imu_r.az == pytest.approx(9.81, abs=1e-4) and imu_r.ts_ns == 123
    assert imu_r.seq == 1

    assert py_api.c_api_get_telemetry(tele_h) == py_api.ERR_OK
    assert (tele_r.seq, tele_r.step_ctr, tele_r.sim_time_ns, tele_r.capture_ns) == (
        21, 33, 66000000, 777)
    assert (tele_r.pose_x, tele_r.pose_y, tele_r.pose_yaw) == pytest.approx(
        (1.5, 2.25, -0.5))

    assert py_api.c_api_get_fb(fb_h) == py_api.ERR_OK
    assert (fb_r.seq, fb_r.width, fb_r.height, fb_r.bytes) == (7, 64, 36, len(jpg))
    assert bytes(fb_r.buf[:fb_r.bytes]) == jpg

    fb_p.width = 64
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
    assert fb_r.seq == 8

    motor_r.left_mps = 0.1
    motor_r.right_mps = -0.2
    servo_r.angle_deg = 2.5
    assert py_api.c_api_set_motorspeed(motor_h) == py_api.ERR_OK
    assert py_api.c_api_set_servo(servo_h) == py_api.ERR_OK
    assert wait_for(lambda: abs(ext.read_input().servo_deg - 2.5) < 1e-6)
    assert ext.read_input().left_mps == pytest.approx(0.1)
    assert ext.read_input().right_mps == pytest.approx(-0.2)

    proc_r.jpeg = jpg
    proc_r.len = len(jpg)
    proc_r.width = 64
    proc_r.height = 36
    proc_r.gray = 0
    proc_r.quality = 70
    proc_r.seq = 1
    proc_r.capture_ns = 555
    assert py_api.c_api_send_processed(proc_h) == py_api.ERR_OK
    assert wait_for(lambda: ext.user.read().meta.valid == 1)

    assert py_api.c_api_set_servo(None) == py_api.ERR_HANDLE_NULL
    assert py_api.c_api_set_servo(py_api.CApiServoHandle()) == py_api.ERR_HANDLE_PARAM_NULL

    bad_cfg = py_api.CApiSimConfig(socket_path=sock, session="nope")
    bad_p = py_api.CApiServoParam(config=bad_cfg)
    bad_r = py_api.CApiServoRuntime()
    bad_h = py_api.CApiServoHandle()
    assert py_api.c_api_servo_init(bad_p, bad_r, bad_h) == py_api.ERR_INVALID_PARAM
    assert bad_h.object_param is None

    from user.api.py_api import sim_backend
    for rt in (motor_r, servo_r, imu_r, fb_r, proc_r, tele_r):
        if getattr(rt, "sim_ctx", 0):
            sim_backend.sim_close(rt.sim_ctx)
            rt.sim_ctx = 0
    ext.close()
    buf.close()


def test_c_api_probe_and_car_stub_compile(manager, gateway, tmp_path):
    insert_session(manager, sid="cccc0009", status="running")
    buf = make_state_buffer(manager, "cccc0009", 128, 72, free_w=8, free_h=6)
    ext = StateBuffer.open(manager.state_path("cccc0009"))
    sock = manager.api_socket_path("cccc0009")
    assert wait_for(lambda: os.path.exists(sock), 3.0)
    jpg = _jpeg(64, 36)
    ext.fb.write(FrameMeta(epoch=0, seq=7, capture_ns=555, valid=1,
                           width=64, height=36, format=FMT_JPEG, mode=0,
                           quality=80), jpg)
    ext.write_imu(0, 1, (0.0, 0.0, 9.81), (0.0, 0.0, 0.1), 123)
    ext.raw.write(FrameMeta(epoch=0, seq=21, capture_ns=777, width=128,
                            height=72, format=0, valid=1,
                            pose_x=1.5, pose_y=2.25, pose_yaw=-0.5),
                  bytes(128 * 72 * 4))
    ext.set_sim_counters(33, 66000000)

    probe = tmp_path / "c_api_probe"
    r = subprocess.run([
        "gcc", "-std=c99", "-O2", "-Wall", "-Wextra",
        "-DC_API_BACKEND_SIM",
        "-I", str(ROOT / "user" / "api" / "c_api"),
        "-I", str(ROOT / "user" / "api" / "sim_api"),
        str(ROOT / "tests" / "cpp" / "c_api_probe.c"),
        str(ROOT / "user" / "api" / "c_api" / "sim" / "c_api_sim.c"),
        str(ROOT / "user" / "api" / "sim_api" / "sim_api.c"),
        "-pthread", "-o", str(probe),
    ], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not r.stderr.strip(), r.stderr

    res = subprocess.run([str(probe), sock, "cccc0009"],
                         capture_output=True, text=True, timeout=10)
    assert res.returncode == 0, res.stderr
    assert "imu ts=123 seq=1" in res.stdout
    assert "fb seq=7 64x36 bytes=" in res.stdout
    assert "cam cfg rc=-411" in res.stdout
    assert "telemetry seq=21 step=33 sim_ns=66000000 cap_ns=777 pose=1.500,2.250,-0.500" in res.stdout
    assert "control ok" in res.stdout
    cfg = ext.read_cam_config_request()
    assert (cfg.width, cfg.height, cfg.mode, cfg.quality) == (64, 36, 0, 75)
    assert wait_for(lambda: abs(ext.read_input().servo_deg - 1.5) < 1e-6)

    car_obj = tmp_path / "c_api_car.o"
    r = subprocess.run([
        "gcc", "-std=c99", "-O2", "-Wall", "-Wextra",
        "-DC_API_BACKEND_CAR",
        "-I", str(ROOT / "user" / "api" / "c_api"),
        "-c", str(ROOT / "user" / "api" / "c_api" / "car" / "c_api_car.c"),
        "-o", str(car_obj),
    ], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not r.stderr.strip(), r.stderr

    ext.close()
    buf.close()
