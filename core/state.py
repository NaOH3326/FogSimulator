"""FogSim shared state buffer (state.bin) Python mirror.

ABI single source of truth lives in controllers/common/state_buffer.h.
Keep every offset/constant here in sync with that header (test_buffer_abi.py
checks parity). Buffer lives on tmpfs (/dev/shm/fogsim/<sid>/state.bin), uses
double-buffered frame slots plus seqlock-style odd/even version guards for
small records, and never blocks writers on readers (latest-wins).
"""

from __future__ import annotations

import math
import mmap
import os
import struct
import time
from dataclasses import dataclass
from typing import Optional, Tuple

MAGIC = b"FOGSBUF2"
VERSION = 2
HEADER_SIZE = 512
CONTROL_OFF = 512
CONTROL_SIZE = 256
INPUT_OFF = 768
INPUT_SIZE = 64
CAM_OFF = 832
CAM_SIZE = 128
IMU_OFF = 960
IMU_SIZE = 128
CAMCFG_OFF = 1088
CAMCFG_SIZE = 128
SLOT_CTRL_SIZE = 64
META_SIZE = 64
FIRST_SLOT_OFF = 1280
ALIGN = 256

# JPEG slot capacities (double-buffered, bytes per frame).
FB_CAPACITY = 2 * 1024 * 1024
USER_CAPACITY = 512 * 1024
CAM_MIN_DIM = 32
CAM_ASPECT_TOL = 0.01
CAM_MAX_FPS = 100

# Header field offsets (all little-endian)
H_MAGIC = 0
H_VERSION = 8
H_HEADER_SIZE = 12
H_TOTAL_SIZE = 16
H_RAW_W = 24
H_RAW_H = 28
H_PROC_W = 32
H_PROC_H = 36
H_FREE_W = 40
H_FREE_H = 44
H_CONTROL_OFF = 56
H_INPUT_OFF = 64
H_CAM_OFF = 72
H_IMU_OFF = 80
H_RAW_SLOT_OFF = 88
H_RAW_META0 = 96
H_RAW_META1 = 104
H_RAW_PIX0 = 112
H_RAW_PIX1 = 120
H_PROC_SLOT_OFF = 128
H_PROC_META0 = 136
H_PROC_META1 = 144
H_PROC_PIX0 = 152
H_PROC_PIX1 = 160
H_FREE_SLOT_OFF = 168
H_FREE_META0 = 176
H_FREE_META1 = 184
H_FREE_PIX0 = 192
H_FREE_PIX1 = 200
H_CAMCFG_OFF = 208
H_FB_SLOT_OFF = 216
H_FB_META0 = 224
H_FB_META1 = 232
H_FB_PIX0 = 240
H_FB_PIX1 = 248
H_USER_SLOT_OFF = 256
H_USER_META0 = 264
H_USER_META1 = 272
H_USER_PIX0 = 280
H_USER_PIX1 = 288

# Control block field offsets (relative to CONTROL_OFF)
C_RESET_EPOCH = 0
C_SIM_STEP_CTR = 8
C_SIM_TIME_NS = 16
C_HEARTBEAT_NS = 24
C_STOP_FLAG = 32
C_DESIRED_PAUSED = 40
C_SIM_STATE = 41
C_CAR_READY = 42
C_FREECAM_READY = 43
C_WORKER_READY = 44

# Input slot offsets (relative to INPUT_OFF)
I_SEQ = 0
I_SERVO = 8
I_LEFT = 12
I_RIGHT = 16

# Camera desired-state offsets (relative to CAM_OFF)
K_SEQ = 0
K_TX = 8
K_TY = 16
K_TZ = 24
K_DIST = 32
K_AZ = 40
K_EL = 48

# IMU slot offsets (relative to IMU_OFF)
M_VERSION = 0
M_EPOCH = 8
M_VALID = 16
M_AX = 24
M_AY = 28
M_AZ = 32
M_GX = 36
M_GY = 40
M_GZ = 44
M_TS = 48

# Frame slot control offsets (relative to slot ctrl off)
S_ACTIVE = 0
S_VERSION = 8

# Camera output config block (relative to CAMCFG_OFF); independent seqlocks
# for the gateway-owned request and postproc-owned applied snapshot.
Q_REQ_VER = 0
Q_REQ_SEQ = 8
Q_REQ_W = 16
Q_REQ_H = 18
Q_REQ_MODE = 20
Q_REQ_QUALITY = 21
Q_REQ_FPS = 22
Q_APP_VER = 24
Q_APP_SEQ = 32
Q_APP_W = 40
Q_APP_H = 42
Q_APP_MODE = 44
Q_APP_QUALITY = 45
Q_APP_FPS = 46

# Frame metadata offsets (relative to meta off)
E_EPOCH = 0
E_SEQ = 8
E_CAPTURE_NS = 16
E_WIDTH = 24
E_HEIGHT = 28
E_FORMAT = 32
E_VALID = 36
E_POSE_X = 40
E_POSE_Y = 44
E_POSE_YAW = 48
E_BYTES = 52
E_MODE = 56
E_QUALITY = 57
E_RESERVED = 56

SIM_RUNNING = 0
SIM_PAUSED = 1
FMT_RGB888 = 0
FMT_JPEG = 1
MODE_COLOR = 0
MODE_GRAY = 1

DEFAULT_RAW_W, DEFAULT_RAW_H = 1280, 720
DEFAULT_FREE_W, DEFAULT_FREE_H = 1280, 720


def _even_dim(v: int) -> int:
    v = int(v)
    return max(2, v - (v % 2))


def default_cam_config(raw_w: int, raw_h: int) -> Tuple[int, int, int, int, int]:
    """Default GET_FB config: color, q80, source FPS, width capped at 640."""
    raw_w, raw_h = int(raw_w), int(raw_h)
    if raw_w <= 640:
        return (_even_dim(raw_w), _even_dim(raw_h), MODE_COLOR, 80, 0)
    w = 640
    h = _even_dim(int(round(raw_h * float(w) / float(raw_w))))
    return (w, h, MODE_COLOR, 80, 0)


def validate_cam_config(raw_w: int, raw_h: int, width: int, height: int,
                        mode: int, quality: int, fps: int = 0) -> Optional[str]:
    """Return an error string when CAM_INIT parameters are not acceptable."""
    if not isinstance(width, int) or not isinstance(height, int):
        return "width and height must be integers"
    if width < CAM_MIN_DIM or height < CAM_MIN_DIM:
        return f"width and height must be >= {CAM_MIN_DIM}"
    if width > int(raw_w) or height > int(raw_h):
        return "requested size exceeds camera render resolution"
    if width % 2 or height % 2:
        return "width and height must be even"
    if mode not in (MODE_COLOR, MODE_GRAY):
        return "mode must be 0 (color) or 1 (grayscale)"
    if not isinstance(quality, int) or not (1 <= quality <= 100):
        return "quality must be in [1, 100]"
    if not isinstance(fps, int) or isinstance(fps, bool):
        return "fps must be an integer"
    if fps < 0 or fps > CAM_MAX_FPS:
        return f"fps must be 0 (source) or in [1, {CAM_MAX_FPS}]"
    src_ratio = float(raw_w) / float(raw_h)
    got_ratio = float(width) / float(height)
    if abs(got_ratio - src_ratio) > CAM_ASPECT_TOL * src_ratio:
        return "aspect ratio must match the camera source"
    return None


def _align(x: int, a: int = ALIGN) -> int:
    return (x + a - 1) // a * a


@dataclass(frozen=True)
class StateLayout:
    raw_w: int
    raw_h: int
    proc_w: int
    proc_h: int
    free_w: int
    free_h: int
    total_size: int
    raw_slot_off: int
    raw_meta_off: Tuple[int, int]
    raw_pixels_off: Tuple[int, int]
    proc_slot_off: int
    proc_meta_off: Tuple[int, int]
    proc_pixels_off: Tuple[int, int]
    free_slot_off: int
    free_meta_off: Tuple[int, int]
    free_pixels_off: Tuple[int, int]
    fb_slot_off: int
    fb_meta_off: Tuple[int, int]
    fb_pixels_off: Tuple[int, int]
    user_slot_off: int
    user_meta_off: Tuple[int, int]
    user_pixels_off: Tuple[int, int]

    def as_header_items(self):
        return {
            H_RAW_W: self.raw_w, H_RAW_H: self.raw_h,
            H_PROC_W: self.proc_w, H_PROC_H: self.proc_h,
            H_FREE_W: self.free_w, H_FREE_H: self.free_h,
            H_CONTROL_OFF: CONTROL_OFF, H_INPUT_OFF: INPUT_OFF,
            H_CAM_OFF: CAM_OFF, H_IMU_OFF: IMU_OFF, H_CAMCFG_OFF: CAMCFG_OFF,
            H_RAW_SLOT_OFF: self.raw_slot_off,
            H_RAW_META0: self.raw_meta_off[0], H_RAW_META1: self.raw_meta_off[1],
            H_RAW_PIX0: self.raw_pixels_off[0], H_RAW_PIX1: self.raw_pixels_off[1],
            H_PROC_SLOT_OFF: self.proc_slot_off,
            H_PROC_META0: self.proc_meta_off[0], H_PROC_META1: self.proc_meta_off[1],
            H_PROC_PIX0: self.proc_pixels_off[0], H_PROC_PIX1: self.proc_pixels_off[1],
            H_FREE_SLOT_OFF: self.free_slot_off,
            H_FREE_META0: self.free_meta_off[0], H_FREE_META1: self.free_meta_off[1],
            H_FREE_PIX0: self.free_pixels_off[0], H_FREE_PIX1: self.free_pixels_off[1],
            H_FB_SLOT_OFF: self.fb_slot_off,
            H_FB_META0: self.fb_meta_off[0], H_FB_META1: self.fb_meta_off[1],
            H_FB_PIX0: self.fb_pixels_off[0], H_FB_PIX1: self.fb_pixels_off[1],
            H_USER_SLOT_OFF: self.user_slot_off,
            H_USER_META0: self.user_meta_off[0], H_USER_META1: self.user_meta_off[1],
            H_USER_PIX0: self.user_pixels_off[0], H_USER_PIX1: self.user_pixels_off[1],
        }


def compute_layout(raw_w: int, raw_h: int, proc_w: Optional[int] = None,
                   proc_h: Optional[int] = None, free_w: int = DEFAULT_FREE_W,
                   free_h: int = DEFAULT_FREE_H) -> StateLayout:
    if raw_w <= 0 or raw_h <= 0 or free_w <= 0 or free_h <= 0:
        raise ValueError("frame dimensions must be positive")
    proc_w = raw_w if proc_w is None else proc_w
    proc_h = raw_h if proc_h is None else proc_h
    if proc_w <= 0 or proc_h <= 0:
        raise ValueError("frame dimensions must be positive")
    off = FIRST_SLOT_OFF
    raw_slot_off = off
    off += SLOT_CTRL_SIZE
    raw_meta, raw_pix = [], []
    raw_bytes = raw_w * raw_h * 4  # BGRA
    for _ in range(2):
        raw_meta.append(off)
        off += META_SIZE
        off = _align(off)
        raw_pix.append(off)
        off += raw_bytes
    proc_slot_off = off
    off += SLOT_CTRL_SIZE
    proc_meta, proc_pix = [], []
    proc_bytes = proc_w * proc_h * 3
    for _ in range(2):
        proc_meta.append(off)
        off += META_SIZE
        off = _align(off)
        proc_pix.append(off)
        off += proc_bytes
    free_slot_off = off
    off += SLOT_CTRL_SIZE
    free_meta, free_pix = [], []
    free_bytes = free_w * free_h * 3
    for _ in range(2):
        free_meta.append(off)
        off += META_SIZE
        off = _align(off)
        free_pix.append(off)
        off += free_bytes
    fb_slot_off = off
    off += SLOT_CTRL_SIZE
    fb_meta, fb_pix = [], []
    for _ in range(2):
        fb_meta.append(off)
        off += META_SIZE
        off = _align(off)
        fb_pix.append(off)
        off += FB_CAPACITY
    user_slot_off = off
    off += SLOT_CTRL_SIZE
    user_meta, user_pix = [], []
    for _ in range(2):
        user_meta.append(off)
        off += META_SIZE
        off = _align(off)
        user_pix.append(off)
        off += USER_CAPACITY
    total = _align(off)
    return StateLayout(
        raw_w=raw_w, raw_h=raw_h, proc_w=proc_w, proc_h=proc_h,
        free_w=free_w, free_h=free_h, total_size=total,
        raw_slot_off=raw_slot_off, raw_meta_off=tuple(raw_meta), raw_pixels_off=tuple(raw_pix),
        proc_slot_off=proc_slot_off, proc_meta_off=tuple(proc_meta), proc_pixels_off=tuple(proc_pix),
        free_slot_off=free_slot_off, free_meta_off=tuple(free_meta), free_pixels_off=tuple(free_pix),
        fb_slot_off=fb_slot_off, fb_meta_off=tuple(fb_meta), fb_pixels_off=tuple(fb_pix),
        user_slot_off=user_slot_off, user_meta_off=tuple(user_meta),
        user_pixels_off=tuple(user_pix),
    )


class StateBufferError(RuntimeError):
    pass


class StateBufferBusy(StateBufferError):
    pass


@dataclass
class FrameMeta:
    epoch: int = 0
    seq: int = 0
    capture_ns: int = 0
    width: int = 0
    height: int = 0
    format: int = FMT_RGB888
    valid: int = 0
    pose_x: float = 0.0
    pose_y: float = 0.0
    pose_yaw: float = 0.0
    bytes: int = 0
    mode: int = 0
    quality: int = 0


@dataclass
class CamConfig:
    req_seq: int = 0
    width: int = 0
    height: int = 0
    mode: int = MODE_COLOR
    quality: int = 80
    fps: int = 0
    applied_seq: int = 0
    applied_width: int = 0
    applied_height: int = 0
    applied_mode: int = MODE_COLOR
    applied_quality: int = 80
    applied_fps: int = 0


@dataclass
class Frame:
    meta: FrameMeta
    pixels: bytes


@dataclass
class ImuSample:
    epoch: int = 0
    valid: int = 0
    ax: float = 0.0
    ay: float = 0.0
    az: float = 0.0
    gx: float = 0.0
    gy: float = 0.0
    gz: float = 0.0
    ts_ns: int = 0


@dataclass
class InputState:
    seq: int = 0
    servo_deg: float = 0.0
    left_mps: float = 0.0
    right_mps: float = 0.0


@dataclass
class CamState:
    seq: int = 0
    target_x: float = 0.0
    target_y: float = 0.0
    target_z: float = 0.0
    distance: float = 5.0
    azimuth: float = 0.7853981633974483
    elevation: float = 0.6108652381980153


def initial_cam_state(world) -> CamState:
    """Default free-camera pose framing the whole field."""
    track = world.get("track", {})
    W = float(track.get("width_m", 6.0))
    H = float(track.get("height_m", 4.0))
    hfov = math.radians(60.0)
    vfov = 2 * math.atan(math.tan(hfov / 2) * DEFAULT_FREE_H / DEFAULT_FREE_W)
    dist = max((W / 2) / math.tan(hfov / 2), (H / 2) / math.tan(vfov / 2)) * 1.15
    return CamState(seq=0, target_x=W / 2.0, target_y=H / 2.0, target_z=0.0,
                    distance=dist, azimuth=math.radians(45.0),
                    elevation=math.radians(35.0))


class _FrameSlot:
    """Double-buffered frame slot guarded by an odd/even version seqlock.

    ``kind == "rgb"`` slots carry fixed-size BGRA/RGB payloads; ``kind ==
    "jpeg"`` slots carry variable-length JPEG bytes (fb/user) up to a fixed
    byte capacity with per-frame dimensions bounded by the slot maxima.
    """

    def __init__(self, buf: "StateBuffer", ctrl_off: int, meta_off: Tuple[int, int],
                 pix_off: Tuple[int, int], width: int, height: int, bpp: int,
                 kind: str = "rgb", capacity: Optional[int] = None):
        self.buf = buf
        self.ctrl_off = ctrl_off
        self.meta_off = meta_off
        self.pix_off = pix_off
        self.width = width
        self.height = height
        self.bpp = bpp
        self.kind = kind
        self.capacity = int(capacity) if capacity is not None else width * height * bpp

    def _read_meta(self, off: int) -> FrameMeta:
        b = self.buf
        return FrameMeta(
            epoch=b._u64(off + E_EPOCH), seq=b._u64(off + E_SEQ),
            capture_ns=b._u64(off + E_CAPTURE_NS),
            width=b._u32(off + E_WIDTH), height=b._u32(off + E_HEIGHT),
            format=b._u32(off + E_FORMAT), valid=b._u32(off + E_VALID),
            pose_x=b._f32(off + E_POSE_X), pose_y=b._f32(off + E_POSE_Y),
            pose_yaw=b._f32(off + E_POSE_YAW), bytes=b._u32(off + E_BYTES),
            mode=b._u8(off + E_MODE), quality=b._u8(off + E_QUALITY),
        )

    def _write_meta(self, off: int, m: FrameMeta) -> None:
        b = self.buf
        b._w_u64(off + E_EPOCH, m.epoch)
        b._w_u64(off + E_SEQ, m.seq)
        b._w_u64(off + E_CAPTURE_NS, m.capture_ns)
        b._w_u32(off + E_WIDTH, m.width)
        b._w_u32(off + E_HEIGHT, m.height)
        b._w_u32(off + E_FORMAT, m.format)
        b._w_u32(off + E_VALID, m.valid)
        b._w_f32(off + E_POSE_X, m.pose_x)
        b._w_f32(off + E_POSE_Y, m.pose_y)
        b._w_f32(off + E_POSE_YAW, m.pose_yaw)
        b._w_u32(off + E_BYTES, m.bytes)
        b._w_u8(off + E_MODE, m.mode)
        b._w_u8(off + E_QUALITY, m.quality)

    def read(self, max_retries: int = 200) -> Frame:
        b = self.buf
        for _ in range(max_retries):
            v1 = b._u64(self.ctrl_off + S_VERSION)
            if v1 & 1:
                time.sleep(0)
                continue
            idx = b._u32(self.ctrl_off + S_ACTIVE) & 1
            meta = self._read_meta(self.meta_off[idx])
            if meta.bytes > self.capacity:
                continue
            if meta.bytes:
                start = self.pix_off[idx]
                pixels = bytes(b.mm[start:start + meta.bytes])
            else:
                pixels = b""
            v2 = b._u64(self.ctrl_off + S_VERSION)
            if v1 == v2 and not (v2 & 1):
                return Frame(meta=meta, pixels=pixels)
            time.sleep(0)
        raise StateBufferBusy("frame slot kept changing while reading")

    def write(self, meta: FrameMeta, pixels: bytes = b"") -> None:
        b = self.buf
        if self.kind == "jpeg":
            if meta.width == 0:
                meta.width = self.width
            if meta.height == 0:
                meta.height = self.height
            if meta.width > self.width or meta.height > self.height:
                raise StateBufferError("frame dimensions exceed JPEG slot maximum")
            if len(pixels) > self.capacity:
                raise StateBufferError("frame pixels exceed slot capacity")
            if meta.valid:
                if not pixels or meta.width <= 0 or meta.height <= 0:
                    raise StateBufferError("valid JPEG frame must carry payload")
                if meta.format != FMT_JPEG:
                    raise StateBufferError("JPEG slot requires format=FMT_JPEG")
            meta.bytes = len(pixels)
        else:
            if meta.width == 0:
                meta.width = self.width
            if meta.height == 0:
                meta.height = self.height
            if meta.width != self.width or meta.height != self.height:
                raise StateBufferError("frame dimensions do not match slot layout")
            if len(pixels) > self.capacity:
                raise StateBufferError("frame pixels exceed slot capacity")
            if meta.valid and len(pixels) != self.capacity:
                raise StateBufferError("valid frame must carry full payload")
            meta.bytes = len(pixels)
        v = b._u64(self.ctrl_off + S_VERSION)
        if v & 1:
            v += 1
        b._w_u64(self.ctrl_off + S_VERSION, v + 1)  # odd = writing
        idx = 1 - (b._u32(self.ctrl_off + S_ACTIVE) & 1)
        self._write_meta(self.meta_off[idx], meta)
        if pixels:
            start = self.pix_off[idx]
            b.mm[start:start + len(pixels)] = pixels
        b._w_u32(self.ctrl_off + S_ACTIVE, idx)
        b._w_u64(self.ctrl_off + S_VERSION, v + 2)  # even = published

    def invalidate(self, epoch: int, seq: int = 0) -> None:
        self.write(FrameMeta(epoch=epoch, seq=seq, width=self.width,
                             height=self.height, valid=0, bytes=0), b"")

    def version(self) -> int:
        return self.buf._u64(self.ctrl_off + S_VERSION)

    def active(self) -> int:
        return self.buf._u32(self.ctrl_off + S_ACTIVE) & 1


_U64_HEADER_FIELDS = {
    H_TOTAL_SIZE, H_CONTROL_OFF, H_INPUT_OFF, H_CAM_OFF, H_IMU_OFF, H_CAMCFG_OFF,
    H_RAW_SLOT_OFF, H_RAW_META0, H_RAW_META1, H_RAW_PIX0, H_RAW_PIX1,
    H_PROC_SLOT_OFF, H_PROC_META0, H_PROC_META1, H_PROC_PIX0, H_PROC_PIX1,
    H_FREE_SLOT_OFF, H_FREE_META0, H_FREE_META1, H_FREE_PIX0, H_FREE_PIX1,
    H_FB_SLOT_OFF, H_FB_META0, H_FB_META1, H_FB_PIX0, H_FB_PIX1,
    H_USER_SLOT_OFF, H_USER_META0, H_USER_META1, H_USER_PIX0, H_USER_PIX1,
}


class StateBuffer:
    def __init__(self, fd: int, mm: mmap.mmap, layout: StateLayout):
        self.fd = fd
        self.mm = mm
        self.layout = layout
        self.raw = _FrameSlot(self, layout.raw_slot_off, layout.raw_meta_off,
                              layout.raw_pixels_off, layout.raw_w, layout.raw_h, 4)
        self.processed = _FrameSlot(self, layout.proc_slot_off, layout.proc_meta_off,
                                    layout.proc_pixels_off, layout.proc_w, layout.proc_h, 3)
        self.free = _FrameSlot(self, layout.free_slot_off, layout.free_meta_off,
                               layout.free_pixels_off, layout.free_w, layout.free_h, 3)
        self.fb = _FrameSlot(self, layout.fb_slot_off, layout.fb_meta_off,
                             layout.fb_pixels_off, layout.raw_w, layout.raw_h, 1,
                             kind="jpeg", capacity=FB_CAPACITY)
        self.user = _FrameSlot(self, layout.user_slot_off, layout.user_meta_off,
                               layout.user_pixels_off, layout.raw_w, layout.raw_h, 1,
                               kind="jpeg", capacity=USER_CAPACITY)

    def _u64(self, off: int) -> int:
        return struct.unpack_from("<Q", self.mm, off)[0]

    def _u32(self, off: int) -> int:
        return struct.unpack_from("<I", self.mm, off)[0]

    def _u16(self, off: int) -> int:
        return struct.unpack_from("<H", self.mm, off)[0]

    def _f32(self, off: int) -> float:
        return struct.unpack_from("<f", self.mm, off)[0]

    def _f64(self, off: int) -> float:
        return struct.unpack_from("<d", self.mm, off)[0]

    def _u8(self, off: int) -> int:
        return self.mm[off]

    def _w_u64(self, off: int, v: int) -> None:
        struct.pack_into("<Q", self.mm, off, int(v) & 0xFFFFFFFFFFFFFFFF)

    def _w_u32(self, off: int, v: int) -> None:
        struct.pack_into("<I", self.mm, off, int(v) & 0xFFFFFFFF)

    def _w_u16(self, off: int, v: int) -> None:
        struct.pack_into("<H", self.mm, off, int(v) & 0xFFFF)

    def _w_f32(self, off: int, v: float) -> None:
        struct.pack_into("<f", self.mm, off, float(v))

    def _w_f64(self, off: int, v: float) -> None:
        struct.pack_into("<d", self.mm, off, float(v))

    def _w_u8(self, off: int, v: int) -> None:
        self.mm[off] = int(v) & 0xFF

    @classmethod
    def create(cls, path: str, raw_w: int = DEFAULT_RAW_W, raw_h: int = DEFAULT_RAW_H,
               proc_w: Optional[int] = None, proc_h: Optional[int] = None,
               free_w: int = DEFAULT_FREE_W, free_h: int = DEFAULT_FREE_H) -> "StateBuffer":
        layout = compute_layout(raw_w, raw_h, proc_w, proc_h, free_w, free_h)
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o644)
        os.ftruncate(fd, layout.total_size)
        mm = mmap.mmap(fd, layout.total_size, prot=mmap.PROT_READ | mmap.PROT_WRITE)
        buf = cls(fd, mm, layout)
        buf._write_header(layout)
        buf.set_sim_state(SIM_RUNNING)
        buf.set_desired_paused(0)
        buf.set_reset_epoch(0)
        buf.set_ready(car=False, freecam=False, worker=False)
        buf.set_worker_heartbeat(0)
        buf.set_stop_flag(0)
        buf.set_sim_counters(0, 0)
        buf.write_input(0.0, 0.0, 0.0)
        buf.write_cam(CamState())
        buf.raw.invalidate(0)
        buf.processed.invalidate(0)
        buf.free.invalidate(0)
        buf.fb.invalidate(0)
        buf.user.invalidate(0)
        dn_w, dn_h, dn_mode, dn_q, dn_fps = default_cam_config(raw_w, raw_h)
        buf.write_cam_config_request(dn_w, dn_h, dn_mode, dn_q, dn_fps)
        buf.write_cam_config_applied(0, dn_w, dn_h, dn_mode, dn_q, dn_fps)
        buf.write_imu(0, 0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0)
        return buf

    def _write_header(self, layout: StateLayout) -> None:
        self.mm[H_MAGIC:H_MAGIC + 8] = MAGIC
        self._w_u32(H_VERSION, VERSION)
        self._w_u32(H_HEADER_SIZE, HEADER_SIZE)
        self._w_u64(H_TOTAL_SIZE, layout.total_size)
        for off, val in layout.as_header_items().items():
            if off in _U64_HEADER_FIELDS:
                self._w_u64(off, val)
            else:
                self._w_u32(off, val)

    @classmethod
    def open(cls, path: str, writable: bool = True) -> "StateBuffer":
        fd = os.open(path, os.O_RDWR if writable else os.O_RDONLY)
        try:
            st = os.fstat(fd)
            if st.st_size < HEADER_SIZE:
                raise StateBufferError("state buffer too small")
            head = os.pread(fd, HEADER_SIZE, 0)
            if head[:8] != MAGIC:
                raise StateBufferError("bad state buffer magic")
            version = struct.unpack_from("<I", head, H_VERSION)[0]
            if version != VERSION:
                raise StateBufferError(f"unsupported state buffer version {version}")
            header_size = struct.unpack_from("<I", head, H_HEADER_SIZE)[0]
            if header_size != HEADER_SIZE:
                raise StateBufferError("bad header size")
            raw_w, raw_h, proc_w, proc_h, free_w, free_h = struct.unpack_from("<IIIIII", head, H_RAW_W)
            layout = compute_layout(raw_w, raw_h, proc_w, proc_h, free_w, free_h)
            total = struct.unpack_from("<Q", head, H_TOTAL_SIZE)[0]
            if total != layout.total_size or st.st_size != total:
                raise StateBufferError("state buffer size mismatch")
            for off, val in layout.as_header_items().items():
                if off in _U64_HEADER_FIELDS:
                    got = struct.unpack_from("<Q", head, off)[0]
                else:
                    got = struct.unpack_from("<I", head, off)[0]
                if got != val:
                    raise StateBufferError(f"state buffer offset table mismatch at {off}")
            mm = mmap.mmap(fd, total, prot=mmap.PROT_READ | (mmap.PROT_WRITE if writable else 0))
            return cls(fd, mm, layout)
        except Exception:
            os.close(fd)
            raise

    def close(self) -> None:
        try:
            self.mm.close()
        finally:
            os.close(self.fd)

    def __enter__(self) -> "StateBuffer":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def reset_epoch(self) -> int:
        return self._u64(CONTROL_OFF + C_RESET_EPOCH)

    def set_reset_epoch(self, v: int) -> None:
        self._w_u64(CONTROL_OFF + C_RESET_EPOCH, v)

    def bump_reset_epoch(self) -> int:
        v = self.reset_epoch() + 1
        self._w_u64(CONTROL_OFF + C_RESET_EPOCH, v)
        return v

    def desired_paused(self) -> int:
        return self._u8(CONTROL_OFF + C_DESIRED_PAUSED)

    def set_desired_paused(self, v: int) -> None:
        self._w_u8(CONTROL_OFF + C_DESIRED_PAUSED, 1 if v else 0)

    def sim_state(self) -> int:
        return self._u8(CONTROL_OFF + C_SIM_STATE)

    def set_sim_state(self, v: int) -> None:
        self._w_u8(CONTROL_OFF + C_SIM_STATE, v)

    def set_ready(self, car: Optional[bool] = None, freecam: Optional[bool] = None,
                  worker: Optional[bool] = None) -> None:
        if car is not None:
            self._w_u8(CONTROL_OFF + C_CAR_READY, 1 if car else 0)
        if freecam is not None:
            self._w_u8(CONTROL_OFF + C_FREECAM_READY, 1 if freecam else 0)
        if worker is not None:
            self._w_u8(CONTROL_OFF + C_WORKER_READY, 1 if worker else 0)

    def ready(self) -> Tuple[int, int, int]:
        return (self._u8(CONTROL_OFF + C_CAR_READY),
                self._u8(CONTROL_OFF + C_FREECAM_READY),
                self._u8(CONTROL_OFF + C_WORKER_READY))

    def all_ready(self) -> bool:
        return self.ready() == (1, 1, 1)

    def set_worker_heartbeat(self, wall_ns: int) -> None:
        self._w_u64(CONTROL_OFF + C_HEARTBEAT_NS, wall_ns)

    def worker_heartbeat(self) -> int:
        return self._u64(CONTROL_OFF + C_HEARTBEAT_NS)

    def set_stop_flag(self, v: int) -> None:
        self._w_u64(CONTROL_OFF + C_STOP_FLAG, 1 if v else 0)

    def stop_flag(self) -> int:
        return self._u64(CONTROL_OFF + C_STOP_FLAG)

    def set_sim_counters(self, step_ctr: int, sim_time_ns: int) -> None:
        self._w_u64(CONTROL_OFF + C_SIM_STEP_CTR, step_ctr)
        self._w_u64(CONTROL_OFF + C_SIM_TIME_NS, sim_time_ns)

    def sim_counters(self) -> Tuple[int, int]:
        return (self._u64(CONTROL_OFF + C_SIM_STEP_CTR),
                self._u64(CONTROL_OFF + C_SIM_TIME_NS))

    def request_reset(self) -> int:
        """Portal-owned reset sequence: clear input slot, then bump reset_epoch."""
        self.write_input(0.0, 0.0, 0.0)
        return self.bump_reset_epoch()

    def read_input(self, max_retries: int = 200) -> InputState:
        base = INPUT_OFF
        for _ in range(max_retries):
            s1 = self._u64(base + I_SEQ)
            if s1 & 1:
                time.sleep(0)
                continue
            servo = self._f32(base + I_SERVO)
            left = self._f32(base + I_LEFT)
            right = self._f32(base + I_RIGHT)
            s2 = self._u64(base + I_SEQ)
            if s1 == s2 and not (s2 & 1):
                return InputState(seq=s1, servo_deg=servo, left_mps=left, right_mps=right)
            time.sleep(0)
        raise StateBufferBusy("input slot kept changing while reading")

    def write_input(self, servo_deg: float, left_mps: float, right_mps: float) -> int:
        base = INPUT_OFF
        s = self._u64(base + I_SEQ)
        if s & 1:
            s += 1
        self._w_u64(base + I_SEQ, s + 1)
        self._w_f32(base + I_SERVO, servo_deg)
        self._w_f32(base + I_LEFT, left_mps)
        self._w_f32(base + I_RIGHT, right_mps)
        self._w_u64(base + I_SEQ, s + 2)
        return s + 2

    def read_cam(self, max_retries: int = 200) -> CamState:
        base = CAM_OFF
        for _ in range(max_retries):
            s1 = self._u64(base + K_SEQ)
            if s1 & 1:
                time.sleep(0)
                continue
            st = CamState(
                seq=s1,
                target_x=self._f64(base + K_TX),
                target_y=self._f64(base + K_TY),
                target_z=self._f64(base + K_TZ),
                distance=self._f64(base + K_DIST),
                azimuth=self._f64(base + K_AZ),
                elevation=self._f64(base + K_EL),
            )
            s2 = self._u64(base + K_SEQ)
            if s1 == s2 and not (s2 & 1):
                return st
            time.sleep(0)
        raise StateBufferBusy("camera state kept changing while reading")

    def write_cam(self, state: CamState) -> int:
        base = CAM_OFF
        s = self._u64(base + K_SEQ)
        if s & 1:
            s += 1
        self._w_u64(base + K_SEQ, s + 1)
        self._w_f64(base + K_TX, state.target_x)
        self._w_f64(base + K_TY, state.target_y)
        self._w_f64(base + K_TZ, state.target_z)
        self._w_f64(base + K_DIST, state.distance)
        self._w_f64(base + K_AZ, state.azimuth)
        self._w_f64(base + K_EL, state.elevation)
        self._w_u64(base + K_SEQ, s + 2)
        return s + 2

    def read_cam_config_request(self, max_retries: int = 200) -> CamConfig:
        base = CAMCFG_OFF
        for _ in range(max_retries):
            v1 = self._u64(base + Q_REQ_VER)
            if v1 & 1:
                time.sleep(0)
                continue
            cfg = CamConfig(
                req_seq=self._u64(base + Q_REQ_SEQ),
                width=self._u16(base + Q_REQ_W),
                height=self._u16(base + Q_REQ_H),
                mode=self._u8(base + Q_REQ_MODE),
                quality=self._u8(base + Q_REQ_QUALITY),
                fps=self._u16(base + Q_REQ_FPS),
            )
            v2 = self._u64(base + Q_REQ_VER)
            if v1 == v2 and not (v2 & 1):
                return cfg
            time.sleep(0)
        raise StateBufferBusy("camera config kept changing while reading")

    def write_cam_config_request(self, width: int, height: int, mode: int,
                                 quality: int, fps: int = 0) -> int:
        base = CAMCFG_OFF
        old_seq = self._u64(base + Q_REQ_SEQ)
        seq = old_seq + 1
        v = self._u64(base + Q_REQ_VER)
        if v & 1:
            v += 1
        self._w_u64(base + Q_REQ_VER, v + 1)
        self._w_u64(base + Q_REQ_SEQ, seq)
        self._w_u16(base + Q_REQ_W, width)
        self._w_u16(base + Q_REQ_H, height)
        self._w_u8(base + Q_REQ_MODE, mode)
        self._w_u8(base + Q_REQ_QUALITY, quality)
        self._w_u16(base + Q_REQ_FPS, fps)
        self._w_u64(base + Q_REQ_VER, v + 2)
        return seq

    def read_cam_config_applied(self, max_retries: int = 200
                                ) -> Tuple[int, int, int, int, int, int]:
        base = CAMCFG_OFF
        for _ in range(max_retries):
            v1 = self._u64(base + Q_APP_VER)
            if v1 & 1:
                time.sleep(0)
                continue
            vals = (
                self._u64(base + Q_APP_SEQ),
                self._u16(base + Q_APP_W),
                self._u16(base + Q_APP_H),
                self._u8(base + Q_APP_MODE),
                self._u8(base + Q_APP_QUALITY),
                self._u16(base + Q_APP_FPS),
            )
            v2 = self._u64(base + Q_APP_VER)
            if v1 == v2 and not (v2 & 1):
                return vals
            time.sleep(0)
        raise StateBufferBusy("applied camera config kept changing while reading")

    def write_cam_config_applied(self, seq: int, width: int, height: int,
                                 mode: int, quality: int, fps: int = 0) -> None:
        base = CAMCFG_OFF
        v = self._u64(base + Q_APP_VER)
        if v & 1:
            v += 1
        self._w_u64(base + Q_APP_VER, v + 1)
        self._w_u64(base + Q_APP_SEQ, seq)
        self._w_u16(base + Q_APP_W, width)
        self._w_u16(base + Q_APP_H, height)
        self._w_u8(base + Q_APP_MODE, mode)
        self._w_u8(base + Q_APP_QUALITY, quality)
        self._w_u16(base + Q_APP_FPS, fps)
        self._w_u64(base + Q_APP_VER, v + 2)

    def read_cam_config(self) -> CamConfig:
        req = self.read_cam_config_request()
        aseq, aw, ah, amode, aq, afps = self.read_cam_config_applied()
        req.applied_seq = aseq
        req.applied_width = aw
        req.applied_height = ah
        req.applied_mode = amode
        req.applied_quality = aq
        req.applied_fps = afps
        return req

    def read_imu(self, max_retries: int = 200) -> ImuSample:
        base = IMU_OFF
        for _ in range(max_retries):
            v1 = self._u64(base + M_VERSION)
            if v1 & 1:
                time.sleep(0)
                continue
            sample = ImuSample(
                epoch=self._u64(base + M_EPOCH),
                valid=self._u32(base + M_VALID),
                ax=self._f32(base + M_AX), ay=self._f32(base + M_AY), az=self._f32(base + M_AZ),
                gx=self._f32(base + M_GX), gy=self._f32(base + M_GY), gz=self._f32(base + M_GZ),
                ts_ns=self._u64(base + M_TS),
            )
            v2 = self._u64(base + M_VERSION)
            if v1 == v2 and not (v2 & 1):
                return sample
            time.sleep(0)
        raise StateBufferBusy("imu slot kept changing while reading")

    def write_imu(self, epoch: int, valid: int, accel: Tuple[float, float, float],
                  gyro: Tuple[float, float, float], ts_ns: int) -> int:
        base = IMU_OFF
        v = self._u64(base + M_VERSION)
        if v & 1:
            v += 1
        self._w_u64(base + M_VERSION, v + 1)
        self._w_u64(base + M_EPOCH, epoch)
        self._w_u32(base + M_VALID, 1 if valid else 0)
        self._w_f32(base + M_AX, accel[0])
        self._w_f32(base + M_AY, accel[1])
        self._w_f32(base + M_AZ, accel[2])
        self._w_f32(base + M_GX, gyro[0])
        self._w_f32(base + M_GY, gyro[1])
        self._w_f32(base + M_GZ, gyro[2])
        self._w_u64(base + M_TS, ts_ns)
        self._w_u64(base + M_VERSION, v + 2)
        return v + 2

    def invalidate_imu(self, epoch: int) -> int:
        return self.write_imu(epoch, 0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0)
