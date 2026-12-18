"""Legacy FogSim Python SDK wrapper backed by sim_api C library."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Tuple

from user.api.py_api import sim_backend as _sim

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

_ERR_TEXT = {v: k for k, v in _ERR_NAMES.items()}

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

_FB_CAP = 2 * 1024 * 1024


class FogSimError(Exception):
    def __init__(self, code: int, text: str = ""):
        self.code = code
        self.text = text
        super().__init__(f"{text or 'ERROR'} ({code})")


def _raise_rc(rc: int) -> None:
    if rc == 0:
        return
    code = int(rc)
    if code in _ERR_TEXT:
        raise FogSimError(code, _ERR_TEXT[code])
    if code == _sim.SIM_API_ERR_NOT_CONNECTED:
        raise ConnectionError("not connected")
    if code == _sim.SIM_API_ERR_TIMEOUT:
        raise FogSimError(-1000, "timeout")
    raise FogSimError(-1000, f"sim_api error {code}")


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
        self._ctx = None
        self._proc_seq = 0
        self._cam_cfg: Optional[Tuple[int, int, int, int]] = None
        self._fb_buf = bytearray(_FB_CAP)
        self.sock = None

    def connect(self, host: str, port: int, token: str, timeout: float = 2.0) -> None:
        if not (1 <= len(token) <= 64):
            raise FogSimError(ERR_BAD_TOKEN, "BAD_TOKEN")
        self.close()
        rc, ctx = _sim.sim_open(host, int(port), token, timeout)
        if rc != 0:
            _raise_rc(rc)
        self._ctx = ctx
        self._proc_seq = 0
        self._cam_cfg = None

    def close(self) -> None:
        if self._ctx is not None:
            try:
                _sim.sim_close(self._ctx)
            finally:
                self._ctx = None
        self.sock = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _require_ctx(self):
        if self._ctx is None:
            raise ConnectionError("not connected")
        return self._ctx

    def set_servo(self, servo_deg: float) -> None:
        ctx = self._require_ctx()
        if not math.isfinite(servo_deg):
            return
        _raise_rc(_sim.sim_set_servo(ctx, float(servo_deg)))

    def set_motorspeed(self, left_mps: float, right_mps: float) -> None:
        ctx = self._require_ctx()
        if not (math.isfinite(left_mps) and math.isfinite(right_mps)):
            return
        _raise_rc(_sim.sim_set_motorspeed(ctx, float(left_mps), float(right_mps)))

    def cam_init(self, width: int, height: int, gray: bool = False,
                 quality: int = 80) -> Tuple[int, int, int, int]:
        ctx = self._require_ctx()
        rc, cfg = _sim.sim_cam_init(
            ctx, int(width), int(height), MODE_GRAY if gray else MODE_COLOR,
            int(quality))
        _raise_rc(rc)
        result = (int(cfg.width), int(cfg.height), int(cfg.mode), int(cfg.quality))
        self._cam_cfg = result
        return result

    def get_framebuffer(self) -> Tuple[FbMeta, bytes]:
        ctx = self._require_ctx()
        if self._cam_cfg is not None:
            w, h, mode, quality = self._cam_cfg
            use_cfg = True
        else:
            w = h = mode = quality = 0
            use_cfg = False
        rc, meta = _sim.sim_get_fb(
            ctx, use_cfg, w, h, mode, quality, self._fb_buf, len(self._fb_buf))
        _raise_rc(rc)
        out = FbMeta(seq=int(meta.seq), width=int(meta.width),
                     height=int(meta.height), format=int(meta.format),
                     capture_ns=int(meta.capture_ns), bytes=int(meta.bytes),
                     mode=int(meta.mode), quality=int(meta.quality))
        return out, bytes(self._fb_buf[:out.bytes])

    def get_imu(self) -> ImuSample:
        ctx = self._require_ctx()
        rc, sample = _sim.sim_get_imu(ctx)
        _raise_rc(rc)
        return ImuSample(ax=float(sample.ax), ay=float(sample.ay),
                         az=float(sample.az), gx=float(sample.gx),
                         gy=float(sample.gy), gz=float(sample.gz),
                         ts_ns=int(sample.ts_ns))

    def send_processed(self, jpeg: bytes, width: Optional[int] = None,
                       height: Optional[int] = None,
                       gray: Optional[bool] = None, *,
                       quality: int = 80, seq: Optional[int] = None,
                       capture_ns: int = 0) -> None:
        ctx = self._require_ctx()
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
        rc = _sim.sim_send_processed(
            ctx, jpeg, int(width), int(height),
            MODE_GRAY if gray else MODE_COLOR, int(quality), int(seq),
            int(capture_ns))
        _raise_rc(rc)

    push_processed = send_processed


FogSimClient = FogSimDevice
