"""Python mirror of client/fogsim_client.h (tests/desktop debugging)."""

from __future__ import annotations

import math
import socket
import struct
from dataclasses import dataclass
from typing import Optional, Tuple

ERR_BAD_TOKEN = -1001
ERR_BAD_VERSION = -1002
ERR_NOT_READY = -1003
ERR_BUSY = -1004
ERR_NO_FRAME = -1005
ERR_BAD_LEN = -1006
ERR_BAD_STATE = -1007
ERR_UNKNOWN_TYPE = -1008

_ERR_NAMES = {
    "BAD_TOKEN": ERR_BAD_TOKEN, "BAD_VERSION": ERR_BAD_VERSION,
    "NOT_READY": ERR_NOT_READY, "BUSY": ERR_BUSY, "NO_FRAME": ERR_NO_FRAME,
    "BAD_LEN": ERR_BAD_LEN, "BAD_STATE": ERR_BAD_STATE,
    "UNKNOWN_TYPE": ERR_UNKNOWN_TYPE,
}

TYPE_HELLO = 0x00
TYPE_SET_SERVO = 0x01
TYPE_SET_MOTORSPEED = 0x02
TYPE_GET_FB = 0x10
TYPE_GET_IMU = 0x11
TYPE_FB = 0x81
TYPE_IMU = 0x82
TYPE_ERROR = 0x8F
MAX_PAYLOAD = 4 * 1024 * 1024
HEADER = struct.Struct("<BBBBI")
FB_HEADER = struct.Struct("<IHHBBBBQI")
IMU_PAYLOAD = struct.Struct("<ffffffQ")


class FogSimError(Exception):
    def __init__(self, code: int, text: str = ""):
        self.code = code
        self.text = text
        super().__init__(f"{text or 'ERROR'} ({code})")


def _map_error(payload: bytes) -> FogSimError:
    text = payload.decode("ascii", errors="replace")
    key = text.split()[0] if text else ""
    return FogSimError(_ERR_NAMES.get(key, -1000), text)


@dataclass
class FbMeta:
    seq: int
    width: int
    height: int
    format: int
    capture_ns: int
    bytes: int


@dataclass
class ImuSample:
    ax: float
    ay: float
    az: float
    gx: float
    gy: float
    gz: float
    ts_ns: int


class FogSimClient:
    def __init__(self) -> None:
        self.sock: Optional[socket.socket] = None

    def connect(self, host: str, port: int, token: str, timeout: float = 2.0) -> None:
        if not (1 <= len(token) <= 64):
            raise FogSimError(ERR_BAD_TOKEN, "BAD_TOKEN")
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        self.sock = sock
        try:
            tb = token.encode("utf-8")
            self._send_frame(TYPE_HELLO, bytes([1, len(tb)]) + tb)
            typ, payload = self._read_frame()
            if typ == TYPE_ERROR:
                raise _map_error(payload)
            if typ != TYPE_HELLO or payload:
                raise FogSimError(-1000, "bad handshake response")
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            finally:
                self.sock = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _send_frame(self, typ: int, payload: bytes = b"") -> None:
        if self.sock is None:
            raise ConnectionError("not connected")
        self.sock.sendall(HEADER.pack(typ, 0, 0, 0, len(payload)) + payload)

    def _recv_exact(self, n: int) -> bytes:
        if self.sock is None:
            raise ConnectionError("not connected")
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("connection closed")
            buf.extend(chunk)
        return bytes(buf)

    def _read_frame(self) -> Tuple[int, bytes]:
        h = self._recv_exact(8)
        typ, _, _, _, plen = HEADER.unpack(h)
        if plen > MAX_PAYLOAD:
            raise FogSimError(ERR_BAD_LEN, "BAD_LEN")
        payload = self._recv_exact(plen) if plen else b""
        return typ, payload

    def set_servo(self, servo_deg: float) -> None:
        if not math.isfinite(servo_deg):
            return
        self._send_frame(TYPE_SET_SERVO, struct.pack("<f", float(servo_deg)))

    def set_motorspeed(self, left_mps: float, right_mps: float) -> None:
        if not (math.isfinite(left_mps) and math.isfinite(right_mps)):
            return
        self._send_frame(TYPE_SET_MOTORSPEED, struct.pack("<ff", float(left_mps), float(right_mps)))

    def get_framebuffer(self) -> Tuple[FbMeta, bytes]:
        if self.sock is None:
            raise ConnectionError("not connected")
        self._send_frame(TYPE_GET_FB)
        for _ in range(8):
            typ, payload = self._read_frame()
            if typ == TYPE_ERROR:
                raise _map_error(payload)
            if typ != TYPE_FB:
                continue
            if len(payload) < 24:
                raise FogSimError(-1000, "short FB header")
            seq, w, h, fmt, _r0, _r1, _r2, capture_ns, nbytes = FB_HEADER.unpack_from(payload, 0)
            if fmt != 0 or len(payload) != 24 + nbytes or nbytes != w * h * 3:
                raise FogSimError(-1000, "bad FB payload")
            meta = FbMeta(seq=seq, width=w, height=h, format=fmt,
                          capture_ns=capture_ns, bytes=nbytes)
            return meta, payload[24:24 + nbytes]
        raise FogSimError(-1000, "no FB response")

    def get_imu(self) -> ImuSample:
        if self.sock is None:
            raise ConnectionError("not connected")
        self._send_frame(TYPE_GET_IMU)
        for _ in range(5):
            typ, payload = self._read_frame()
            if typ == TYPE_ERROR:
                raise _map_error(payload)
            if typ != TYPE_IMU or len(payload) != 32:
                continue
            vals = IMU_PAYLOAD.unpack(payload)
            return ImuSample(*vals)
        raise FogSimError(-1000, "no IMU response")
