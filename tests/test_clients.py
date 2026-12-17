from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from client.fogsim_client import (
    ERR_BAD_TOKEN, ERR_NO_FRAME, FogSimClient, FogSimError,
)
from tests.util import (
    insert_session, make_state_buffer, start_gateway_thread, wait_for,
)
from worker.state import FrameMeta, StateBuffer

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def gateway(manager):
    port, stop = start_gateway_thread(manager)
    try:
        yield port
    finally:
        stop()


def test_python_client_and_c_probe_against_gateway(manager, gateway, tmp_path):
    insert_session(manager, token="tok", sid="cccc0003", status="running")
    buf = make_state_buffer(manager, "cccc0003", 16, 12, free_w=8, free_h=6)
    path = manager.state_path("cccc0003")
    ext = StateBuffer.open(path)
    pix = bytes([10, 20, 30]) * (16 * 12)
    ext.processed.write(FrameMeta(epoch=0, seq=7, capture_ns=555, valid=1), pix)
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
        7, 16, 12, len(pix), 555)
    assert pixels == pix
    c.set_servo(2.5)
    c.set_motorspeed(0.1, -0.2)
    assert c.get_imu().ts_ns == 123
    assert ext.read_input().servo_deg == pytest.approx(2.5)
    ext.processed.invalidate(0)
    with pytest.raises(FogSimError) as ei:
        c.get_framebuffer()
    assert ei.value.code == ERR_NO_FRAME
    ext.processed.write(FrameMeta(epoch=0, seq=8, capture_ns=556, valid=1), pix)
    meta2, _ = c.get_framebuffer()
    assert meta2.seq == 8
    c.close()

    probe = tmp_path / "client_probe"
    subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra",
                    str(ROOT / "tests" / "cpp" / "client_probe.c"),
                    "-o", str(probe)], check=True)
    res = subprocess.run([str(probe), "127.0.0.1", str(gateway), "tok"],
                         capture_output=True, text=True, timeout=10)
    assert res.returncode == 0, res.stderr
    assert "fb seq=8" in res.stdout
    assert "imu ax=" in res.stdout
    assert wait_for(lambda: abs(ext.read_input().servo_deg - 1.5) < 1e-6)
    assert ext.read_input().left_mps == pytest.approx(0.25)
    assert ext.read_input().right_mps == pytest.approx(-0.5)
    ext.close()
    buf.close()


def test_client_examples_compile(tmp_path):
    out = tmp_path / "line_follow"
    subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra",
                    str(ROOT / "client" / "examples" / "line_follow.c"),
                    "-o", str(out)], check=True)
    assert out.exists()
