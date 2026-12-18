"""Single-file upload verification for FogSim.

Upload this file through a session page (代码上传与编译 -> 上传并覆盖 workspace).
The server compiles it (no build step), starts the sandboxed program, and appends
its stdout to the read-only Shell / controller.log. It exercises the py_api
Unix-socket path, sets a few servo angles, reads IMU samples, then exits.
"""
from __future__ import annotations

import json
import time

from user.api import py_api

print("upload-verify: start", flush=True)

cfg = py_api.CApiSimConfig()
servo_param = py_api.CApiServoParam(config=cfg)
servo_runtime = py_api.CApiServoRuntime()
servo_handle = py_api.CApiServoHandle()
imu_param = py_api.CApiImuParam(config=cfg)
imu_runtime = py_api.CApiImuRuntime()
imu_handle = py_api.CApiImuHandle()

rc_servo = py_api.c_api_servo_init(servo_param, servo_runtime, servo_handle)
rc_imu = py_api.c_api_imu_init(imu_param, imu_runtime, imu_handle)
print(json.dumps({"servo_init": rc_servo, "imu_init": rc_imu}), flush=True)

samples = []
for i, angle in enumerate((0.0, 5.0, -5.0, 0.0)):
    if rc_servo == py_api.ERR_OK:
        servo_runtime.angle_deg = angle
        rc = py_api.c_api_set_servo(servo_handle)
        print(f"servo[{i}] angle={angle:+.1f} rc={rc}", flush=True)
    if rc_imu == py_api.ERR_OK:
        rc_imu_get = py_api.c_api_get_imu(imu_handle)
        samples.append({
            "rc": rc_imu_get,
            "ax": round(float(imu_runtime.ax), 3),
            "ay": round(float(imu_runtime.ay), 3),
            "az": round(float(imu_runtime.az), 3),
            "seq": int(imu_runtime.seq),
        })
    time.sleep(0.25)

print("imu=" + json.dumps(samples), flush=True)
print("upload-verify: done", flush=True)
