"""Vehicle validation, storage and atomic upload."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .validation import (
    ValidationError, check_finite, check_nonneg, check_positive, is_finite,
    raise_if, valid_name,
)

MAX_CAM_BYTES = 4 * 1024 * 1024
DEFAULT_BODY = [0.160, 0.120, 0.060]
DEFAULT_GC = 0.020
DEFAULT_WHEEL_WIDTH = 0.027
DEFAULT_WHEEL_MASS = 0.03


def validate_vehicle_data(vehicle: Any, name: Optional[str] = None) -> None:
    errors: List[str] = []
    if not isinstance(vehicle, dict):
        raise ValidationError(["vehicle.json must be a JSON object"])
    if vehicle.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    vid = vehicle.get("id")
    if not valid_name(vid):
        errors.append("id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    elif name is not None and vid != name:
        errors.append("id must equal vehicle name")

    v = vehicle.get("vehicle")
    if not isinstance(v, dict):
        errors.append("vehicle must be an object")
        raise_if(errors)
    for key in ("wheelbase_m", "track_width_m", "wheel_radius_m"):
        check_positive(errors, v.get(key), f"vehicle.{key}")
    ww = v.get("wheel_width_m", DEFAULT_WHEEL_WIDTH)
    wm = v.get("wheel_mass_kg", DEFAULT_WHEEL_MASS)
    check_positive(errors, ww, "vehicle.wheel_width_m")
    check_nonneg(errors, wm, "vehicle.wheel_mass_kg")

    phys = v.get("physics")
    if not isinstance(phys, dict):
        errors.append("vehicle.physics must be an object")
        raise_if(errors)
    check_positive(errors, phys.get("mass_kg"), "vehicle.physics.mass_kg")
    body = phys.get("body_size_m")
    if not (isinstance(body, list) and len(body) == 3):
        errors.append("vehicle.physics.body_size_m must be [x, y, z]")
        body = DEFAULT_BODY
    else:
        for i in range(3):
            check_positive(errors, body[i], f"vehicle.physics.body_size_m[{i}]")
    gc = phys.get("ground_clearance_m", DEFAULT_GC)
    check_nonneg(errors, gc, "vehicle.physics.ground_clearance_m")
    check_positive(errors, phys.get("tire_friction"), "vehicle.physics.tire_friction")
    if "self_collision" in phys and not isinstance(phys["self_collision"], bool):
        errors.append("vehicle.physics.self_collision must be a boolean")

    calib = v.get("servo_calibration")
    max_abs_calib = 0.0
    if not (isinstance(calib, list) and len(calib) >= 2):
        errors.append("vehicle.servo_calibration must have at least 2 points")
    else:
        servos, wheels = [], []
        for i, pt in enumerate(calib):
            if not (isinstance(pt, (list, tuple)) and len(pt) == 2):
                errors.append(f"servo_calibration[{i}] must be [servo_deg, wheel_rad]")
                continue
            check_finite(errors, pt[0], f"servo_calibration[{i}][0]")
            check_finite(errors, pt[1], f"servo_calibration[{i}][1]")
            if is_finite(pt[0]) and is_finite(pt[1]):
                servos.append(float(pt[0]))
                wheels.append(float(pt[1]))
                max_abs_calib = max(max_abs_calib, abs(float(pt[1])))
        if len(servos) == len(calib):
            if any(servos[i] >= servos[i + 1] for i in range(len(servos) - 1)):
                errors.append("servo_calibration servo_deg must be strictly increasing")
            diffs = [wheels[i + 1] - wheels[i] for i in range(len(wheels) - 1)]
            if any(d == 0 for d in diffs) or not (
                    all(d > 0 for d in diffs) or all(d < 0 for d in diffs)):
                errors.append("servo_calibration wheel_rad must be strictly monotonic")

    steer = phys.get("steering_limit_rad", max_abs_calib if max_abs_calib > 0 else 0.5)
    check_positive(errors, steer, "vehicle.physics.steering_limit_rad")
    if is_finite(steer) and max_abs_calib > 0 and float(steer) + 1e-12 < max_abs_calib:
        errors.append("vehicle.physics.steering_limit_rad must be >= max abs calibration wheel_rad")

    if (all(is_finite(x) for x in (v.get("track_width_m"), ww, *body)) and is_finite(gc)):
        if float(body[1]) / 2.0 > float(v["track_width_m"]) / 2.0 - float(ww) / 2.0 + 1e-9:
            errors.append("body too wide: wheels must remain visible at both sides")

    act = vehicle.get("actuators")
    if not isinstance(act, dict):
        errors.append("actuators must be an object")
        act = {}
    servo_act = act.get("servo", {}) if isinstance(act.get("servo", {}), dict) else {}
    motor_act = act.get("motor", {}) if isinstance(act.get("motor", {}), dict) else {}
    if not isinstance(act.get("servo", {}), dict):
        errors.append("actuators.servo must be an object")
    if not isinstance(act.get("motor", {}), dict):
        errors.append("actuators.motor must be an object")
    check_nonneg(errors, servo_act.get("tau_s"), "actuators.servo.tau_s")
    check_positive(errors, servo_act.get("max_rate_deg_s"), "actuators.servo.max_rate_deg_s")
    check_nonneg(errors, servo_act.get("deadband_deg"), "actuators.servo.deadband_deg")
    if "load_rate_drop" in servo_act:
        drop = servo_act.get("load_rate_drop")
        if not is_finite(drop) or float(drop) < 0.0 or float(drop) > 0.9:
            errors.append("actuators.servo.load_rate_drop must be in [0, 0.9]")
    latency = servo_act.get("latency_s", 0.0)
    if not is_finite(latency) or abs(float(latency)) > 1e-12:
        errors.append("actuators.servo.latency_s is reserved and currently must be 0")
    check_nonneg(errors, motor_act.get("tau_s"), "actuators.motor.tau_s")
    check_positive(errors, motor_act.get("max_accel_mps2"), "actuators.motor.max_accel_mps2")
    check_positive(errors, motor_act.get("max_speed_mps"), "actuators.motor.max_speed_mps")

    sensors = vehicle.get("sensors")
    if not isinstance(sensors, dict):
        errors.append("sensors must be an object")
        sensors = {}
    cam = sensors.get("camera")
    if not isinstance(cam, dict):
        errors.append("sensors.camera must be an object")
        cam = {}
    cw, ch = cam.get("width"), cam.get("height")
    if not (isinstance(cw, int) and not isinstance(cw, bool) and cw > 0):
        errors.append("sensors.camera.width must be a positive integer")
        cw = 640
    if not (isinstance(ch, int) and not isinstance(ch, bool) and ch > 0):
        errors.append("sensors.camera.height must be a positive integer")
        ch = 480
    if cw * ch * 3 + 24 > MAX_CAM_BYTES:
        errors.append("camera frame exceeds 4 MiB")
    fps = cam.get("fps")
    if not is_finite(fps) or not (0 < float(fps) <= 100):
        errors.append("sensors.camera.fps must be in (0, 100]")
    fov = cam.get("fov_deg")
    if not is_finite(fov) or not (0 < float(fov) < 180):
        errors.append("sensors.camera.fov_deg must be in (0, 180)")
    mount = cam.get("mount", {})
    if not isinstance(mount, dict):
        errors.append("sensors.camera.mount must be an object")
        mount = {}
    for k in ("x_m", "y_m", "z_m", "pitch_deg"):
        check_finite(errors, mount.get(k), f"sensors.camera.mount.{k}")
    if (all(is_finite(mount.get(k)) for k in ("x_m", "y_m", "z_m"))
            and all(is_finite(x) for x in body) and is_finite(gc)):
        mx, my, mz = float(mount["x_m"]), float(mount["y_m"]), float(mount["z_m"])
        bl, bw, bh = [float(x) for x in body]
        inside = (abs(mx) <= bl / 2.0 and abs(my) <= bw / 2.0
                  and float(gc) <= mz <= float(gc) + bh)
        if inside:
            errors.append("camera mount must be outside the body box (visible, unoccluded)")
        if mz < 0:
            errors.append("camera mount z_m must be >= 0")

    imu = sensors.get("imu", {})
    if not isinstance(imu, dict):
        errors.append("sensors.imu must be an object")
        imu = {}
    check_nonneg(errors, imu.get("accel_noise_sigma"), "sensors.imu.accel_noise_sigma")
    check_nonneg(errors, imu.get("gyro_noise_sigma"), "sensors.imu.gyro_noise_sigma")
    bias = imu.get("bias")
    if not (isinstance(bias, list) and len(bias) == 6):
        errors.append("sensors.imu.bias must have 6 numbers")
    else:
        for i in range(6):
            check_finite(errors, bias[i], f"sensors.imu.bias[{i}]")

    osd = vehicle.get("osd", {})
    if not isinstance(osd, dict):
        errors.append("osd must be an object")
        osd = {}
    if "enabled" in osd and not isinstance(osd["enabled"], bool):
        errors.append("osd.enabled must be a boolean")
    if osd.get("enabled"):
        check_positive(errors, osd.get("range_m"), "osd.range_m")
        sa = osd.get("scan_angles")
        if not (isinstance(sa, int) and not isinstance(sa, bool) and 1 <= sa <= 720):
            errors.append("osd.scan_angles must be an integer in [1, 720]")
        col = osd.get("color_rgb")
        if not (isinstance(col, list) and len(col) == 3 and all(
                isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= 255 for c in col)):
            errors.append("osd.color_rgb must be 3 integers in [0, 255]")
    raise_if(errors)


def validate_vehicle_file(path: Path) -> Dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise ValidationError(["vehicle file is missing"])
    try:
        vehicle = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValidationError([f"vehicle.json is not valid JSON: {exc}"])
    validate_vehicle_data(vehicle, name=path.stem)
    return vehicle


def upload_vehicle(data_dir: Path, name: str, vehicle_bytes: bytes,
                   overwrite: bool = False) -> Path:
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    if len(vehicle_bytes) > 10 * 1024 * 1024:
        raise ValidationError(["uploaded file exceeds 10MiB limit"])
    try:
        vehicle = json.loads(vehicle_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValidationError([f"vehicle.json is not valid JSON: {exc}"])
    validate_vehicle_data(vehicle, name=name)
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    dest = root / f"{name}.json"
    if dest.exists() and not overwrite:
        raise ValidationError([f"vehicle '{name}' already exists (set overwrite=1)"])
    tmp = root / f".{name}.tmp-{uuid.uuid4().hex[:8]}"
    tmp.write_bytes(vehicle_bytes)
    try:
        os.replace(tmp, dest)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return dest


def delete_vehicle(data_dir: Path, name: str) -> None:
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    path = Path(data_dir) / f"{name}.json"
    if not path.is_file():
        raise ValidationError([f"vehicle '{name}' not found"])
    path.unlink()


def list_vehicles(data_dir: Path) -> List[Dict[str, Any]]:
    root = Path(data_dir)
    out = []
    if not root.is_dir():
        return out
    for path in sorted(root.glob("*.json")):
        if path.name.startswith("."):
            continue
        item: Dict[str, Any] = {"name": path.stem, "valid": True, "errors": [], "vehicle": None}
        try:
            vehicle = validate_vehicle_file(path)
            item["vehicle"] = vehicle
            cam = vehicle.get("sensors", {}).get("camera", {})
            item["summary"] = {
                "camera": f"{cam.get('width', 640)}x{cam.get('height', 480)}@{cam.get('fps', 30)}",
                "mass_kg": vehicle.get("vehicle", {}).get("physics", {}).get("mass_kg"),
            }
        except ValidationError as exc:
            item["valid"] = False
            item["errors"] = exc.errors
        except Exception as exc:
            item["valid"] = False
            item["errors"] = [str(exc)]
        out.append(item)
    return out


