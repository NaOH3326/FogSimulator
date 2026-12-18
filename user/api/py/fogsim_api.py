"""FogSim device SDK (Python, stdlib only, protocol v2).

Mirrors user/api/c/fogsim_api.h. The API returns the real camera JPEG only; the
optional PUT_PROC processed-image return channel is for debug visualization.
"""

from __future__ import annotations

import math
import socket
import struct
from dataclasses import dataclass
from typing import Optional, Tuple

PROTO_VERSION = 2

ERR_BAD_TOKEN = -1001
ERR_BAD_VERSION = -1002
ERR_NOT_READY = -1003
ERR_BUSY = -1004
ERR_NO_FRAME = -1005
ERR_BAD_LEN = -1006
ERR_BAD_STATE = -1007
ERR_UNKNOWN_TYPE = -1008
ERR_BAD_CONFIG = -1009
ERR_BAD_IMAGE = -1010

_ERR_NAMES = {
    "BAD_TOKEN": ERR_BAD_TOKEN, "BAD_VERSION": ERR_BAD_VERSION,
    "NOT_READY": ERR_NOT_READY, "BUSY": ERR_BUSY, "NO_FRAME": ERR_NO_FRAME,
    "BAD_LEN": ERR_BAD_LEN, "BAD_STATE": ERR_BAD_STATE,
    "UNKNOWN_TYPE": ERR_UNKNOWN_TYPE,
    "BAD_CONFIG": ERR_BAD_CONFIG, "BAD_IMAGE": ERR_BAD_IMAGE,
}

TYPE_HELLO = 0x00
TYPE_SET_SERVO = 0x01
TYPE_SET_MOTORSPEED = 0x02
TYPE_GET_FB = 0x10
TYPE_GET_IMU = 0x11
TYPE_CAM_INIT = 0x12
TYPE_PUT_PROC = 0x13
TYPE_FB = 0x81
TYPE_IMU = 0x82
TYPE_ERROR = 0x8F
TYPE_CAM_INIT_OK = 0x92

MODE_COLOR = 0
MODE_GRAY = 1
FMT_JPEG = 1

MAX_PAYLOAD = 4 * 1024 * 1024
HEADER = struct.Struct("<BBBBI")
FB_HEADER = struct.Struct("<IHHBBBBQI")  # 24 bytes; capture_ns at offset 12
IMU_PAYLOAD = struct.Struct("<ffffffQ")
CAM_INIT_STRUCT = struct.Struct("<HHBBH")


class FogSimError(Exception):
    def __init__(self, code: int, text: str = ""):
        self.code = code
        self.text = text
        super().__init__(f"{text or 'ERROR'} ({code})")


def _map_error(payload: bytes) -> FogSimError:
    text = payload.decode("ascii", errors="replace")
    key = text.split()[0] if text else ""
    return FogSimError(_ERR_NAMES.get(key, -1000), text)


def jpeg_dimensions(data: bytes) -> Optional[Tuple[int, int, int]]:
    """Return (width, height, components) from a JPEG SOF marker."""
    if len(data) < 4 or data[0:2] != b"\xff\xd8" or data[-2:] != b"\xff\xd9":
        return None
    i = 2
    n = len(data)
    sof = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
           0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while i < n - 1:
        if data[i] != 0xFF:
            return None
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            return None
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xDA:
            return None
        if i + 2 > n:
            return None
        seglen = int.from_bytes(data[i:i + 2], "big")
        if seglen < 2 or i + seglen > n:
            return None
        if marker in sof:
            if seglen < 8:
                return None
            height = int.from_bytes(data[i + 3:i + 5], "big")
            width = int.from_bytes(data[i + 5:i + 7], "big")
            comps = data[i + 7]
            if width <= 0 or height <= 0:
                return None
            return width, height, comps
        i += seglen
    return None


@dataclass
class FbMeta:
    seq: int
    width: int
    height: int
    format: int
    capture_ns: int
    bytes: int
    mode: int = 0
    quality: int = 0


@dataclass
class ImuSample:
    ax: float
    ay: float
    az: float
    gx: float
    gy: float
    gz: float
    ts_ns: int

class FogSimDevice:
    def __init__(self) -> None:
        self.sock: Optional[socket.socket] = None
        self._proc_seq = 0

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
            self._send_frame(TYPE_HELLO, bytes([PROTO_VERSION, len(tb)]) + tb)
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
        self._send_frame(TYPE_SET_MOTORSPEED,
                         struct.pack("<ff", float(left_mps), float(right_mps)))

    def cam_init(self, width: int, height: int, gray: bool = False,
                 quality: int = 80) -> Tuple[int, int, int, int]:
        """Request GET_FB output format; returns effective (w, h, mode, quality)."""
        if self.sock is None:
            raise ConnectionError("not connected")
        payload = CAM_INIT_STRUCT.pack(int(width), int(height),
                                       MODE_GRAY if gray else MODE_COLOR,
                                       int(quality), 0)
        self._send_frame(TYPE_CAM_INIT, payload)
        for _ in range(4):
            typ, resp = self._read_frame()
            if typ == TYPE_ERROR:
                raise _map_error(resp)
            if typ == TYPE_CAM_INIT_OK and len(resp) == 8:
                w, h, mode, q, _rsv = CAM_INIT_STRUCT.unpack(resp)
                return int(w), int(h), int(mode), int(q)
            if typ in (TYPE_FB, TYPE_IMU):
                continue
        raise FogSimError(-1000, "no CAM_INIT_OK response")

    def get_framebuffer(self) -> Tuple[FbMeta, bytes]:
        """Pull the real camera frame as JPEG bytes."""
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
            (seq, w, h, fmt, mode, quality, _rsv,
             capture_ns, nbytes) = FB_HEADER.unpack_from(payload, 0)
            if fmt != FMT_JPEG or len(payload) != 24 + nbytes or nbytes <= 0:
                raise FogSimError(-1000, "bad FB payload")
            jpeg = payload[24:24 + nbytes]
            if not (jpeg[:2] == b"\xff\xd8" and jpeg[-2:] == b"\xff\xd9"):
                raise FogSimError(-1000, "bad JPEG payload")
            meta = FbMeta(seq=seq, width=w, height=h, format=fmt,
                          capture_ns=capture_ns, bytes=nbytes,
                          mode=mode, quality=quality)
            return meta, jpeg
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

    def send_processed(self, jpeg: bytes, width: Optional[int] = None,
                       height: Optional[int] = None,
                       gray: Optional[bool] = None, *,
                       quality: int = 80, seq: Optional[int] = None,
                       capture_ns: int = 0) -> None:
        """Optionally push a lower-controller processed JPEG (no ACK)."""
        if self.sock is None:
            raise ConnectionError("not connected")
        dims = jpeg_dimensions(jpeg)
        if dims is None:
            raise FogSimError(ERR_BAD_IMAGE, "BAD_IMAGE: not a valid JPEG")
        jw, jh, comps = dims
        if width is None:
            width = jw
        if height is None:
            height = jh
        if gray is None:
            gray = (comps == 1)
        if seq is None:
            self._proc_seq += 1
            seq = self._proc_seq
        header = FB_HEADER.pack(
            int(seq) & 0xFFFFFFFF, int(width), int(height), FMT_JPEG,
            MODE_GRAY if gray else MODE_COLOR, int(quality) & 0xFF, 0,
            int(capture_ns), len(jpeg))
        self._send_frame(TYPE_PUT_PROC, header + jpeg)

    push_processed = send_processed


FogSimClient = FogSimDevice

