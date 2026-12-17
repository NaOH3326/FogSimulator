from __future__ import annotations

import socket
import struct
import time
from pathlib import Path

import pytest

from tests.util import (
    insert_session, make_state_buffer, start_gateway_thread,
)
from worker.state import FrameMeta, StateBuffer

ROOT = Path(__file__).resolve().parents[1]
TYPE_ERROR = 0x8F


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


def connect(port):
    s = socket.create_connection(("127.0.0.1", port), timeout=2.0)
    s.settimeout(2.0)
    return s


def hello_payload(token, ver=1):
    tb = token.encode()
    return bytes([ver, len(tb)]) + tb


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


def _setup(manager, token="tok", status="running", sid="aaaa0001", raw_w=16, raw_h=12):
    insert_session(manager, token=token, sid=sid, status=status)
    buf = make_state_buffer(manager, sid, raw_w, raw_h, free_w=8, free_h=6)
    return buf, manager.state_path(sid)


@pytest.fixture
def gateway(manager):
    port, stop = start_gateway_thread(manager)
    try:
        yield port
    finally:
        stop()


def test_handshake_errors_and_busy(manager, gateway):
    insert_session(manager, token="start", sid="start001", status="starting")
    s = connect(gateway)
    s.sendall(pack(0x10))
    expect_error(s, "BAD_STATE")
    expect_closed(s)

    s = connect(gateway)
    s.sendall(pack(0x00, hello_payload("bad..token")))
    expect_error(s, "BAD_TOKEN")
    expect_closed(s)

    for payload, err in ((b"\x01", "BAD_LEN"),
                         (bytes([1, 5]) + b"abc", "BAD_LEN"),
                         (hello_payload("tok", ver=2), "BAD_VERSION"),
                         (hello_payload("start"), "NOT_READY"),
                         (hello_payload("missing"), "BAD_TOKEN")):
        s = connect(gateway)
        s.sendall(pack(0x00, payload))
        expect_error(s, err)
        expect_closed(s)
        s.close()
    # oversized payload during handshake is also rejected with BAD_LEN
    s = connect(gateway)
    s.sendall(struct.pack("<BBBBI", 0x00, 0, 0, 0, 4 * 1024 * 1024 + 1))
    expect_error(s, "BAD_LEN")
    expect_closed(s)
    s.close()

    _setup(manager, token="tok", sid="aaaa0001")
    s1 = connect(gateway)
    s1.sendall(pack(0x00, hello_payload("tok")))
    assert read_frame(s1) == (0x00, b"")
    s2 = connect(gateway)
    s2.sendall(pack(0x00, hello_payload("tok")))
    expect_error(s2, "BUSY")
    expect_closed(s2)
    s1.sendall(pack(0x00, hello_payload("tok")))
    expect_error(s1, "BAD_STATE")
    expect_closed(s1)
    s1.close()
    ok = False
    for _ in range(30):
        s3 = connect(gateway)
        s3.sendall(pack(0x00, hello_payload("tok")))
        t, _ = read_frame(s3)
        s3.close()
        if t == 0x00:
            ok = True
            break
        time.sleep(0.02)
    assert ok
    s4 = connect(gateway)
    s4.sendall(pack(0x00, hello_payload("tok")))
    assert read_frame(s4) == (0x00, b"")
    s4.sendall(pack(0x7A))
    expect_error(s4, "UNKNOWN_TYPE")
    s4.sendall(pack(0x11))
    expect_error(s4, "NO_FRAME")
    s4.close()


def test_api_roundtrip_and_protocol_errors(manager, gateway):
    buf, path = _setup(manager, token="tok", sid="bbbb0002")
    s = connect(gateway)
    s.sendall(pack(0x00, hello_payload("tok")))
    assert read_frame(s) == (0x00, b"")
    s.sendall(pack(0x10))
    expect_error(s, "NO_FRAME")
    ext = StateBuffer.open(path)
    w, h = 16, 12
    pix = bytes(i % 251 for i in range(w * h * 3))
    ext.processed.write(FrameMeta(epoch=0, seq=42, capture_ns=123456789, valid=1), pix)
    ext.write_imu(0, 1, (1.0, 2.0, 3.0), (4.0, 5.0, 6.0), 987654321)
    s.sendall(pack(0x01, struct.pack("<f", 1.5)))
    s.sendall(pack(0x02, struct.pack("<ff", 0.25, -0.5)))
    s.sendall(pack(0x11))
    t, p = read_frame(s)
    assert t == 0x82 and len(p) == 32
    assert struct.unpack("<ffffffQ", p) == pytest.approx((1, 2, 3, 4, 5, 6, 987654321))
    inp = ext.read_input()
    assert (inp.servo_deg, inp.left_mps, inp.right_mps) == pytest.approx((1.5, 0.25, -0.5))
    s.sendall(pack(0x01, struct.pack("<f", float("nan"))))
    s.sendall(pack(0x11))
    assert read_frame(s)[0] == 0x82
    assert ext.read_input().servo_deg == pytest.approx(1.5)
    s.sendall(pack(0x10))
    t, p = read_frame(s)
    assert t == 0x81 and len(p) == 24 + len(pix)
    seq, width, height, fmt, r0, r1, r2, cap, nbytes = struct.unpack_from("<IHHBBBBQI", p)
    assert (seq, width, height, fmt, r0, r1, r2, cap, nbytes) == (
        42, 16, 12, 0, 0, 0, 0, 123456789, len(pix))
    assert p[12:20] == struct.pack("<Q", 123456789)
    assert p[24:] == pix
    s.sendall(pack(0x10))
    assert read_frame(s) == (t, p)
    s.sendall(pack(0x01, b"\x00\x00\x00"))
    expect_error(s, "BAD_LEN")
    expect_closed(s)
    s.close()
    for payload in (struct.pack("<BBBBI", 0x10, 0, 0, 0, 4 * 1024 * 1024 + 1),
                    pack(0x81)):
        s = connect(gateway)
        s.sendall(pack(0x00, hello_payload("tok")))
        assert read_frame(s) == (0x00, b"")
        s.sendall(payload)
        expect_error(s, "BAD_LEN" if payload[:1] == b"\x10" else "BAD_STATE")
        expect_closed(s)
        s.close()
    ext.close()
    buf.close()
