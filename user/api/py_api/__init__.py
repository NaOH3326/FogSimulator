from __future__ import annotations

import os

from .errors import *  # noqa: F401,F403

_backend_name = os.environ.get("C_API_BACKEND", "sim").strip().lower()
if _backend_name == "car":
    from . import car_backend as _backend
    from .car_handles import (  # noqa: F401
        CApiMotorParam, CApiMotorRuntime, CApiMotorHandle,
        CApiServoParam, CApiServoRuntime, CApiServoHandle,
        CApiImuParam, CApiImuRuntime, CApiImuHandle,
        CApiFbParam, CApiFbRuntime, CApiFbHandle,
        CApiProcessedParam, CApiProcessedRuntime, CApiProcessedHandle,
        CApiTelemetryParam, CApiTelemetryRuntime, CApiTelemetryHandle,
    )
else:
    from . import sim_backend as _backend
    from .sim_handles import (  # noqa: F401
        CApiSimConfig,
        CApiMotorParam, CApiMotorRuntime, CApiMotorHandle,
        CApiServoParam, CApiServoRuntime, CApiServoHandle,
        CApiImuParam, CApiImuRuntime, CApiImuHandle,
        CApiFbParam, CApiFbRuntime, CApiFbHandle,
        CApiProcessedParam, CApiProcessedRuntime, CApiProcessedHandle,
        CApiTelemetryParam, CApiTelemetryRuntime, CApiTelemetryHandle,
    )


def c_api_motor_init(param, runtime, handle):
    return _backend.c_api_motor_init(param, runtime, handle)


def c_api_servo_init(param, runtime, handle):
    return _backend.c_api_servo_init(param, runtime, handle)


def c_api_imu_init(param, runtime, handle):
    return _backend.c_api_imu_init(param, runtime, handle)


def c_api_fb_init(param, runtime, handle):
    return _backend.c_api_fb_init(param, runtime, handle)


def c_api_processed_init(param, runtime, handle):
    return _backend.c_api_processed_init(param, runtime, handle)


def c_api_telemetry_init(param, runtime, handle):
    return _backend.c_api_telemetry_init(param, runtime, handle)


def c_api_set_motorspeed(handle):
    return _backend.c_api_set_motorspeed(handle)


def c_api_set_servo(handle):
    return _backend.c_api_set_servo(handle)


def c_api_get_imu(handle):
    return _backend.c_api_get_imu(handle)


def c_api_get_fb(handle):
    return _backend.c_api_get_fb(handle)


def c_api_get_telemetry(handle):
    return _backend.c_api_get_telemetry(handle)


def c_api_send_processed(handle):
    return _backend.c_api_send_processed(handle)
