"""Simple World (image / shape) and Vehicle generators for the web portal.

All generators build validated artifacts and store them through the existing
atomic upload helpers (``upload_world`` / ``upload_vehicle``), so validation and
storage rules stay in one place.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from worker.routegen import (
    RouteError, plan_route, render_route_header, render_route_preview,
)
from worker.skybox import SKYBOX_THEMES

from .validation import ValidationError, valid_name
from .vehicles import upload_vehicle, validate_vehicle_data
from .worlds import (
    MAX_FIELD_M, MAX_TRACK_DIM, MAX_UPLOAD_BYTES, load_world_route,
    save_world_route, upload_world, validate_world_dir,
)

WORLD_SHAPES = ("oval", "stadium")


def _form_str(form: Any, key: str, default: str = "") -> str:
    v = form.get(key, default)
    return default if v is None else str(v)


def _form_bool(form: Any, key: str) -> bool:
    return _form_str(form, key).strip().lower() in ("1", "true", "on", "yes")


def _form_num(form: Any, key: str, default: float, label: str,
              minimum: Optional[float] = None,
              maximum: Optional[float] = None) -> float:
    raw = _form_str(form, key).strip()
    if raw == "":
        value = float(default)
    else:
        try:
            value = float(raw)
        except Exception:
            raise ValidationError([f"{label} must be a number"])
    if not math.isfinite(value):
        raise ValidationError([f"{label} must be finite"])
    if minimum is not None and value < minimum:
        raise ValidationError([f"{label} must be >= {minimum}"])
    if maximum is not None and value > maximum:
        raise ValidationError([f"{label} must be <= {maximum}"])
    return value


def _form_int(form: Any, key: str, default: int, label: str,
              minimum: Optional[int] = None,
              maximum: Optional[int] = None) -> int:
    raw = _form_str(form, key).strip()
    if raw == "":
        value = int(default)
    else:
        try:
            value = int(raw)
        except Exception:
            raise ValidationError([f"{label} must be an integer"])
    if minimum is not None and value < minimum:
        raise ValidationError([f"{label} must be >= {minimum}"])
    if maximum is not None and value > maximum:
        raise ValidationError([f"{label} must be <= {maximum}"])
    return value


def _background_from_form(form: Any) -> str:
    bg = _form_str(form, "background", "default").strip() or "default"
    if bg not in SKYBOX_THEMES:
        raise ValidationError([f"background must be one of {list(SKYBOX_THEMES)}"])
    return bg


# -- shape based world generator ---------------------------------------------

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


def _draw_zebra(img: np.ndarray, x: float, y: float, heading: float,
                lane_w: float, scale: float, height_m: float) -> None:
    t = np.array([math.cos(heading), math.sin(heading)])
    nrm = np.array([-t[1], t[0]])
    p = np.array([x, y])
    band_len = min(0.28, lane_w * 0.8)
    nx, rows = 9, 2
    for row in range(rows):
        for j in range(nx):
            if (j + row) % 2 == 0:
                continue
            a = -lane_w / 2.0 + lane_w * j / nx
            b = -lane_w / 2.0 + lane_w * (j + 1) / nx
            s0 = -band_len / 2.0 + band_len * row / rows
            s1 = s0 + band_len / rows
            quad = []
            for s, q in ((s0, a), (s1, a), (s1, b), (s0, b)):
                v = p + t * s + nrm * q
                quad.append([v[0] * scale, (height_m - v[1]) * scale])
            cv2.fillConvexPoly(img, np.round(np.array(quad)).astype(np.int32), 25)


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
    _draw_zebra(img, sx, sy, syaw, lane_w, scale, height_m)
    start = {"x": round(sx, 6), "y": round(sy, 6), "yaw_rad": 0.0}
    return img, start


def create_world_from_shape_form(data_dir: Path, form: Any) -> Path:
    name = _form_str(form, "name").strip()
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    description = _form_str(form, "description").strip()
    width_m = _form_num(form, "width_m", 6.0, "width_m", minimum=0.5,
                        maximum=MAX_FIELD_M)
    height_m = _form_num(form, "height_m", 4.0, "height_m", minimum=0.5,
                         maximum=MAX_FIELD_M)
    shape = _form_str(form, "shape", "stadium").strip() or "stadium"
    if shape not in WORLD_SHAPES:
        raise ValidationError([f"shape must be one of {list(WORLD_SHAPES)}"])
    lane_w = _form_num(form, "lane_width_m", 0.45, "lane_width_m",
                       minimum=0.1, maximum=2.0)
    background = _background_from_form(form)
    overwrite = _form_bool(form, "overwrite")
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


# -- image based world generator ---------------------------------------------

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


def create_world_from_image_form(data_dir: Path, form: Any,
                                 image_bytes: bytes) -> Path:
    name = _form_str(form, "name").strip()
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    description = _form_str(form, "description").strip()
    width_m = _form_num(form, "width_m", 6.0, "width_m", minimum=0.05,
                        maximum=MAX_FIELD_M)
    height_m = _form_num(form, "height_m", 4.0, "height_m", minimum=0.05,
                         maximum=MAX_FIELD_M)
    background = _background_from_form(form)
    overwrite = _form_bool(form, "overwrite")
    raw_meta = _form_str(form, "world_meta", "{}").strip() or "{}"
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
    png_bytes = normalize_track_image(image_bytes)
    return upload_world(data_dir, name,
                        json.dumps(world, ensure_ascii=False).encode("utf-8"),
                        png_bytes, overwrite=overwrite)


# -- vehicle generator --------------------------------------------------------

VEHICLE_DEFAULTS: Dict[str, Any] = {
    "wheelbase_m": 0.132, "track_width_m": 0.153, "wheel_radius_m": 0.032,
    "wheel_width_m": 0.027, "wheel_mass_kg": 0.03,
    "mass_kg": 0.65, "body_x_m": 0.160, "body_y_m": 0.120, "body_z_m": 0.060,
    "ground_clearance_m": 0.020, "tire_friction": 10.0,
    "steering_limit_rad": 0.60, "self_collision": False,
    "servo_max_rate_deg_s": 300.0, "servo_load_rate_drop": 0.35,
    "motor_tau_s": 0.08, "motor_max_accel_mps2": 3.0, "motor_max_speed_mps": 3.0,
    "cam_width": 1280, "cam_height": 720, "cam_fps": 50, "cam_fov_deg": 120.0,
    "cam_mount_x_m": 0.085, "cam_mount_y_m": 0.0, "cam_mount_z_m": 0.20,
    "cam_mount_pitch_deg": -5.0,
}


def vehicle_from_form(form: Any) -> Dict[str, Any]:
    name = _form_str(form, "name").strip()
    d = VEHICLE_DEFAULTS
    values: Dict[str, Any] = {}
    for key in ("wheelbase_m", "track_width_m", "wheel_radius_m",
                "wheel_width_m", "wheel_mass_kg", "mass_kg", "body_x_m",
                "body_y_m", "body_z_m", "ground_clearance_m", "tire_friction",
                "steering_limit_rad", "servo_max_rate_deg_s",
                "servo_load_rate_drop", "motor_tau_s", "motor_max_accel_mps2",
                "motor_max_speed_mps", "cam_fov_deg", "cam_mount_x_m",
                "cam_mount_y_m", "cam_mount_z_m", "cam_mount_pitch_deg"):
        values[key] = _form_num(form, key, d[key], key)
    for key in ("cam_width", "cam_height", "cam_fps"):
        values[key] = _form_int(form, key, d[key], key)
    values["self_collision"] = _form_bool(form, "self_collision")
    vehicle = {
        "schema_version": 1,
        "id": name,
        "vehicle": {
            "wheelbase_m": values["wheelbase_m"],
            "track_width_m": values["track_width_m"],
            "wheel_radius_m": values["wheel_radius_m"],
            "wheel_width_m": values["wheel_width_m"],
            "wheel_mass_kg": values["wheel_mass_kg"],
            "servo_calibration": [[-45.0, -0.45], [0.0, 0.0], [45.0, 0.45]],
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
                "tau_s": 0.0,
                "max_rate_deg_s": values["servo_max_rate_deg_s"],
                "deadband_deg": 0.0,
                "latency_s": 0.0,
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
                "accel_noise_sigma": 0.02,
                "gyro_noise_sigma": 0.005,
                "bias": [0, 0, 0, 0, 0, 0],
            },
        },
        "osd": {"enabled": False, "range_m": 1.5, "scan_angles": 60,
                "color_rgb": [255, 0, 0]},
    }
    validate_vehicle_data(vehicle, name=name)
    return vehicle


def create_vehicle_from_form(data_dir: Path, form: Any) -> Path:
    name = _form_str(form, "name").strip()
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    overwrite = _form_bool(form, "overwrite")
    vehicle = vehicle_from_form(form)
    payload = json.dumps(vehicle, ensure_ascii=False, indent=2).encode("utf-8")
    return upload_vehicle(data_dir, name, payload, overwrite=overwrite)


# -- route generation --------------------------------------------------------

def create_route_from_form(data_dir: Path, name: str, raw_waypoints: Any) -> Dict[str, Any]:
    """Plan and save a closed lap route for an existing world."""
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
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
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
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
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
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

