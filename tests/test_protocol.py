from __future__ import annotations

import os
import socket
import struct
import time

import cv2
import numpy as np
import pytest

from tests.util import (
    insert_session, make_state_buffer, start_gateway_thread, wait_for,
)
from worker.state import (
    FB_CAPACITY, FMT_JPEG, USER_CAPACITY, FrameMeta, StateBuffer,
)

TYPE_HELLO = 0x00
TYPE_SET_SERVO = 0x01
TYPE_SET_MOTORSPEED = 0x02
TYPE_GET_FB = 0x10
TYPE_GET_IMU = 0x11
TYPE_CAM_INIT = 0x12
TYPE_PUT_PROC = 0x13
TYPE_GET_TELEMETRY = 0x14
TYPE_FB = 0x81
TYPE_IMU = 0x82
TYPE_TELEMETRY = 0x83
TYPE_ERROR = 0x8F
TYPE_CAM_INIT_OK = 0x92
FB_HEADER = struct.Struct("<IHHBBBBQI")
TELEMETRY = struct.Struct("<IIQQfffI")


def pack(t, p=b""):
    return struct.pack("<BBBBI", t, 0, 0, 0, len(p)) + p


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError
        buf.extend(chunk)
    return bytes(buf)


def read_frame(sock):
    h = recv_exact(sock, 8)
    t, _, _, _, n = struct.unpack("<BBBBI", h)
    return t, (recv_exact(sock, n) if n else b"")


def connect_path(path):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2.0)
    s.connect(path)
    return s


def connect_sid(manager, sid):
    path = manager.api_socket_path(sid)
    assert wait_for(lambda: os.path.exists(path), 3.0), f"socket not ready: {path}"
    return connect_path(path)


def hello_payload(marker="", ver=2):
    mb = marker.encode()
    return bytes([ver, len(mb)]) + mb


def expect_error(sock, text):
    t, p = read_frame(sock)
    assert t == TYPE_ERROR, (t, p)
    assert p.decode() == text


def expect_closed(sock):
    try:
        data = sock.recv(1)
    except (ConnectionResetError, socket.timeout):
        return
    assert data == b""


def hello(manager, sid):
    s = connect_sid(manager, sid)
    s.sendall(pack(TYPE_HELLO, hello_payload(sid)))
    assert read_frame(s) == (TYPE_HELLO, b"")
    return s


def make_jpeg(w=64, h=36, gray=False):
    if gray:
        arr = np.full((h, w), 150, dtype=np.uint8)
    else:
        arr = np.full((h, w, 3), (12, 34, 56), dtype=np.uint8)
        arr[h // 2:, :] = (200, 100, 50)
    ok, enc = cv2.imencode(".jpg", arr, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    assert ok
    return enc.tobytes()


def proc_payload(jpeg, width=64, height=36, gray=False, fmt=1, seq=1,
                 quality=80, capture_ns=123, nbytes=None):
    n = len(jpeg) if nbytes is None else nbytes
    return FB_HEADER.pack(seq, width, height, fmt, 1 if gray else 0,
                          quality, 0, capture_ns, n) + jpeg


def _setup(manager, status="running", sid="aaaa0001",
           raw_w=128, raw_h=72):
    insert_session(manager, sid=sid, status=status)
    buf = make_state_buffer(manager, sid, raw_w, raw_h, free_w=8, free_h=6)
    return buf, manager.state_path(sid)


@pytest.fixture
def gateway(manager):
    gw, stop = start_gateway_thread(manager)
    try:
        yield gw
    finally:
        stop()


def test_handshake_errors_and_busy(manager, gateway):
    buf, _ = _setup(manager, sid="aaaa0001")
    s = connect_sid(manager, "aaaa0001")
    s.sendall(pack(TYPE_GET_FB))
    expect_error(s, "BAD_STATE")
    expect_closed(s)
    s.close()

    s = connect_sid(manager, "aaaa0001")
    s.sendall(pack(TYPE_HELLO, hello_payload("wrong")))
    expect_error(s, "BAD_SESSION")
    expect_closed(s)
    s.close()

    for payload, err in (
        (b"\x02", "BAD_LEN"),
        (bytes([2, 5]) + b"abc", "BAD_LEN"),
        (hello_payload("aaaa0001", ver=1), "BAD_VERSION"),
        (hello_payload("aaaa0001", ver=3), "BAD_VERSION"),
    ):
        s = connect_sid(manager, "aaaa0001")
        s.sendall(pack(TYPE_HELLO, payload))
        expect_error(s, err)
        expect_closed(s)
        s.close()

    insert_session(manager, sid="start001", status="starting")
    s = connect_sid(manager, "start001")
    s.sendall(pack(TYPE_HELLO, hello_payload("start001")))
    expect_error(s, "NOT_READY")
    expect_closed(s)
    s.close()

    s = connect_sid(manager, "aaaa0001")
    s.sendall(struct.pack("<BBBBI", TYPE_HELLO, 0, 0, 0, 4 * 1024 * 1024 + 1))
    expect_error(s, "BAD_LEN")
    expect_closed(s)
    s.close()

    s1 = hello(manager, "aaaa0001")
    s2 = connect_sid(manager, "aaaa0001")
    s2.sendall(pack(TYPE_HELLO, hello_payload("aaaa0001")))
    expect_error(s2, "BUSY")
    expect_closed(s2)
    s2.close()
    s1.sendall(pack(TYPE_HELLO, hello_payload("aaaa0001")))
    expect_error(s1, "BAD_STATE")
    expect_closed(s1)
    s1.close()
    ok = False
    for _ in range(30):
        s3 = connect_sid(manager, "aaaa0001")
        s3.sendall(pack(TYPE_HELLO, hello_payload("aaaa0001")))
        t, _ = read_frame(s3)
        s3.close()
        if t == TYPE_HELLO:
            ok = True
            break
        time.sleep(0.02)
    assert ok
    s4 = hello(manager, "aaaa0001")
    s4.sendall(pack(0x7A))
    expect_error(s4, "UNKNOWN_TYPE")
    s4.sendall(pack(TYPE_GET_IMU))
    expect_error(s4, "NO_FRAME")
    s4.close()
    buf.close()


def test_api_roundtrip_and_protocol_errors(manager, gateway):
    buf, path = _setup(manager, sid="bbbb0002")
    s = hello(manager, "bbbb0002")
    s.sendall(pack(TYPE_GET_FB))
    expect_error(s, "NO_FRAME")
    ext = StateBuffer.open(path)
    jpg = make_jpeg(64, 36)
    ext.fb.write(FrameMeta(epoch=0, seq=42, capture_ns=123456789, width=64,
                           height=36, format=FMT_JPEG, valid=1, mode=0,
                           quality=80), jpg)
    ext.write_imu(0, 1, (1.0, 2.0, 3.0), (4.0, 5.0, 6.0), 987654321)
    s.sendall(pack(TYPE_SET_SERVO, struct.pack("<f", 1.5)))
    s.sendall(pack(TYPE_SET_MOTORSPEED, struct.pack("<ff", 0.25, -0.5)))
    s.sendall(pack(TYPE_GET_IMU))
    t, p = read_frame(s)
    assert t == TYPE_IMU and len(p) == 32
    assert struct.unpack("<ffffffQ", p) == pytest.approx(
        (1, 2, 3, 4, 5, 6, 987654321))
    raw_meta = FrameMeta(epoch=0, seq=17, capture_ns=222333, width=128,
                         height=72, format=0, valid=1,
                         pose_x=1.25, pose_y=2.5, pose_yaw=0.75)
    ext.raw.write(raw_meta, bytes(128 * 72 * 4))
    ext.set_sim_counters(12, 34560000)
    s.sendall(pack(TYPE_GET_TELEMETRY))
    t, p = read_frame(s)
    assert t == TYPE_TELEMETRY and len(p) == 40
    assert TELEMETRY.unpack(p) == pytest.approx(
        (17, 12, 34560000, 222333, 1.25, 2.5, 0.75, 0))
    inp = ext.read_input()
    assert (inp.servo_deg, inp.left_mps, inp.right_mps) == pytest.approx(
        (1.5, 0.25, -0.5))
    s.sendall(pack(TYPE_SET_SERVO, struct.pack("<f", float("nan"))))
    s.sendall(pack(TYPE_GET_IMU))
    assert read_frame(s)[0] == TYPE_IMU
    assert ext.read_input().servo_deg == pytest.approx(1.5)
    s.sendall(pack(TYPE_GET_FB))
    t, p = read_frame(s)
    assert t == TYPE_FB and len(p) == 24 + len(jpg)
    seq, width, height, fmt, mode, quality, rsv, cap, nbytes = \
        FB_HEADER.unpack_from(p)
    assert (seq, width, height, fmt, mode, quality, rsv, cap, nbytes) == (
        42, 64, 36, 1, 0, 80, 0, 123456789, len(jpg))
    assert p[12:20] == struct.pack("<Q", 123456789)
    assert p[24:] == jpg
    s.sendall(pack(TYPE_GET_FB))
    assert read_frame(s) == (t, p)
    s.sendall(pack(TYPE_SET_SERVO, b"\x00\x00\x00"))
    expect_error(s, "BAD_LEN")
    expect_closed(s)
    s.close()
    for payload in (
        struct.pack("<BBBBI", TYPE_GET_FB, 0, 0, 0, 4 * 1024 * 1024 + 1),
        pack(TYPE_FB),
        pack(TYPE_TELEMETRY),
        pack(TYPE_CAM_INIT_OK),
    ):
        s = hello(manager, "bbbb0002")
        s.sendall(payload)
        expect_error(s, "BAD_LEN" if payload[:1] == b"\x10" else "BAD_STATE")
        expect_closed(s)
        s.close()
    s = hello(manager, "bbbb0002")
    s.sendall(pack(TYPE_GET_TELEMETRY, b"x"))
    expect_error(s, "BAD_LEN")
    expect_closed(s)
    s.close()
    ext.close()
    buf.close()


def test_cam_init_and_fb_header(manager, gateway):
    buf, path = _setup(manager, sid="cccc0004")
    ext = StateBuffer.open(path)
    s = hello(manager, "cccc0004")
    jpg0 = make_jpeg(64, 36)
    ext.fb.write(FrameMeta(epoch=0, seq=1, capture_ns=5, width=64, height=36,
                           format=FMT_JPEG, valid=1, mode=0, quality=80), jpg0)
    s.sendall(pack(TYPE_CAM_INIT, struct.pack("<HHBBH", 64, 36, 1, 70, 0)))
    t, p = read_frame(s)
    assert t == TYPE_CAM_INIT_OK and len(p) == 8
    assert struct.unpack("<HHBBH", p) == (64, 36, 1, 70, 0)
    cfg = ext.read_cam_config_request()
    assert (cfg.width, cfg.height, cfg.mode, cfg.quality) == (64, 36, 1, 70)
    # Server-side CAM_INIT invalidated the old FB frame.
    s.sendall(pack(TYPE_GET_FB))
    expect_error(s, "NO_FRAME")
    for args in ((64, 48, 0, 80), (32, 18, 0, 80), (64, 36, 2, 80),
                 (64, 36, 0, 0), (64, 36, 0, 101), (65, 37, 0, 80),
                 (256, 144, 0, 80)):
        s.sendall(pack(TYPE_CAM_INIT, struct.pack("<HHBBH", *args, 0)))
        expect_error(s, "BAD_CONFIG")
    # Still alive after rejected configs.
    s.sendall(pack(TYPE_CAM_INIT, struct.pack("<HHBBH", 128, 72, 0, 95, 0)))
    t, p = read_frame(s)
    assert t == TYPE_CAM_INIT_OK
    jpg1 = make_jpeg(128, 72)
    ext.fb.write(FrameMeta(epoch=0, seq=9, capture_ns=77, width=128, height=72,
                           format=FMT_JPEG, valid=1, mode=0, quality=95), jpg1)
    s.sendall(pack(TYPE_GET_FB))
    t, p = read_frame(s)
    assert t == TYPE_FB
    seq, w, h, fmt, mode, quality, rsv, cap, nbytes = FB_HEADER.unpack_from(p)
    assert (seq, w, h, fmt, mode, quality, rsv, nbytes) == (
        9, 128, 72, 1, 0, 95, 0, len(jpg1))
    assert p[24:] == jpg1
    s.sendall(pack(TYPE_CAM_INIT, b"\x00\x00\x00\x00"))
    expect_error(s, "BAD_LEN")
    expect_closed(s)
    s.close()
    ext.close()
    buf.close()


def test_put_proc_validation_and_latest_wins(manager, gateway):
    buf, path = _setup(manager, sid="dddd0005")
    ext = StateBuffer.open(path)
    s = hello(manager, "dddd0005")
    color = make_jpeg(64, 36)
    s.sendall(pack(TYPE_PUT_PROC, proc_payload(
        color, width=64, height=36, seq=77, quality=81, capture_ns=111)))
    assert wait_for(lambda: ext.user.read().meta.valid == 1)
    u = ext.user.read()
    assert (u.meta.seq, u.meta.width, u.meta.height, u.meta.format,
            u.meta.mode, u.meta.quality, u.meta.capture_ns) == (
        1, 64, 36, FMT_JPEG, 0, 81, 111)
    assert u.pixels == color
    # Latest-wins: a second push replaces the first with a server-side seq.
    s.sendall(pack(TYPE_PUT_PROC, proc_payload(
        color, width=64, height=36, seq=77, capture_ns=222)))
    assert wait_for(lambda: ext.user.read().meta.seq == 2)
    assert ext.user.read().meta.capture_ns == 222
    bad_cases = [
        proc_payload(color, fmt=0),
        proc_payload(b"junk", width=64, height=36, nbytes=4),
        proc_payload(color, width=32, height=18),
        proc_payload(color, width=64, height=36, gray=True),
        proc_payload(color, width=200, height=112),
        proc_payload(color, width=64, height=36, nbytes=len(color) + 1),
        b"short",
        proc_payload(b"\xff\xd8" + b"x" * (USER_CAPACITY + 10) + b"\xff\xd9",
                     width=64, height=36),
    ]
    for payload in bad_cases:
        s.sendall(pack(TYPE_PUT_PROC, payload))
        expect_error(s, "BAD_IMAGE")
    # Invalid pushes neither overwrite the user slot nor close the connection.
    assert ext.user.read().meta.seq == 2
    ext.write_imu(0, 1, (0.0, 0.0, 9.81), (0.0, 0.0, 0.1), 55)
    s.sendall(pack(TYPE_GET_IMU))
    assert read_frame(s)[0] == TYPE_IMU
    # A grayscale JPEG with matching header is accepted.
    gray = make_jpeg(32, 18, gray=True)
    s.sendall(pack(TYPE_PUT_PROC, proc_payload(
        gray, width=32, height=18, gray=True, capture_ns=333)))
    assert wait_for(lambda: ext.user.read().meta.seq == 3)
    u = ext.user.read()
    assert u.meta.mode == 1 and u.pixels == gray
    s.close()
    ext.close()
    buf.close()
