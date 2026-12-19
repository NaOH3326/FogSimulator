"""Simple World (image / shape) and Vehicle generators for the web portal.

All generators build validated artifacts and store them through the existing
atomic upload helpers (``upload_world`` / ``upload_vehicle``), so validation and
storage rules stay in one place.
"""

from __future__ import annotations

import copy
import json
import math
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from core.defaults import (
    DEFAULT_CAMERA, DEFAULT_IMU, DEFAULT_MOTOR, DEFAULT_PHYSICS,
    DEFAULT_SERVO, DEFAULT_SERVO_CALIBRATION, DEFAULT_VEHICLE_GEOM,
)
from core.routegen import (
    RouteError, plan_route, render_route_header, render_route_preview,
)
from core.skybox import SKYBOX_THEMES
from core.trackdraw import draw_zebra

from .formutil import form_bool, form_int, form_num, form_str
from .validation import NAME_HINT, ValidationError, valid_name
from .vehicles import upload_vehicle, validate_vehicle_data, validate_vehicle_file
from .worlds import (
    MAX_FIELD_M, MAX_TRACK_DIM, MAX_UPLOAD_BYTES, load_world_route,
    save_world_route, upload_world, validate_world_data, validate_world_dir,
)

WORLD_SHAPES = ("oval", "stadium")


def _background_from_form(form: Any) -> str:
    bg = form_str(form, "background", "default").strip() or "default"
    if bg not in SKYBOX_THEMES:
        raise ValidationError([f"background must be one of {list(SKYBOX_THEMES)}"])
    return bg



def _shape_centerline(shape: str, width_m: float, height_m: float,
                      lane_w: float):
    inset = lane_w / 2.0 + 0.22
    ax = width_m / 2.0 - inset
    ay = height_m / 2.0 - inset
    if ax < 0.25 or ay < 0.25:
        raise ValidationError(["field is too small for the requested lane width"])
    cx, cy = width_m / 2.0, height_m / 2.0
    pts: List[tuple] = []
    if shape == "oval":
        n = 240
        for k in range(n):
            ang = 2.0 * math.pi * k / n
            pts.append((cx + ax * math.cos(ang), cy + ay * math.sin(ang)))
        return pts, (cx, cy - ay, 0.0)
    r = ay
    length = ax - r
    if length < 0.05:
        raise ValidationError(
            ["stadium shape needs a wider field; use oval or increase width_m"])
    n_arc, n_straight = 72, 24
    for k in range(n_straight):
        t = k / n_straight
        pts.append((cx + length * t, cy - r))
    for k in range(n_arc):
        ang = -math.pi / 2.0 + math.pi * k / n_arc
        pts.append((cx + length + r * math.cos(ang), cy + r * math.sin(ang)))
    for k in range(n_straight):
        t = k / n_straight
        pts.append((cx + length - 2.0 * length * t, cy + r))
    for k in range(n_arc):
        ang = math.pi / 2.0 + math.pi * k / n_arc
        pts.append((cx - length + r * math.cos(ang), cy + r * math.sin(ang)))
    for k in range(n_straight):
        t = k / n_straight
        pts.append((cx - length + length * t, cy - r))
    return pts, (cx, cy - r, 0.0)


def build_shape_track(shape: str, width_m: float, height_m: float,
                      lane_w: float):
    """Return (grayscale track image, start dict)."""
    pts, (sx, sy, syaw) = _shape_centerline(shape, width_m, height_m, lane_w)
    scale = min(200.0, float(MAX_TRACK_DIM) / max(width_m, height_m))
    w_px = min(MAX_TRACK_DIM, max(8, int(round(width_m * scale))))
    h_px = min(MAX_TRACK_DIM, max(8, int(round(height_m * scale))))
    road = np.zeros((h_px, w_px), dtype=np.uint8)
    pts_px = np.round(np.array(
        [[pt[0] * scale, (height_m - pt[1]) * scale]
         for pt in pts])).astype(np.int32)
    thick = max(2, int(round(lane_w * scale)))
    cv2.polylines(road, [pts_px], True, 255, thickness=thick, lineType=cv2.LINE_8)
    road_bool = road > 127
    ksize = max(3, int(round(0.045 * scale)) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
    ring = (cv2.dilate(road_bool.astype(np.uint8), kernel) > 0) & ~road_bool
    img = np.full((h_px, w_px), 240, dtype=np.uint8)
    img[road_bool] = 205
    img[ring] = 35
    draw_zebra(img, sx, sy, syaw, lane_w, scale, height_m)
    start = {"x": round(sx, 6), "y": round(sy, 6), "yaw_rad": 0.0}
    return img, start


def create_world_from_shape_form(data_dir: Path, form: Any) -> Path:
    name = form_str(form, "name").strip()
    if not valid_name(name):
        raise ValidationError([NAME_HINT])
    description = form_str(form, "description").strip()
    width_m = form_num(form, "width_m", 6.0, "width_m", minimum=0.5,
                        maximum=MAX_FIELD_M)
    height_m = form_num(form, "height_m", 4.0, "height_m", minimum=0.5,
                         maximum=MAX_FIELD_M)
    shape = form_str(form, "shape", "stadium").strip() or "stadium"
    if shape not in WORLD_SHAPES:
        raise ValidationError([f"shape must be one of {list(WORLD_SHAPES)}"])
    lane_w = form_num(form, "lane_width_m", 0.45, "lane_width_m",
                       minimum=0.1, maximum=2.0)
    background = _background_from_form(form)
    overwrite = form_bool(form, "overwrite")
    img, start = build_shape_track(shape, width_m, height_m, lane_w)
    ok, enc = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("failed to encode track PNG")
    track = {
        "image": "track.png",
        "width_m": round(width_m, 6),
        "height_m": round(height_m, 6),
        "lane_width_m": round(lane_w, 6),
        "start": start,
        "finish": {"x": start["x"], "y": start["y"], "radius_m": 0.25},
        "fog_polygons": [],
    }
    world = {
        "schema_version": 1, "id": name, "description": description,
        "background": background, "track": track, "obstacles": [],
        "qr_codes": [],
    }
    return upload_world(data_dir, name,
                        json.dumps(world, ensure_ascii=False).encode("utf-8"),
                        enc.tobytes(), overwrite=overwrite)



def normalize_track_image(image_bytes: bytes) -> bytes:
    """Decode an uploaded map image and return a validated PNG (<= 4096 px)."""
    if not image_bytes:
        raise ValidationError(["track image is required"])
    if len(image_bytes) > MAX_UPLOAD_BYTES:
        raise ValidationError(["uploaded image exceeds 10MiB limit"])
    img = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8),
                       cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValidationError(["uploaded image is not readable"])
    if img.dtype != np.uint8:
        if img.dtype == np.uint16:
            img = (img // 257).astype(np.uint8)
        else:
            img = cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 4:
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        rgb = img[:, :, :3].astype(np.float32)
        img = (rgb * alpha + 255.0 * (1.0 - alpha)).astype(np.uint8)
    elif img.shape[2] == 1:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    h, w = img.shape[:2]
    longest = max(h, w)
    if longest > MAX_TRACK_DIM:
        s = float(MAX_TRACK_DIM) / float(longest)
        img = cv2.resize(img, (max(1, int(round(w * s))),
                               max(1, int(round(h * s)))),
                         interpolation=cv2.INTER_AREA)
    ok, enc = cv2.imencode(".png", img)
    if not ok:
        raise ValidationError(["failed to encode track image as PNG"])
    return enc.tobytes()


def _image_world_from_form(name: str, form: Any,
                           base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    description = form_str(form, "description").strip()
    width_m = form_num(form, "width_m", 6.0, "width_m", minimum=0.05,
                        maximum=MAX_FIELD_M)
    height_m = form_num(form, "height_m", 4.0, "height_m", minimum=0.05,
                         maximum=MAX_FIELD_M)
    background = _background_from_form(form)
    raw_meta = form_str(form, "world_meta", "{}").strip() or "{}"
    try:
        meta = json.loads(raw_meta)
    except Exception:
        raise ValidationError(["world_meta must be valid JSON"])
    if not isinstance(meta, dict):
        raise ValidationError(["world_meta must be a JSON object"])
    start_raw = meta.get("start")
    if not isinstance(start_raw, dict):
        raise ValidationError(["start is required (click on the canvas to place it)"])
    start = {"x": start_raw.get("x"), "y": start_raw.get("y"),
             "yaw_rad": start_raw.get("yaw_rad", 0.0)}
    obstacles = meta.get("obstacles", [])
    fog_polygons = meta.get("fog_polygons", [])
    qr_codes = meta.get("qr_codes", [])
    if base is None:
        track: Dict[str, Any] = {
            "image": "track.png",
            "width_m": round(width_m, 6),
            "height_m": round(height_m, 6),
            "start": start,
            "fog_polygons": fog_polygons,
        }
        world = {
            "schema_version": 1, "id": name, "description": description,
            "background": background, "track": track,
            "obstacles": obstacles, "qr_codes": qr_codes,
        }
    else:
        world = copy.deepcopy(base)
        world["id"] = name
        world["description"] = description
        world["background"] = background
        track = dict(base.get("track") or {})
        track.update({
            "image": "track.png",
            "width_m": round(width_m, 6),
            "height_m": round(height_m, 6),
            "start": start,
            "fog_polygons": fog_polygons,
        })
        world["track"] = track
        world["obstacles"] = obstacles
        world["qr_codes"] = qr_codes
    validate_world_data(world, name=name)
    return world


def create_world_from_image_form(data_dir: Path, form: Any,
                                 image_bytes: bytes) -> Path:
    name = form_str(form, "name").strip()
    if not valid_name(name):
        raise ValidationError([NAME_HINT])
    overwrite = form_bool(form, "overwrite")
    world = _image_world_from_form(name, form)
    png_bytes = normalize_track_image(image_bytes)
    return upload_world(data_dir, name,
                        json.dumps(world, ensure_ascii=False).encode("utf-8"),
                        png_bytes, overwrite=overwrite)


def update_world_from_image_form(data_dir: Path, name: str, form: Any,
                                 image_bytes: Optional[bytes] = None) -> Path:
    if not valid_name(name):
        raise ValidationError([NAME_HINT])
    world_dir = Path(data_dir) / name
    if not world_dir.is_dir():
        raise ValidationError([f"world '{name}' not found"])
    try:
        base = json.loads((world_dir / "world.json").read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValidationError([f"world.json is not valid JSON: {exc}"])
    if not isinstance(base, dict):
        raise ValidationError(["world.json must be a JSON object"])
    world = _image_world_from_form(name, form, base=base)
    payload = json.dumps(world, ensure_ascii=False, indent=2).encode("utf-8")
    if image_bytes is not None:
        return upload_world(data_dir, name, payload,
                            normalize_track_image(image_bytes), overwrite=True)
    validate_world_data(world, name=name, directory=world_dir)
    old_track = base.get("track") if isinstance(base.get("track"), dict) else {}
    tmp = world_dir / f".world.tmp-{uuid.uuid4().hex[:8]}"
    tmp.write_bytes(payload)
    try:
        os.replace(tmp, world_dir / "world.json")
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    if (old_track.get("width_m") != world["track"]["width_m"]
            or old_track.get("height_m") != world["track"]["height_m"]):
        try:
            (world_dir / "route.json").unlink()
        except FileNotFoundError:
            pass
    return world_dir



VEHICLE_DEFAULTS: Dict[str, Any] = {
    "wheelbase_m": DEFAULT_VEHICLE_GEOM["wheelbase_m"],
    "track_width_m": DEFAULT_VEHICLE_GEOM["track_width_m"],
    "wheel_radius_m": DEFAULT_VEHICLE_GEOM["wheel_radius_m"],
    "wheel_width_m": DEFAULT_VEHICLE_GEOM["wheel_width_m"],
    "wheel_mass_kg": DEFAULT_VEHICLE_GEOM["wheel_mass_kg"],
    "mass_kg": DEFAULT_PHYSICS["mass_kg"],
    "body_x_m": DEFAULT_PHYSICS["body_size_m"][0],
    "body_y_m": DEFAULT_PHYSICS["body_size_m"][1],
    "body_z_m": DEFAULT_PHYSICS["body_size_m"][2],
    "ground_clearance_m": DEFAULT_PHYSICS["ground_clearance_m"],
    "tire_friction": DEFAULT_PHYSICS["tire_friction"],
    "steering_limit_rad": DEFAULT_PHYSICS["steering_limit_rad"],
    "self_collision": DEFAULT_PHYSICS["self_collision"],
    "servo_max_rate_deg_s": DEFAULT_SERVO["max_rate_deg_s"],
    "servo_load_rate_drop": DEFAULT_SERVO["load_rate_drop"],
    "motor_tau_s": DEFAULT_MOTOR["tau_s"],
    "motor_max_accel_mps2": DEFAULT_MOTOR["max_accel_mps2"],
    "motor_max_speed_mps": DEFAULT_MOTOR["max_speed_mps"],
    "cam_width": DEFAULT_CAMERA["width"],
    "cam_height": DEFAULT_CAMERA["height"],
    "cam_fps": DEFAULT_CAMERA["fps"],
    "cam_fov_deg": DEFAULT_CAMERA["fov_deg"],
    "cam_mount_x_m": DEFAULT_CAMERA["mount"]["x_m"],
    "cam_mount_y_m": DEFAULT_CAMERA["mount"]["y_m"],
    "cam_mount_z_m": DEFAULT_CAMERA["mount"]["z_m"],
    "cam_mount_pitch_deg": DEFAULT_CAMERA["mount"]["pitch_deg"],
}


def vehicle_form_values(vehicle: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = dict(VEHICLE_DEFAULTS)
    if not isinstance(vehicle, dict):
        return out
    v = vehicle.get("vehicle") if isinstance(vehicle.get("vehicle"), dict) else {}
    phys = v.get("physics") if isinstance(v.get("physics"), dict) else {}
    act = vehicle.get("actuators") if isinstance(vehicle.get("actuators"), dict) else {}
    servo = act.get("servo") if isinstance(act.get("servo"), dict) else {}
    motor = act.get("motor") if isinstance(act.get("motor"), dict) else {}
    sensors = vehicle.get("sensors") if isinstance(vehicle.get("sensors"), dict) else {}
    cam = sensors.get("camera") if isinstance(sensors.get("camera"), dict) else {}
    mount = cam.get("mount") if isinstance(cam.get("mount"), dict) else {}
    direct = {
        "wheelbase_m": v.get("wheelbase_m"), "track_width_m": v.get("track_width_m"),
        "wheel_radius_m": v.get("wheel_radius_m"), "wheel_width_m": v.get("wheel_width_m"),
        "wheel_mass_kg": v.get("wheel_mass_kg"), "mass_kg": phys.get("mass_kg"),
        "ground_clearance_m": phys.get("ground_clearance_m"),
        "tire_friction": phys.get("tire_friction"),
        "steering_limit_rad": phys.get("steering_limit_rad"),
        "servo_max_rate_deg_s": servo.get("max_rate_deg_s"),
        "servo_load_rate_drop": servo.get("load_rate_drop"),
        "motor_tau_s": motor.get("tau_s"),
        "motor_max_accel_mps2": motor.get("max_accel_mps2"),
        "motor_max_speed_mps": motor.get("max_speed_mps"),
        "cam_width": cam.get("width"), "cam_height": cam.get("height"),
        "cam_fps": cam.get("fps"), "cam_fov_deg": cam.get("fov_deg"),
        "cam_mount_x_m": mount.get("x_m"), "cam_mount_y_m": mount.get("y_m"),
        "cam_mount_z_m": mount.get("z_m"), "cam_mount_pitch_deg": mount.get("pitch_deg"),
    }
    for key, val in direct.items():
        if val is not None:
            out[key] = val
    body = phys.get("body_size_m")
    if isinstance(body, list) and len(body) == 3:
        out["body_x_m"], out["body_y_m"], out["body_z_m"] = body
    if isinstance(phys.get("self_collision"), bool):
        out["self_collision"] = phys["self_collision"]
    return out


def vehicle_from_form(form: Any, base: Optional[Dict[str, Any]] = None,
                      name_override: Optional[str] = None) -> Dict[str, Any]:
    name = (name_override or form_str(form, "name")).strip()
    d = VEHICLE_DEFAULTS
    values: Dict[str, Any] = {}
    for key in ("wheelbase_m", "track_width_m", "wheel_radius_m",
                "wheel_width_m", "wheel_mass_kg", "mass_kg", "body_x_m",
                "body_y_m", "body_z_m", "ground_clearance_m", "tire_friction",
                "steering_limit_rad", "servo_max_rate_deg_s",
                "servo_load_rate_drop", "motor_tau_s", "motor_max_accel_mps2",
                "motor_max_speed_mps", "cam_fov_deg", "cam_mount_x_m",
                "cam_mount_y_m", "cam_mount_z_m", "cam_mount_pitch_deg"):
        values[key] = form_num(form, key, d[key], key)
    for key in ("cam_width", "cam_height", "cam_fps"):
        values[key] = form_int(form, key, d[key], key)
    values["self_collision"] = form_bool(form, "self_collision")
    if base is None:
        vehicle = {
            "schema_version": 1,
            "id": name,
            "vehicle": {
                "wheelbase_m": values["wheelbase_m"],
                "track_width_m": values["track_width_m"],
                "wheel_radius_m": values["wheel_radius_m"],
                "wheel_width_m": values["wheel_width_m"],
                "wheel_mass_kg": values["wheel_mass_kg"],
                "servo_calibration": [list(p) for p in DEFAULT_SERVO_CALIBRATION],
                "physics": {
                    "mass_kg": values["mass_kg"],
                    "body_size_m": [values["body_x_m"], values["body_y_m"],
                                    values["body_z_m"]],
                    "ground_clearance_m": values["ground_clearance_m"],
                    "tire_friction": values["tire_friction"],
                    "steering_limit_rad": values["steering_limit_rad"],
                    "self_collision": values["self_collision"],
                },
            },
            "actuators": {
                "servo": {
                    "tau_s": DEFAULT_SERVO["tau_s"],
                    "max_rate_deg_s": values["servo_max_rate_deg_s"],
                    "deadband_deg": DEFAULT_SERVO["deadband_deg"],
                    "latency_s": DEFAULT_SERVO["latency_s"],
                    "load_rate_drop": values["servo_load_rate_drop"],
                },
                "motor": {
                    "tau_s": values["motor_tau_s"],
                    "max_accel_mps2": values["motor_max_accel_mps2"],
                    "max_speed_mps": values["motor_max_speed_mps"],
                },
            },
            "sensors": {
                "camera": {
                    "width": values["cam_width"],
                    "height": values["cam_height"],
                    "fov_deg": values["cam_fov_deg"],
                    "fps": values["cam_fps"],
                    "mount": {
                        "x_m": values["cam_mount_x_m"],
                        "y_m": values["cam_mount_y_m"],
                        "z_m": values["cam_mount_z_m"],
                        "pitch_deg": values["cam_mount_pitch_deg"],
                    },
                },
                "imu": {
                    "accel_noise_sigma": DEFAULT_IMU["accel_noise_sigma"],
                    "gyro_noise_sigma": DEFAULT_IMU["gyro_noise_sigma"],
                    "bias": list(DEFAULT_IMU["bias"]),
                },
            },
        }
    else:
        vehicle = copy.deepcopy(base)
        vehicle["schema_version"] = 1
        vehicle["id"] = name
        v = vehicle.setdefault("vehicle", {})
        v["wheelbase_m"] = values["wheelbase_m"]
        v["track_width_m"] = values["track_width_m"]
        v["wheel_radius_m"] = values["wheel_radius_m"]
        v["wheel_width_m"] = values["wheel_width_m"]
        v["wheel_mass_kg"] = values["wheel_mass_kg"]
        phys = v.setdefault("physics", {})
        phys["mass_kg"] = values["mass_kg"]
        phys["body_size_m"] = [values["body_x_m"], values["body_y_m"],
                               values["body_z_m"]]
        phys["ground_clearance_m"] = values["ground_clearance_m"]
        phys["tire_friction"] = values["tire_friction"]
        phys["steering_limit_rad"] = values["steering_limit_rad"]
        phys["self_collision"] = values["self_collision"]
        act = vehicle.setdefault("actuators", {})
        servo = act.setdefault("servo", {})
        servo["max_rate_deg_s"] = values["servo_max_rate_deg_s"]
        servo["load_rate_drop"] = values["servo_load_rate_drop"]
        motor = act.setdefault("motor", {})
        motor["tau_s"] = values["motor_tau_s"]
        motor["max_accel_mps2"] = values["motor_max_accel_mps2"]
        motor["max_speed_mps"] = values["motor_max_speed_mps"]
        sensors = vehicle.setdefault("sensors", {})
        cam = sensors.setdefault("camera", {})
        cam["width"] = values["cam_width"]
        cam["height"] = values["cam_height"]
        cam["fov_deg"] = values["cam_fov_deg"]
        cam["fps"] = values["cam_fps"]
        mount = cam.setdefault("mount", {})
        mount["x_m"] = values["cam_mount_x_m"]
        mount["y_m"] = values["cam_mount_y_m"]
        mount["z_m"] = values["cam_mount_z_m"]
        mount["pitch_deg"] = values["cam_mount_pitch_deg"]
    validate_vehicle_data(vehicle, name=name)
    return vehicle


def create_vehicle_from_form(data_dir: Path, form: Any) -> Path:
    name = form_str(form, "name").strip()
    if not valid_name(name):
        raise ValidationError([NAME_HINT])
    overwrite = form_bool(form, "overwrite")
    vehicle = vehicle_from_form(form)
    payload = json.dumps(vehicle, ensure_ascii=False, indent=2).encode("utf-8")
    return upload_vehicle(data_dir, name, payload, overwrite=overwrite)


def update_vehicle_from_form(data_dir: Path, name: str, form: Any) -> Path:
    if not valid_name(name):
        raise ValidationError([NAME_HINT])
    path = Path(data_dir) / f"{name}.json"
    if not path.is_file():
        raise ValidationError([f"vehicle '{name}' not found"])
    base = validate_vehicle_file(path)
    vehicle = vehicle_from_form(form, base=base, name_override=name)
    payload = json.dumps(vehicle, ensure_ascii=False, indent=2).encode("utf-8")
    return upload_vehicle(data_dir, name, payload, overwrite=True)



def create_route_from_form(data_dir: Path, name: str, raw_waypoints: Any) -> Dict[str, Any]:
    """Plan and save a closed lap route for an existing world."""
    if not valid_name(name):
        raise ValidationError([NAME_HINT])
    world_dir = Path(data_dir) / name
    if not world_dir.is_dir():
        raise ValidationError([f"world '{name}' not found"])
    world = validate_world_dir(world_dir)
    if isinstance(raw_waypoints, str):
        try:
            waypoints = json.loads(raw_waypoints)
        except Exception:
            raise ValidationError(["waypoints must be valid JSON"])
    else:
        waypoints = raw_waypoints
    try:
        route = plan_route(world_dir / "track.png", world, waypoints)
    except RouteError as exc:
        raise ValidationError([str(exc)])
    route["id"] = name
    save_world_route(world_dir, route)
    return route


def world_route_preview(data_dir: Path, name: str) -> bytes:
    """Return PNG bytes of the saved route overlaid on the world's track."""
    if not valid_name(name):
        raise ValidationError([NAME_HINT])
    world_dir = Path(data_dir) / name
    if not world_dir.is_dir():
        raise ValidationError([f"world '{name}' not found"])
    world = validate_world_dir(world_dir)
    route = load_world_route(world_dir, world=world)
    if route is None:
        raise ValidationError(["route.json not found"])
    try:
        return render_route_preview(world_dir / "track.png", world, route)
    except RouteError as exc:
        raise ValidationError([str(exc)])


def world_route_header(data_dir: Path, name: str) -> str:
    """Return C header text for the saved route of a world."""
    if not valid_name(name):
        raise ValidationError([NAME_HINT])
    world_dir = Path(data_dir) / name
    if not world_dir.is_dir():
        raise ValidationError([f"world '{name}' not found"])
    world = validate_world_dir(world_dir)
    route = load_world_route(world_dir, world=world)
    if route is None:
        raise ValidationError(["route.json not found"])
    try:
        return render_route_header(route, name=name)
    except RouteError as exc:
        raise ValidationError([str(exc)])
