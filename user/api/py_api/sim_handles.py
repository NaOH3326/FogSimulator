from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class CApiSimConfig:
    socket_path: str = ""
    session: str = ""
    timeout_s: float = 2.0


@dataclass
class CApiMotorParam:
    config: Optional[CApiSimConfig] = None


@dataclass
class CApiMotorRuntime:
    left_mps: float = 0.0
    right_mps: float = 0.0
    updated_ns: int = 0
    sim_ctx: int = 0


@dataclass
class CApiMotorHandle:
    object_param: Optional[CApiMotorParam] = None
    object_runtime: Optional[CApiMotorRuntime] = None


@dataclass
class CApiServoParam:
    config: Optional[CApiSimConfig] = None


@dataclass
class CApiServoRuntime:
    angle_deg: float = 0.0
    updated_ns: int = 0
    sim_ctx: int = 0


@dataclass
class CApiServoHandle:
    object_param: Optional[CApiServoParam] = None
    object_runtime: Optional[CApiServoRuntime] = None


@dataclass
class CApiImuParam:
    config: Optional[CApiSimConfig] = None


@dataclass
class CApiImuRuntime:
    ax: float = 0.0
    ay: float = 0.0
    az: float = 0.0
    gx: float = 0.0
    gy: float = 0.0
    gz: float = 0.0
    ts_ns: int = 0
    seq: int = 0
    sim_ctx: int = 0


@dataclass
class CApiImuHandle:
    object_param: Optional[CApiImuParam] = None
    object_runtime: Optional[CApiImuRuntime] = None


@dataclass
class CApiFbParam:
    config: Optional[CApiSimConfig] = None
    width: int = 0
    height: int = 0
    gray: int = 0
    quality: int = 80


@dataclass
class CApiFbRuntime:
    buf: Optional[bytearray] = None
    cap: int = 0
    bytes: int = 0
    width: int = 0
    height: int = 0
    mode: int = 0
    quality: int = 0
    seq: int = 0
    capture_ns: int = 0
    sim_ctx: int = 0


@dataclass
class CApiFbHandle:
    object_param: Optional[CApiFbParam] = None
    object_runtime: Optional[CApiFbRuntime] = None


@dataclass
class CApiProcessedParam:
    config: Optional[CApiSimConfig] = None


@dataclass
class CApiProcessedRuntime:
    jpeg: Optional[bytes] = None
    len: int = 0
    width: int = 0
    height: int = 0
    gray: int = 0
    quality: int = 80
    seq: int = 0
    capture_ns: int = 0
    sim_ctx: int = 0


@dataclass
class CApiProcessedHandle:
    object_param: Optional[CApiProcessedParam] = None
    object_runtime: Optional[CApiProcessedRuntime] = None


@dataclass
class CApiTelemetryParam:
    config: Optional[CApiSimConfig] = None


@dataclass
class CApiTelemetryRuntime:
    seq: int = 0
    step_ctr: int = 0
    sim_time_ns: int = 0
    capture_ns: int = 0
    pose_x: float = 0.0
    pose_y: float = 0.0
    pose_yaw: float = 0.0
    reserved: int = 0
    sim_ctx: int = 0


@dataclass
class CApiTelemetryHandle:
    object_param: Optional[CApiTelemetryParam] = None
    object_runtime: Optional[CApiTelemetryRuntime] = None
