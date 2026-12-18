from __future__ import annotations

import ctypes
import os
import time
from pathlib import Path
from typing import Optional, Tuple

from . import errors

SIM_API_OK = 0
SIM_API_ERR_BAD_TOKEN = -1001
SIM_API_ERR_BAD_VERSION = -1002
SIM_API_ERR_NOT_READY = -1003
SIM_API_ERR_BUSY = -1004
SIM_API_ERR_NO_FRAME = -1005
SIM_API_ERR_BAD_LEN = -1006
SIM_API_ERR_BAD_STATE = -1007
SIM_API_ERR_UNKNOWN_TYPE = -1008
SIM_API_ERR_BAD_CONFIG = -1009
SIM_API_ERR_BAD_IMAGE = -1010
SIM_API_ERR_INVALID_PARAM = -2001
SIM_API_ERR_NULL_PTR = -2002
SIM_API_ERR_NO_MEMORY = -2003
SIM_API_ERR_TIMEOUT = -2004
SIM_API_ERR_IO = -2005
SIM_API_ERR_CONNECT = -2006
SIM_API_ERR_BROKEN = -2007
SIM_API_ERR_BUFFER_SMALL = -2008
SIM_API_ERR_NOT_CONNECTED = -2009
SIM_API_ERR_FRAME = -2010
SIM_API_ERR_IMU = -2011


class SimApiFbMeta(ctypes.Structure):
    _fields_ = [
        ("seq", ctypes.c_uint32),
        ("width", ctypes.c_uint16),
        ("height", ctypes.c_uint16),
        ("format", ctypes.c_uint8),
        ("mode", ctypes.c_uint8),
        ("quality", ctypes.c_uint8),
        ("rsv", ctypes.c_uint8),
        ("capture_ns", ctypes.c_uint64),
        ("bytes", ctypes.c_uint32),
    ]


class SimApiImu(ctypes.Structure):
    _fields_ = [
        ("ax", ctypes.c_float),
        ("ay", ctypes.c_float),
        ("az", ctypes.c_float),
        ("gx", ctypes.c_float),
        ("gy", ctypes.c_float),
        ("gz", ctypes.c_float),
        ("ts_ns", ctypes.c_uint64),
    ]


class SimApiCamConfig(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_uint16),
        ("height", ctypes.c_uint16),
        ("mode", ctypes.c_uint8),
        ("quality", ctypes.c_uint8),
    ]


class SimApiTelemetry(ctypes.Structure):
    _fields_ = [
        ("seq", ctypes.c_uint32),
        ("step_ctr", ctypes.c_uint32),
        ("sim_time_ns", ctypes.c_uint64),
        ("capture_ns", ctypes.c_uint64),
        ("pose_x", ctypes.c_float),
        ("pose_y", ctypes.c_float),
        ("pose_yaw", ctypes.c_float),
        ("reserved", ctypes.c_uint32),
    ]


_LIB = None


def _lib_path() -> Path:
    env = os.environ.get("SIM_API_LIB")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[1] / "sim_api" / "build" / "libsim_api.so"


def get_lib():
    global _LIB
    if _LIB is not None:
        return _LIB
    path = _lib_path()
    if not path.is_file():
        raise RuntimeError(
            f"sim_api library not found: {path}; run `make -C user/api/sim_api`")
    lib = ctypes.CDLL(str(path))
    lib.sim_api_open.argtypes = [
        ctypes.c_char_p, ctypes.c_char_p,
        ctypes.c_int32, ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.sim_api_open.restype = ctypes.c_int32
    lib.sim_api_close.argtypes = [ctypes.c_void_p]
    lib.sim_api_close.restype = ctypes.c_int32
    lib.sim_api_set_motorspeed.argtypes = [
        ctypes.c_void_p, ctypes.c_float, ctypes.c_float,
    ]
    lib.sim_api_set_motorspeed.restype = ctypes.c_int32
    lib.sim_api_set_servo.argtypes = [ctypes.c_void_p, ctypes.c_float]
    lib.sim_api_set_servo.restype = ctypes.c_int32
    lib.sim_api_cam_init.argtypes = [
        ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16,
        ctypes.c_uint8, ctypes.c_uint8, ctypes.POINTER(SimApiCamConfig),
    ]
    lib.sim_api_cam_init.restype = ctypes.c_int32
    lib.sim_api_get_fb.argtypes = [
        ctypes.c_void_p, ctypes.c_int32,
        ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint8, ctypes.c_uint8,
        ctypes.POINTER(ctypes.c_uint8), ctypes.c_uint32,
        ctypes.POINTER(SimApiFbMeta), ctypes.POINTER(ctypes.c_uint32),
    ]
    lib.sim_api_get_fb.restype = ctypes.c_int32
    lib.sim_api_get_imu.argtypes = [ctypes.c_void_p, ctypes.POINTER(SimApiImu)]
    lib.sim_api_get_imu.restype = ctypes.c_int32
    lib.sim_api_get_telemetry.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(SimApiTelemetry),
    ]
    lib.sim_api_get_telemetry.restype = ctypes.c_int32
    lib.sim_api_send_processed.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_uint32,
        ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint8, ctypes.c_uint8,
        ctypes.c_uint32, ctypes.c_uint64,
    ]
    lib.sim_api_send_processed.restype = ctypes.c_int32
    _LIB = lib
    return lib


def map_sim_error(rc: int) -> int:
    table = {
        SIM_API_OK: errors.ERR_OK,
        SIM_API_ERR_BAD_TOKEN: errors.ERR_INVALID_PARAM,
        SIM_API_ERR_BAD_VERSION: errors.ERR_INVALID_PARAM,
        SIM_API_ERR_NOT_READY: errors.ERR_INVALID_STATE,
        SIM_API_ERR_BUSY: errors.ERR_BUSY,
        SIM_API_ERR_NO_FRAME: errors.ERR_QUEUE_EMPTY,
        SIM_API_ERR_BAD_LEN: errors.ERR_LENGTH_ERROR,
        SIM_API_ERR_BAD_STATE: errors.ERR_INVALID_STATE,
        SIM_API_ERR_UNKNOWN_TYPE: errors.ERR_NOT_SUPPORTED,
        SIM_API_ERR_BAD_CONFIG: errors.ERR_INVALID_PARAM,
        SIM_API_ERR_BAD_IMAGE: errors.ERR_FRAME_ERROR,
        SIM_API_ERR_INVALID_PARAM: errors.ERR_INVALID_PARAM,
        SIM_API_ERR_NULL_PTR: errors.ERR_NULL_PTR,
        SIM_API_ERR_NO_MEMORY: errors.ERR_NO_RESOURCE,
        SIM_API_ERR_TIMEOUT: errors.ERR_TIMEOUT,
        SIM_API_ERR_IO: errors.ERR_IO,
        SIM_API_ERR_CONNECT: errors.ERR_COMM_FAULT,
        SIM_API_ERR_BROKEN: errors.ERR_COMM_FAULT,
        SIM_API_ERR_BUFFER_SMALL: errors.ERR_OUT_OF_RANGE,
        SIM_API_ERR_NOT_CONNECTED: errors.ERR_INVALID_STATE,
        SIM_API_ERR_FRAME: errors.ERR_FRAME_ERROR,
        SIM_API_ERR_IMU: errors.ERR_IMU_FAULT,
    }
    return table.get(int(rc), errors.ERR_FAILED)


def sim_open(socket_path: str = "", session: str = "",
             timeout_s: float = 2.0) -> Tuple[int, ctypes.c_void_p]:
    ctx = ctypes.c_void_p()
    lib = get_lib()
    sock = socket_path or os.environ.get("FOGSIM_API_SOCK", "")
    sess = session or os.environ.get("FOGSIM_SESSION", "")
    rc = lib.sim_api_open(
        sock.encode("utf-8"), sess.encode("utf-8"),
        ctypes.c_int32(int(round(timeout_s))), ctypes.byref(ctx))
    return int(rc), ctx


def sim_close(ctx) -> int:
    if not ctx:
        return SIM_API_ERR_NULL_PTR
    lib = get_lib()
    return int(lib.sim_api_close(ctx))


def sim_set_servo(ctx, servo_deg: float) -> int:
    return int(get_lib().sim_api_set_servo(ctx, float(servo_deg)))


def sim_set_motorspeed(ctx, left_mps: float, right_mps: float) -> int:
    return int(get_lib().sim_api_set_motorspeed(ctx, float(left_mps), float(right_mps)))


def sim_cam_init(ctx, width: int, height: int, mode: int, quality: int):
    cfg = SimApiCamConfig()
    rc = int(get_lib().sim_api_cam_init(
        ctx, ctypes.c_uint16(width), ctypes.c_uint16(height),
        ctypes.c_uint8(mode), ctypes.c_uint8(quality), ctypes.byref(cfg)))
    return rc, cfg


def sim_get_fb(ctx, use_cam_cfg: bool, width: int, height: int,
               mode: int, quality: int,
               buf: bytearray, cap: int) -> Tuple[int, SimApiFbMeta]:
    meta = SimApiFbMeta()
    out_len = ctypes.c_uint32(0)
    arr_type = ctypes.c_uint8 * int(cap)
    arr = arr_type.from_buffer(buf)
    rc = int(get_lib().sim_api_get_fb(
        ctx, 1 if use_cam_cfg else 0,
        ctypes.c_uint16(width), ctypes.c_uint16(height),
        ctypes.c_uint8(mode), ctypes.c_uint8(quality),
        ctypes.cast(arr, ctypes.POINTER(ctypes.c_uint8)), ctypes.c_uint32(cap),
        ctypes.byref(meta), ctypes.byref(out_len)))
    return rc, meta


def sim_get_imu(ctx) -> Tuple[int, SimApiImu]:
    sample = SimApiImu()
    rc = int(get_lib().sim_api_get_imu(ctx, ctypes.byref(sample)))
    return rc, sample


def sim_get_telemetry(ctx) -> Tuple[int, SimApiTelemetry]:
    sample = SimApiTelemetry()
    rc = int(get_lib().sim_api_get_telemetry(ctx, ctypes.byref(sample)))
    return rc, sample


def sim_send_processed(ctx, jpeg: bytes, width: int, height: int,
                       mode: int, quality: int, seq: int, capture_ns: int) -> int:
    if not jpeg:
        ptr = ctypes.POINTER(ctypes.c_uint8)()
        return int(get_lib().sim_api_send_processed(
            ctx, ptr, ctypes.c_uint32(0), ctypes.c_uint16(width), ctypes.c_uint16(height),
            ctypes.c_uint8(mode), ctypes.c_uint8(quality), ctypes.c_uint32(seq),
            ctypes.c_uint64(capture_ns)))
    arr = (ctypes.c_uint8 * len(jpeg)).from_buffer_copy(jpeg)
    rc = int(get_lib().sim_api_send_processed(
        ctx, ctypes.cast(arr, ctypes.POINTER(ctypes.c_uint8)), ctypes.c_uint32(len(jpeg)),
        ctypes.c_uint16(width), ctypes.c_uint16(height),
        ctypes.c_uint8(mode), ctypes.c_uint8(quality), ctypes.c_uint32(seq),
        ctypes.c_uint64(capture_ns)))
    return rc

from .sim_handles import (
    CApiMotorParam, CApiMotorRuntime, CApiMotorHandle,
    CApiServoParam, CApiServoRuntime, CApiServoHandle,
    CApiImuParam, CApiImuRuntime, CApiImuHandle,
    CApiFbParam, CApiFbRuntime, CApiFbHandle,
    CApiProcessedParam, CApiProcessedRuntime, CApiProcessedHandle,
    CApiTelemetryParam, CApiTelemetryRuntime, CApiTelemetryHandle,
)


def _ctx_value(runtime):
    ctx = getattr(runtime, "sim_ctx", None)
    if ctx is None or ctx == 0:
        return None
    return ctx


def _make_ctx(param, runtime, handle):
    if handle is None:
        return None, errors.ERR_HANDLE_NULL
    if param is None or runtime is None:
        return None, errors.ERR_NULL_PTR
    cfg = getattr(param, "config", None)
    if cfg is None:
        return None, errors.ERR_INVALID_PARAM
    rc, ctx = sim_open(cfg.socket_path, cfg.session, cfg.timeout_s)
    if rc != SIM_API_OK:
        return None, map_sim_error(rc)
    return ctx, errors.ERR_OK


def c_api_motor_init(param: CApiMotorParam, runtime: CApiMotorRuntime,
                     handle: CApiMotorHandle) -> int:
    ctx, err = _make_ctx(param, runtime, handle)
    if err != errors.ERR_OK:
        return err
    runtime.left_mps = 0.0
    runtime.right_mps = 0.0
    runtime.updated_ns = 0
    runtime.sim_ctx = ctx
    handle.object_param = param
    handle.object_runtime = runtime
    return errors.ERR_OK


def c_api_servo_init(param: CApiServoParam, runtime: CApiServoRuntime,
                     handle: CApiServoHandle) -> int:
    ctx, err = _make_ctx(param, runtime, handle)
    if err != errors.ERR_OK:
        return err
    runtime.angle_deg = 0.0
    runtime.updated_ns = 0
    runtime.sim_ctx = ctx
    handle.object_param = param
    handle.object_runtime = runtime
    return errors.ERR_OK


def c_api_imu_init(param: CApiImuParam, runtime: CApiImuRuntime,
                   handle: CApiImuHandle) -> int:
    ctx, err = _make_ctx(param, runtime, handle)
    if err != errors.ERR_OK:
        return err
    runtime.ax = runtime.ay = runtime.az = 0.0
    runtime.gx = runtime.gy = runtime.gz = 0.0
    runtime.ts_ns = 0
    runtime.seq = 0
    runtime.sim_ctx = ctx
    handle.object_param = param
    handle.object_runtime = runtime
    return errors.ERR_OK


def c_api_fb_init(param: CApiFbParam, runtime: CApiFbRuntime,
                  handle: CApiFbHandle) -> int:
    ctx, err = _make_ctx(param, runtime, handle)
    if err != errors.ERR_OK:
        return err
    if runtime.buf is None:
        size = runtime.cap if runtime.cap > 0 else 2 * 1024 * 1024
        runtime.buf = bytearray(size)
    if runtime.cap <= 0 or runtime.cap > len(runtime.buf):
        runtime.cap = len(runtime.buf)
    runtime.bytes = 0
    runtime.width = 0
    runtime.height = 0
    runtime.mode = 0
    runtime.quality = 0
    runtime.seq = 0
    runtime.capture_ns = 0
    runtime.sim_ctx = ctx
    handle.object_param = param
    handle.object_runtime = runtime
    return errors.ERR_OK


def c_api_processed_init(param: CApiProcessedParam, runtime: CApiProcessedRuntime,
                         handle: CApiProcessedHandle) -> int:
    ctx, err = _make_ctx(param, runtime, handle)
    if err != errors.ERR_OK:
        return err
    runtime.sim_ctx = ctx
    handle.object_param = param
    handle.object_runtime = runtime
    return errors.ERR_OK


def c_api_telemetry_init(param: CApiTelemetryParam, runtime: CApiTelemetryRuntime,
                         handle: CApiTelemetryHandle) -> int:
    ctx, err = _make_ctx(param, runtime, handle)
    if err != errors.ERR_OK:
        return err
    runtime.seq = 0
    runtime.step_ctr = 0
    runtime.sim_time_ns = 0
    runtime.capture_ns = 0
    runtime.pose_x = 0.0
    runtime.pose_y = 0.0
    runtime.pose_yaw = 0.0
    runtime.reserved = 0
    runtime.sim_ctx = ctx
    handle.object_param = param
    handle.object_runtime = runtime
    return errors.ERR_OK


def _check_handle(handle, prefix):
    if handle is None:
        return None, None, errors.ERR_HANDLE_NULL
    param = handle.object_param
    runtime = handle.object_runtime
    if param is None:
        return param, runtime, errors.ERR_HANDLE_PARAM_NULL
    if runtime is None:
        return param, runtime, errors.ERR_HANDLE_RUNTIME_NULL
    if _ctx_value(runtime) is None:
        return param, runtime, errors.ERR_HANDLE_NOT_BOUND
    return param, runtime, errors.ERR_OK


def c_api_set_motorspeed(handle: CApiMotorHandle) -> int:
    _param, runtime, err = _check_handle(handle, "motor")
    if err != errors.ERR_OK:
        return err
    rc = sim_set_motorspeed(runtime.sim_ctx, runtime.left_mps, runtime.right_mps)
    if rc != SIM_API_OK:
        return map_sim_error(rc)
    runtime.updated_ns = time.monotonic_ns()
    return errors.ERR_OK


def c_api_set_servo(handle: CApiServoHandle) -> int:
    _param, runtime, err = _check_handle(handle, "servo")
    if err != errors.ERR_OK:
        return err
    rc = sim_set_servo(runtime.sim_ctx, runtime.angle_deg)
    if rc != SIM_API_OK:
        return map_sim_error(rc)
    runtime.updated_ns = time.monotonic_ns()
    return errors.ERR_OK


def c_api_get_imu(handle: CApiImuHandle) -> int:
    _param, runtime, err = _check_handle(handle, "imu")
    if err != errors.ERR_OK:
        return err
    rc, sample = sim_get_imu(runtime.sim_ctx)
    if rc != SIM_API_OK:
        return map_sim_error(rc)
    runtime.ax = float(sample.ax)
    runtime.ay = float(sample.ay)
    runtime.az = float(sample.az)
    runtime.gx = float(sample.gx)
    runtime.gy = float(sample.gy)
    runtime.gz = float(sample.gz)
    runtime.ts_ns = int(sample.ts_ns)
    runtime.seq += 1
    return errors.ERR_OK


def c_api_get_fb(handle: CApiFbHandle) -> int:
    param, runtime, err = _check_handle(handle, "fb")
    if err != errors.ERR_OK:
        return err
    if runtime.buf is None:
        size = runtime.cap if runtime.cap > 0 else 2 * 1024 * 1024
        runtime.buf = bytearray(size)
    cap = runtime.cap if runtime.cap > 0 else len(runtime.buf)
    if cap > len(runtime.buf):
        cap = len(runtime.buf)
    runtime.cap = cap
    use_cfg = bool(param.width > 0 and param.height > 0)
    rc, meta = sim_get_fb(
        runtime.sim_ctx, use_cfg, param.width, param.height,
        1 if param.gray else 0, param.quality, runtime.buf, cap)
    if rc != SIM_API_OK:
        return map_sim_error(rc)
    runtime.bytes = int(meta.bytes)
    runtime.width = int(meta.width)
    runtime.height = int(meta.height)
    runtime.mode = int(meta.mode)
    runtime.quality = int(meta.quality)
    runtime.seq = int(meta.seq)
    runtime.capture_ns = int(meta.capture_ns)
    return errors.ERR_OK


def c_api_get_telemetry(handle: CApiTelemetryHandle) -> int:
    _param, runtime, err = _check_handle(handle, "telemetry")
    if err != errors.ERR_OK:
        return err
    rc, sample = sim_get_telemetry(runtime.sim_ctx)
    if rc != SIM_API_OK:
        return map_sim_error(rc)
    runtime.seq = int(sample.seq)
    runtime.step_ctr = int(sample.step_ctr)
    runtime.sim_time_ns = int(sample.sim_time_ns)
    runtime.capture_ns = int(sample.capture_ns)
    runtime.pose_x = float(sample.pose_x)
    runtime.pose_y = float(sample.pose_y)
    runtime.pose_yaw = float(sample.pose_yaw)
    runtime.reserved = int(sample.reserved)
    return errors.ERR_OK


def c_api_send_processed(handle: CApiProcessedHandle) -> int:
    _param, runtime, err = _check_handle(handle, "processed")
    if err != errors.ERR_OK:
        return err
    jpeg = runtime.jpeg
    if jpeg is None:
        return errors.ERR_NULL_PTR
    if not isinstance(jpeg, (bytes, bytearray)):
        return errors.ERR_INVALID_PARAM
    n = runtime.len if runtime.len > 0 else len(jpeg)
    if n > len(jpeg):
        return errors.ERR_INVALID_PARAM
    rc = sim_send_processed(
        runtime.sim_ctx, bytes(jpeg[:n]), runtime.width, runtime.height,
        1 if runtime.gray else 0, runtime.quality, runtime.seq,
        runtime.capture_ns)
    return map_sim_error(rc)
