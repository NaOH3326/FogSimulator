from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from user.api.py.fogsim_api import (
    ERR_BAD_CONFIG, ERR_BAD_IMAGE, ERR_BAD_TOKEN, ERR_NO_FRAME,
    FogSimClient, FogSimError,
)
from tests.util import (
    insert_session, make_state_buffer, start_gateway_thread, wait_for,
)
from worker.state import FMT_JPEG, FrameMeta, StateBuffer

ROOT = Path(__file__).resolve().parents[1]


def _jpeg(w=64, h=36, gray=False):
    if gray:
        arr = np.full((h, w), 120, dtype=np.uint8)
    else:
        arr = np.full((h, w, 3), (20, 150, 220), dtype=np.uint8)
    ok, enc = cv2.imencode(".jpg", arr, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    assert ok
    return enc.tobytes()


@pytest.fixture
def gateway(manager):
    port, stop = start_gateway_thread(manager)
    try:
        yield port
    finally:
        stop()


def test_python_client_and_c_probe_against_gateway(manager, gateway, tmp_path):
    insert_session(manager, token="tok", sid="cccc0003", status="running")
    buf = make_state_buffer(manager, "cccc0003", 128, 72, free_w=8, free_h=6)
    path = manager.state_path("cccc0003")
    ext = StateBuffer.open(path)
    jpg = _jpeg(64, 36)
    ext.fb.write(FrameMeta(epoch=0, seq=7, capture_ns=555, valid=1,
                           width=64, height=36, format=FMT_JPEG, mode=0,
                           quality=80), jpg)
    ext.write_imu(0, 1, (0.0, 0.0, 9.81), (0.0, 0.0, 0.1), 123)
    with pytest.raises(FogSimError) as ei:
        FogSimClient().connect("127.0.0.1", gateway, "nope")
    assert ei.value.code == ERR_BAD_TOKEN
    c = FogSimClient()
    c.connect("127.0.0.1", gateway, "tok")
    imu = c.get_imu()
    assert imu.az == pytest.approx(9.81, abs=1e-4) and imu.ts_ns == 123
    meta, pixels = c.get_framebuffer()
    assert (meta.seq, meta.width, meta.height, meta.bytes, meta.capture_ns) == (
        7, 64, 36, len(jpg), 555)
    assert meta.format == FMT_JPEG and meta.mode == 0 and meta.quality == 80
    assert pixels == jpg
    assert c.cam_init(64, 36, gray=True, quality=70) == (64, 36, 1, 70)
    cfg = ext.read_cam_config_request()
    assert (cfg.width, cfg.height, cfg.mode, cfg.quality) == (64, 36, 1, 70)
    with pytest.raises(FogSimError) as ei:
        c.cam_init(64, 48, quality=80)  # wrong aspect ratio
    assert ei.value.code == ERR_BAD_CONFIG
    # Connection stays usable after a rejected CAM_INIT.
    assert c.get_imu().ts_ns == 123
    # CAM_INIT invalidated the old FB frame until postproc/new frame arrives.
    with pytest.raises(FogSimError) as ei:
        c.get_framebuffer()
    assert ei.value.code == ERR_NO_FRAME
    c.set_servo(2.5)
    c.set_motorspeed(0.1, -0.2)
    assert wait_for(lambda: abs(ext.read_input().servo_deg - 2.5) < 1e-6)

    # Optional processed-image return channel (PUT_PROC, latest-wins).
    c.send_processed(jpg)
    assert wait_for(lambda: ext.user.read().meta.valid == 1)
    u = ext.user.read()
    assert (u.meta.seq, u.meta.width, u.meta.height, u.meta.mode) == (1, 64, 36, 0)
    assert u.pixels == jpg
    c.send_processed(_jpeg(64, 36, gray=True))
    assert wait_for(lambda: ext.user.read().meta.seq == 2)
    u = ext.user.read()
    assert u.meta.mode == 1 and u.pixels == _jpeg(64, 36, gray=True)
    with pytest.raises(FogSimError) as ei:
        c.send_processed(b"not-a-jpeg")
    assert ei.value.code == ERR_BAD_IMAGE

    ext.fb.write(FrameMeta(epoch=0, seq=8, capture_ns=556, valid=1,
                           width=64, height=36, format=FMT_JPEG, mode=0,
                           quality=80), jpg)
    meta2, _ = c.get_framebuffer()
    assert meta2.seq == 8
    c.close()

    probe = tmp_path / "client_probe"
    subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra",
                    str(ROOT / "tests" / "cpp" / "client_probe.c"),
                    str(ROOT / "user" / "api" / "c" / "fogsim_api.c"),
                    str(ROOT / "user" / "api" / "sim_api" / "sim_api.c"),
                    "-pthread", "-o", str(probe)], check=True)
    res = subprocess.run([str(probe), "127.0.0.1", str(gateway), "tok"],
                         capture_output=True, text=True, timeout=10)
    assert res.returncode == 0, res.stderr
    assert "fb seq=8" in res.stdout and "fmt=1" in res.stdout
    assert "cam=64,36,0,75" in res.stdout
    assert "imu ax=" in res.stdout
    cfg = ext.read_cam_config_request()
    assert (cfg.width, cfg.height, cfg.mode, cfg.quality) == (64, 36, 0, 75)
    assert wait_for(lambda: abs(ext.read_input().servo_deg - 1.5) < 1e-6)
    assert ext.read_input().left_mps == pytest.approx(0.25)
    assert ext.read_input().right_mps == pytest.approx(-0.5)
    ext.close()
    buf.close()


def test_client_examples_compile(tmp_path):
    lap = tmp_path / "lap_demo"
    r = subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra",
                        str(ROOT / "user" / "examples" / "c" / "lap_demo.c"),
                        str(ROOT / "user" / "api" / "c" / "fogsim_api.c"),
                        str(ROOT / "user" / "api" / "sim_api" / "sim_api.c"),
                        "-pthread", "-o", str(lap), "-lm"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not r.stderr.strip(), r.stderr
    assert lap.exists()
