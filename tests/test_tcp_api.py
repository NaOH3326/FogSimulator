from __future__ import annotations

import os
import socket
import struct
import subprocess
from pathlib import Path

from tests.test_protocol import (
    TYPE_ERROR, TYPE_GET_IMU, TYPE_HELLO, TYPE_IMU, TYPE_SET_SERVO,
    hello_payload, pack, read_frame,
)
from tests.util import (
    insert_session, make_state_buffer, start_gateway_thread, wait_for,
)
from user.api import py_api
from worker.state import FMT_JPEG, FrameMeta, StateBuffer

ROOT = Path(__file__).resolve().parents[1]


def _enable_tcp(monkeypatch):
    monkeypatch.setenv("FOGSIM_TCP_API", "1")
    monkeypatch.setenv("FOGSIM_API_HOST", "127.0.0.1")
    monkeypatch.setenv("FOGSIM_API_PORT", "0")


def _connect_tcp(port: int) -> socket.socket:
    s = socket.create_connection(("127.0.0.1", port), timeout=3.0)
    s.settimeout(3.0)
    return s


def test_tcp_gateway_auth_commands_and_busy(manager, monkeypatch):
    _enable_tcp(monkeypatch)
    token = "tok_" + "a" * 12
    insert_session(manager, sid="dddd0001", status="running", api_token=token)
    buf = make_state_buffer(manager, "dddd0001", 128, 72, free_w=8, free_h=6)
    ext = StateBuffer.open(manager.state_path("dddd0001"))
    ext.fb.write(FrameMeta(epoch=0, seq=5, capture_ns=999, valid=1,
                           width=64, height=36, format=FMT_JPEG, mode=0,
                           quality=80), b"\xff\xd8\x00\xff\xd9")
    ext.write_imu(0, 1, (0.0, 0.0, 9.81), (0.0, 0.0, 0.1), 321)
    gw, stop = start_gateway_thread(manager)
    try:
        port = gw.bound_port

        bad = _connect_tcp(port)
        bad.sendall(pack(TYPE_HELLO, hello_payload("wrong-token")))
        assert read_frame(bad) == (TYPE_ERROR, b"BAD_TOKEN")
        bad.close()

        s = _connect_tcp(port)
        s.sendall(pack(TYPE_HELLO, hello_payload(token)))
        assert read_frame(s) == (TYPE_HELLO, b"")
        s.sendall(pack(TYPE_GET_IMU))
        t, p = read_frame(s)
        assert t == TYPE_IMU and len(p) == 32
        s.sendall(pack(TYPE_SET_SERVO, struct.pack("<f", 3.5)))
        assert wait_for(lambda: abs(ext.read_input().servo_deg - 3.5) < 1e-6)

        busy = _connect_tcp(port)
        busy.sendall(pack(TYPE_HELLO, hello_payload(token)))
        assert read_frame(busy) == (TYPE_ERROR, b"BUSY")
        busy.close()
        s.close()
        assert wait_for(lambda: "dddd0001" not in gw._session_conns)

        again = _connect_tcp(port)
        again.sendall(pack(TYPE_HELLO, hello_payload(token)))
        assert read_frame(again) == (TYPE_HELLO, b"")
        again.close()
    finally:
        stop()
        ext.close()
        buf.close()


def test_tcp_gateway_rejects_wrong_state_and_unknown_token(manager, monkeypatch):
    _enable_tcp(monkeypatch)
    insert_session(manager, sid="dddd0002", status="starting",
                   api_token="tok_starting")
    gw, stop = start_gateway_thread(manager)
    try:
        port = gw.bound_port
        for token, expected in (("tok_starting", b"NOT_READY"),
                                ("no_such_token", b"BAD_TOKEN")):
            s = _connect_tcp(port)
            s.sendall(pack(TYPE_HELLO, hello_payload(token)))
            assert read_frame(s) == (TYPE_ERROR, expected)
            s.close()
    finally:
        stop()


def test_python_and_c_clients_over_tcp(manager, monkeypatch, tmp_path):
    _enable_tcp(monkeypatch)
    token = "tok_" + "b" * 20
    insert_session(manager, sid="dddd0003", status="running", api_token=token)
    buf = make_state_buffer(manager, "dddd0003", 128, 72, free_w=8, free_h=6)
    ext = StateBuffer.open(manager.state_path("dddd0003"))
    jpg = b"\xff\xd8\x01\x02\x03\xff\xd9"
    ext.fb.write(FrameMeta(epoch=0, seq=7, capture_ns=555, valid=1,
                           width=64, height=36, format=FMT_JPEG, mode=0,
                           quality=80), jpg)
    ext.write_imu(0, 1, (0.0, 0.0, 9.81), (0.0, 0.0, 0.1), 123)
    gw, stop = start_gateway_thread(manager)
    try:
        port = gw.bound_port
        cfg = py_api.CApiSimConfig(
            socket_path=f"tcp://127.0.0.1:{port}", session=token, timeout_s=2.0)
        imu_p = py_api.CApiImuParam(config=cfg)
        imu_r = py_api.CApiImuRuntime()
        imu_h = py_api.CApiImuHandle()
        assert py_api.c_api_imu_init(imu_p, imu_r, imu_h) == py_api.ERR_OK
        assert py_api.c_api_get_imu(imu_h) == py_api.ERR_OK
        assert imu_r.ts_ns == 123 and abs(imu_r.az - 9.81) < 1e-4
        from user.api.py_api import sim_backend
        if getattr(imu_r, "sim_ctx", 0):
            sim_backend.sim_close(imu_r.sim_ctx)

        # Env-only fallback: FOGSIM_API_HOST/PORT + FOGSIM_SESSION token.
        monkeypatch.setenv("FOGSIM_API_PORT", str(port))
        monkeypatch.setenv("FOGSIM_SESSION", token)
        monkeypatch.delenv("FOGSIM_API_SOCK", raising=False)
        env_cfg = py_api.CApiSimConfig()
        env_p = py_api.CApiServoParam(config=env_cfg)
        env_r = py_api.CApiServoRuntime()
        env_h = py_api.CApiServoHandle()
        assert py_api.c_api_servo_init(env_p, env_r, env_h) == py_api.ERR_OK
        if getattr(env_r, "sim_ctx", 0):
            sim_backend.sim_close(env_r.sim_ctx)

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
        res = subprocess.run(
            [str(probe), f"tcp://127.0.0.1:{port}", token],
            capture_output=True, text=True, timeout=10,
        )
        assert res.returncode == 0, res.stderr
        assert "imu ts=123 seq=1" in res.stdout
        assert "control ok" in res.stdout
        assert wait_for(lambda: abs(ext.read_input().servo_deg - 1.5) < 1e-6)

        # C c_api env-only fallback (empty config fields). The previous probe's
        # CAM_INIT invalidates the shared frame, so publish a fresh one first.
        assert wait_for(lambda: "dddd0003" not in gw._session_conns)
        ext.fb.write(FrameMeta(epoch=0, seq=8, capture_ns=556, valid=1,
                               width=64, height=36, format=FMT_JPEG, mode=0,
                               quality=80), jpg)
        env = {
            "FOGSIM_API_HOST": "127.0.0.1",
            "FOGSIM_API_PORT": str(port),
            "FOGSIM_SESSION": token,
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }
        res_env = subprocess.run(
            [str(probe), "", ""], env=env,
            capture_output=True, text=True, timeout=10,
        )
        assert res_env.returncode == 0, res_env.stderr
        assert "imu ts=123 seq=1" in res_env.stdout
    finally:
        stop()
        ext.close()
        buf.close()
