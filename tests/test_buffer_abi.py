from __future__ import annotations

import os
import struct
import subprocess
from pathlib import Path

import pytest

from worker.state import (
    StateBuffer, StateBufferError, FrameMeta, CamState,
    compute_layout, HEADER_SIZE, H_MAGIC, H_RAW_W,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def state_probe(tmp_path_factory):
    out = tmp_path_factory.mktemp("bin") / "state_probe"
    subprocess.run([
        "g++", "-std=c++17", "-O2", "-Wall", "-Wextra",
        "-I", str(ROOT / "controllers" / "common"),
        str(ROOT / "tests" / "cpp" / "state_probe.cpp"), "-o", str(out),
    ], check=True)
    return out


def _run_probe(probe, *args):
    res = subprocess.run([str(probe), *map(str, args)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return res.stdout


def test_python_cpp_layout_parity(state_probe):
    layout = compute_layout(64, 48, 64, 48, 32, 24)
    out = {}
    for line in _run_probe(state_probe, "layout", 64, 48, 32, 24).splitlines():
        k, v = line.split("=", 1)
        out[k] = int(v)
    expected = {
        "total_size": layout.total_size,
        "raw_slot_off": layout.raw_slot_off,
        "raw_meta0": layout.raw_meta_off[0], "raw_meta1": layout.raw_meta_off[1],
        "raw_pix0": layout.raw_pixels_off[0], "raw_pix1": layout.raw_pixels_off[1],
        "proc_slot_off": layout.proc_slot_off,
        "proc_meta0": layout.proc_meta_off[0], "proc_meta1": layout.proc_meta_off[1],
        "proc_pix0": layout.proc_pixels_off[0], "proc_pix1": layout.proc_pixels_off[1],
        "free_slot_off": layout.free_slot_off,
        "free_meta0": layout.free_meta_off[0], "free_meta1": layout.free_meta_off[1],
        "free_pix0": layout.free_pixels_off[0], "free_pix1": layout.free_pixels_off[1],
        "fb_slot_off": layout.fb_slot_off,
        "fb_meta0": layout.fb_meta_off[0], "fb_meta1": layout.fb_meta_off[1],
        "fb_pix0": layout.fb_pixels_off[0], "fb_pix1": layout.fb_pixels_off[1],
        "user_slot_off": layout.user_slot_off,
        "user_meta0": layout.user_meta_off[0], "user_meta1": layout.user_meta_off[1],
        "user_pix0": layout.user_pixels_off[0], "user_pix1": layout.user_pixels_off[1],
    }
    assert out == expected


def test_cpp_create_python_read(state_probe, shm_root):
    path = str(shm_root / "cpp_sid" / "state.bin")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _run_probe(state_probe, "create", path, 64, 48, 32, 24)
    with StateBuffer.open(path) as b:
        inp = b.read_input()
        assert (inp.servo_deg, inp.left_mps, inp.right_mps) == pytest.approx((1.5, 0.25, -0.5))
        cam = b.read_cam()
        assert (cam.target_x, cam.target_y, cam.target_z) == pytest.approx((1.0, 2.0, 0.0))
        assert (cam.distance, cam.azimuth, cam.elevation) == pytest.approx((4.0, 0.5, 0.6))
        imu = b.read_imu()
        assert imu.valid == 1 and imu.az == pytest.approx(9.81, abs=1e-4)
        assert imu.gz == pytest.approx(0.1, abs=1e-6)
        assert imu.ts_ns == 123456789
        raw = b.raw.read()
        assert (raw.meta.epoch, raw.meta.seq, raw.meta.capture_ns) == (2, 7, 42)
        assert raw.meta.valid == 1 and raw.meta.width == 64 and raw.meta.height == 48
        assert raw.meta.pose_x == pytest.approx(1.0)
        meta_only = b.raw.read_meta()
        assert (meta_only.seq, meta_only.capture_ns) == (7, 42)
        assert meta_only.pose_x == pytest.approx(1.0)
        assert len(raw.pixels) == 64 * 48 * 4
        assert raw.pixels[:4] == bytes([0, 1, 2, 3])
        assert b.processed.read().meta.valid == 0
        fr = b.free.read()
        assert fr.meta.seq == 3 and fr.meta.valid == 1 and len(fr.pixels) == 32 * 24 * 3
        assert fr.pixels[:3] == b"\x09\x09\x09"
        assert b.sim_counters() == (5, 50000000)
        assert b.worker_heartbeat() == 1234567890123
        assert b.desired_paused() == 1 and b.sim_state() == 1
        assert b.ready() == (0, 0, 1)


def test_python_create_cpp_inspect(state_probe, shm_root):
    path = str(shm_root / "py_sid" / "state.bin")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    b = StateBuffer.create(path, 64, 48, free_w=32, free_h=24)
    b.write_input(-2.5, 0.75, 0.125)
    b.write_cam(CamState(target_x=3.0, target_y=1.0, target_z=0.0,
                         distance=6.0, azimuth=1.0, elevation=0.5))
    b.write_imu(0, 1, (1.0, 2.0, 9.81), (0.1, 0.2, 0.3), 555)
    raw_pixels = bytes(i % 251 for i in range(64 * 48 * 4))
    b.raw.write(FrameMeta(epoch=1, seq=2, capture_ns=99, valid=1,
                          pose_x=1.25, pose_y=2.5, pose_yaw=0.75), raw_pixels)
    b.processed.write(FrameMeta(epoch=1, seq=2, capture_ns=99, valid=1),
                      bytes(64 * 48 * 3))
    b.free.write(FrameMeta(epoch=1, seq=4, capture_ns=7, valid=1),
                 bytes(32 * 24 * 3))
    b.set_sim_counters(12, 120000000)
    b.set_worker_heartbeat(777)
    b.set_desired_paused(1)
    b.set_sim_state(1)
    b.set_ready(worker=True)
    b.close()
    out = _run_probe(state_probe, "inspect", path)
    assert "input=-2.500,0.750,0.125" in out
    assert "cam=3.000,1.000,0.000,6.000,1.000,0.500" in out
    assert "imu=1.000,2.000,9.810,0.100,0.200,0.300,555,1" in out
    assert "raw=1,2,99,1,1.250,2.500,0.750,64,48,12288" in out
    assert "free=1,4,1,2304" in out
    assert "proc_valid=1" in out
    assert "ctrl=1,1,777,12,120000000" in out


def test_python_buffer_roundtrip_reset_and_validation(shm_root):
    path = str(shm_root / "round" / "state.bin")
    with StateBuffer.create(path, 16, 12, free_w=8, free_h=6) as b:
        assert b.read_input().servo_deg == 0.0
        b.write_input(10.0, 1.0, -1.0)
        b.write_input(20.0, 2.0, -2.0)
        assert b.read_input().servo_deg == 20.0
        v = b.write_imu(0, 1, (0, 0, 1), (0, 0, 0), 10)
        assert v % 2 == 0 and b.read_imu().valid == 1
        b.invalidate_imu(3)
        imu = b.read_imu()
        assert imu.valid == 0 and imu.epoch == 3
        pixels = bytes(i % 256 for i in range(16 * 12 * 3))
        b.processed.write(FrameMeta(epoch=1, seq=5, capture_ns=123, valid=1), pixels)
        fr = b.processed.read()
        assert fr.meta.seq == 5 and fr.meta.bytes == len(pixels) and fr.pixels == pixels
        with pytest.raises(StateBufferError):
            b.processed.write(FrameMeta(valid=1), b"short")
        with pytest.raises(StateBufferError):
            b.raw.write(FrameMeta(width=17, height=12, valid=1), bytes(16 * 12 * 4))
        # ABI v2 JPEG slots: variable-length payload, per-frame dims/mode.
        from worker.state import FMT_JPEG, MODE_GRAY, CamConfig
        jpg = b"\xff\xd8" + b"x" * 100 + b"\xff\xd9"
        b.fb.write(FrameMeta(epoch=2, seq=9, capture_ns=77, width=12, height=8,
                             format=FMT_JPEG, valid=1, mode=MODE_GRAY,
                             quality=73), jpg)
        fr = b.fb.read()
        assert (fr.meta.width, fr.meta.height, fr.meta.mode, fr.meta.quality) == (12, 8, 1, 73)
        assert fr.pixels == jpg and fr.meta.bytes == len(jpg)
        with pytest.raises(StateBufferError):
            b.fb.write(FrameMeta(width=17, height=8, format=FMT_JPEG, valid=1), jpg)
        with pytest.raises(StateBufferError):
            b.fb.write(FrameMeta(width=12, height=8, format=0, valid=1), jpg)
        b.user.write(FrameMeta(epoch=2, seq=1, width=8, height=8, format=FMT_JPEG,
                               valid=1, mode=0, quality=80), jpg)
        assert b.user.read().pixels == jpg
        b.user.invalidate(3)
        assert b.user.read().meta.valid == 0 and b.user.read().meta.epoch == 3
        seq1 = b.write_cam_config_request(64, 36, 1, 70)
        assert seq1 == 2  # create initialized req_seq=1
        cfg = b.read_cam_config_request()
        assert (cfg.width, cfg.height, cfg.mode, cfg.quality) == (64, 36, 1, 70)
        b.write_cam_config_applied(seq1, 64, 36, 1, 70)
        full = b.read_cam_config()
        assert full.req_seq == seq1 and full.applied_seq == seq1
        assert (full.applied_width, full.applied_height, full.applied_mode,
                full.applied_quality) == (64, 36, 1, 70)
        epoch = b.reset_epoch()
        b.write_input(5.0, 5.0, 5.0)
        new_epoch = b.request_reset()
        assert new_epoch == epoch + 1
        inp = b.read_input()
        assert inp.servo_deg == 0.0 and inp.left_mps == 0.0 and inp.right_mps == 0.0
        assert inp.seq % 2 == 0
        assert b.ready() == (0, 0, 0)
    data = bytearray(Path(path).read_bytes())
    bad = shm_root / "bad_magic.bin"
    d = bytearray(data)
    d[H_MAGIC:H_MAGIC + 4] = b"NOPE"
    bad.write_bytes(d)
    with pytest.raises(StateBufferError):
        StateBuffer.open(str(bad))
    d = bytearray(data)
    struct.pack_into("<I", d, H_RAW_W, 999)
    bad.write_bytes(d)
    with pytest.raises(StateBufferError):
        StateBuffer.open(str(bad))
    trunc = shm_root / "trunc.bin"
    trunc.write_bytes(data[:HEADER_SIZE // 2])
    with pytest.raises(StateBufferError):
        StateBuffer.open(str(trunc))

