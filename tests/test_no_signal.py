from __future__ import annotations

import os
import socket
import struct
import time

import cv2
import numpy as np
from fastapi.testclient import TestClient

from portal.app import create_app
from tests.util import SpawnRecorder, make_state_buffer, wait_for
from worker.state import StateBuffer

HEADER = struct.Struct("<BBBBI")
FB_HEADER = struct.Struct("<IHHBBBBQI")


def _pack(t, p=b""):
    return HEADER.pack(t, 0, 0, 0, len(p)) + p


def _hello(marker):
    mb = marker.encode()
    return bytes([2, len(mb)]) + mb


def _jpeg(w=64, h=36):
    arr = np.full((h, w, 3), (40, 80, 120), dtype=np.uint8)
    ok, enc = cv2.imencode(".jpg", arr, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    assert ok
    return enc.tobytes()


def _put_proc(jpeg, w=64, h=36, seq=1):
    return FB_HEADER.pack(seq, w, h, 1, 0, 80, 0, 123, len(jpeg)) + jpeg


def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError
        buf.extend(chunk)
    return bytes(buf)


def test_algo_view_no_signal_timeout_and_recovery(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    monkeypatch.setenv("FOGSIM_ALGO_TIMEOUT_MS", "150")
    app = create_app(data_dir=str(data_dir))
    with TestClient(app, follow_redirects=False) as client:
        assert client.post("/login", data={"password": "pw"}).status_code == 303
        mgr = app.state.manager
        mgr._spawn = SpawnRecorder(pid=900001)
        r = client.post("/sessions/new", data={
            "world": "demo", "vehicle": "demo_car"})
        assert r.status_code == 303
        sid = r.headers["location"].removeprefix("/s/")
        row = mgr.get_by_sid(sid)
        buf = make_state_buffer(mgr, sid, 128, 72, free_w=8, free_h=6)
        buf.close()
        assert mgr._update_status(sid, "running", ("starting",))
        sock_path = mgr.api_socket_path(sid)
        assert wait_for(lambda: os.path.exists(sock_path), 3.0)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(2.0)
        sock.connect(sock_path)
        sock.sendall(_pack(0x00, _hello(sid)))
        h = _recv_exact(sock, 8)
        t, _, _, _, n = HEADER.unpack(h)
        assert t == 0x00 and n == 0
        st = client.get(f"/s/{sid}/user/state").json()
        assert st["connected"] is True and st["has_signal"] is False
        assert st["timeout_ms"] == 150

        jpg = _jpeg()
        sock.sendall(_pack(0x13, _put_proc(jpg)))
        assert wait_for(
            lambda: client.get(f"/s/{sid}/user/state").json()["has_signal"], 2.0)
        st = client.get(f"/s/{sid}/user/state").json()
        assert (st["seq"], st["width"], st["height"], st["mode"]) == (1, 64, 36, 0)
        assert st["age_ms"] is not None and st["age_ms"] <= 150

        time.sleep(0.25)
        st = client.get(f"/s/{sid}/user/state").json()
        assert st["has_signal"] is False and st["connected"] is True
        assert st["age_ms"] >= 150

        sock.sendall(_pack(0x13, _put_proc(jpg, seq=2)))
        assert wait_for(
            lambda: client.get(f"/s/{sid}/user/state").json()["has_signal"], 2.0)
        assert client.get(f"/s/{sid}/user/state").json()["seq"] == 2

        sock.close()
        assert wait_for(
            lambda: client.get(f"/s/{sid}/user/state").json()["connected"] is False, 2.0)
        st = client.get(f"/s/{sid}/user/state").json()
        assert st["has_signal"] is False

        mgr._update_status(sid, "failed", ("running",), message="done")
        mgr._active_procs.pop(sid, None)
