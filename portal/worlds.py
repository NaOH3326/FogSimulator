"""World validation, storage and atomic upload."""

from __future__ import annotations

import json
import math
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from worker.qr import MAX_QR_CODES, MAX_QR_CONTENT_BYTES
from worker.skybox import SKYBOX_THEMES

from .validation import (
    ValidationError, check_finite, check_positive, is_finite, raise_if, valid_name,
)

MAX_FIELD_M = 200.0
MAX_OBSTACLES = 200
MAX_FOG_POLYS = 64
MAX_FOG_VERTICES = 256
MAX_TRACK_DIM = 4096
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
CIRCLE_OBSTACLES = ("barrel", "pedestrian")
MOTION_MODES = ("loop", "patrol")
MAX_MOTION_WAYPOINTS = 64
MAX_PEDESTRIAN_MASS_KG = 20.0
MAX_MOTION_SPEED_MPS = 2.0


def _point_in_obstacle(ob: Dict[str, Any], x: float, y: float) -> bool:
    ox, oy = float(ob["x"]), float(ob["y"])
    if ob.get("type") in CIRCLE_OBSTACLES:
        r = float(ob["diameter_m"]) / 2.0
        return (x - ox) ** 2 + (y - oy) ** 2 <= r * r + 1e-12
    if ob.get("type") == "box":
        sx, sy = float(ob["size_m"][0]), float(ob["size_m"][1])
        yaw = float(ob.get("yaw_rad", 0.0))
        c, s = math.cos(-yaw), math.sin(-yaw)
        lx = c * (x - ox) - s * (y - oy)
        ly = s * (x - ox) + c * (y - oy)
        return abs(lx) <= sx / 2.0 + 1e-12 and abs(ly) <= sy / 2.0 + 1e-12
    return False


def _obstacle_footprint_inside(ob: Dict[str, Any], W: float, H: float) -> bool:
    x, y = float(ob["x"]), float(ob["y"])
    if ob.get("type") in CIRCLE_OBSTACLES:
        r = float(ob["diameter_m"]) / 2.0
        return x - r >= -1e-9 and x + r <= W + 1e-9 and y - r >= -1e-9 and y + r <= H + 1e-9
    sx, sy = float(ob["size_m"][0]), float(ob["size_m"][1])
    yaw = float(ob.get("yaw_rad", 0.0))
    c, s = math.cos(yaw), math.sin(yaw)
    for lx in (-sx / 2.0, sx / 2.0):
        for ly in (-sy / 2.0, sy / 2.0):
            px = x + c * lx - s * ly
            py = y + s * lx + c * ly
            if px < -1e-9 or px > W + 1e-9 or py < -1e-9 or py > H + 1e-9:
                return False
    return True


def _convex_polygon(poly: Any) -> bool:
    if not isinstance(poly, list) or len(poly) < 3:
        return False
    pts = []
    for pt in poly:
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            return False
        if not is_finite(pt[0]) or not is_finite(pt[1]):
            return False
        pts.append((float(pt[0]), float(pt[1])))
    sign = 0
    area2 = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area2 += x1 * y2 - x2 * y1
        x3, y3 = pts[(i + 2) % n]
        cross = (x2 - x1) * (y3 - y2) - (y2 - y1) * (x3 - x2)
        if abs(cross) <= 1e-12:
            continue
        sgn = 1 if cross > 0 else -1
        if sign == 0:
            sign = sgn
        elif sgn != sign:
            return False
    return abs(area2) > 1e-9 and sign != 0


def _validate_motion(errors: List[str], i: int, motion: Any,
                     Wf: float, Hf: float) -> None:
    if motion is None:
        return
    if not isinstance(motion, dict):
        errors.append(f"obstacles[{i}].motion must be an object")
        return
    if motion.get("mode") not in MOTION_MODES:
        errors.append(f"obstacles[{i}].motion.mode must be one of {list(MOTION_MODES)}")
    speed = motion.get("speed_mps")
    check_positive(errors, speed, f"obstacles[{i}].motion.speed_mps")
    if is_finite(speed) and float(speed) > MAX_MOTION_SPEED_MPS:
        errors.append(f"obstacles[{i}].motion.speed_mps must be <= {MAX_MOTION_SPEED_MPS}")
    wps = motion.get("waypoints")
    if not (isinstance(wps, list) and 2 <= len(wps) <= MAX_MOTION_WAYPOINTS):
        errors.append(
            f"obstacles[{i}].motion.waypoints must have 2..{MAX_MOTION_WAYPOINTS} points")
        return
    for j, pt in enumerate(wps):
        bad = (not isinstance(pt, (list, tuple)) or len(pt) != 2
               or not is_finite(pt[0]) or not is_finite(pt[1]))
        if bad:
            errors.append(f"obstacles[{i}].motion.waypoints[{j}] must be [x, y]")
            continue
        wx, wy = float(pt[0]), float(pt[1])
        if Wf > 0 and Hf > 0 and not (0 <= wx <= Wf and 0 <= wy <= Hf):
            errors.append(f"obstacles[{i}].motion.waypoints[{j}] must be inside the field")


def validate_world_data(world: Any, name: Optional[str] = None,
                        directory: Optional[Path] = None) -> None:
    errors: List[str] = []
    if not isinstance(world, dict):
        raise ValidationError(["world.json must be a JSON object"])
    if world.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    wid = world.get("id")
    if not valid_name(wid):
        errors.append("id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    elif name is not None and wid != name:
        errors.append("id must equal world name")
    if "background" in world:
        bg = world.get("background")
        if not isinstance(bg, str) or bg not in SKYBOX_THEMES:
            errors.append(f"background must be one of {list(SKYBOX_THEMES)}")
    track = world.get("track")
    if not isinstance(track, dict):
        errors.append("track must be an object")
        raise_if(errors)
    if track.get("image") != "track.png":
        errors.append("track.image must be 'track.png'")
    W, H = track.get("width_m"), track.get("height_m")
    check_positive(errors, W, "track.width_m")
    check_positive(errors, H, "track.height_m")
    if is_finite(W) and float(W) > MAX_FIELD_M:
        errors.append(f"track.width_m must be <= {MAX_FIELD_M}")
    if is_finite(H) and float(H) > MAX_FIELD_M:
        errors.append(f"track.height_m must be <= {MAX_FIELD_M}")
    Wf = float(W) if is_finite(W) else 0.0
    Hf = float(H) if is_finite(H) else 0.0
    start = track.get("start")
    if not isinstance(start, dict):
        errors.append("track.start must be an object")
        sx = sy = 0.0
    else:
        for k in ("x", "y", "yaw_rad"):
            check_finite(errors, start.get(k), f"track.start.{k}")
        sx = float(start["x"]) if is_finite(start.get("x")) else 0.0
        sy = float(start["y"]) if is_finite(start.get("y")) else 0.0
        if is_finite(start.get("x")) and is_finite(start.get("y")):
            if not (0 <= sx <= Wf and 0 <= sy <= Hf):
                errors.append("track.start must be inside the field")
    finish = track.get("finish")
    if finish is not None:
        if not isinstance(finish, dict):
            errors.append("track.finish must be an object")
        else:
            for k in ("x", "y", "radius_m"):
                if k in finish:
                    check_finite(errors, finish.get(k), f"track.finish.{k}")
            if "x" in finish and "y" in finish and is_finite(finish["x"]) and is_finite(finish["y"]):
                if not (0 <= float(finish["x"]) <= Wf and 0 <= float(finish["y"]) <= Hf):
                    errors.append("track.finish must be inside the field")

    polys = track.get("fog_polygons", []) or []
    if not isinstance(polys, list):
        errors.append("track.fog_polygons must be a list")
        polys = []
    if len(polys) > MAX_FOG_POLYS:
        errors.append(f"too many fog polygons (max {MAX_FOG_POLYS})")
    for i, poly in enumerate(polys):
        if isinstance(poly, list) and len(poly) > MAX_FOG_VERTICES:
            errors.append(f"fog_polygons[{i}] has too many vertices (max {MAX_FOG_VERTICES})")
        if not _convex_polygon(poly):
            errors.append(f"fog_polygons[{i}] must be a convex polygon with >= 3 points")

    qr_codes = world.get("qr_codes", []) or []
    if not isinstance(qr_codes, list):
        errors.append("qr_codes must be a list")
        qr_codes = []
    if len(qr_codes) > MAX_QR_CODES:
        errors.append(f"too many qr_codes (max {MAX_QR_CODES})")
    qr_ids = set()
    for i, qr in enumerate(qr_codes):
        if not isinstance(qr, dict):
            errors.append(f"qr_codes[{i}] must be an object")
            continue
        qid = qr.get("id")
        if not valid_name(qid):
            errors.append(f"qr_codes[{i}].id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{{0,63}}$")
        elif qid in qr_ids:
            errors.append(f"qr_codes[{i}].id must be unique")
        qr_ids.add(qid)
        content = qr.get("content")
        if not isinstance(content, str) or not content:
            errors.append(f"qr_codes[{i}].content must be a non-empty string")
        elif len(content.encode("utf-8")) > MAX_QR_CONTENT_BYTES:
            errors.append(f"qr_codes[{i}].content exceeds {MAX_QR_CONTENT_BYTES} bytes")
        check_finite(errors, qr.get("x"), f"qr_codes[{i}].x")
        check_finite(errors, qr.get("y"), f"qr_codes[{i}].y")
        check_positive(errors, qr.get("size_m"), f"qr_codes[{i}].size_m")
        if is_finite(qr.get("size_m")) and float(qr["size_m"]) > 2.0:
            errors.append(f"qr_codes[{i}].size_m must be <= 2.0")
        check_positive(errors, qr.get("height_m"), f"qr_codes[{i}].height_m")
        if is_finite(qr.get("height_m")) and float(qr["height_m"]) > 5.0:
            errors.append(f"qr_codes[{i}].height_m must be <= 5.0")
        check_finite(errors, qr.get("yaw_rad", 0.0), f"qr_codes[{i}].yaw_rad")
        if (is_finite(qr.get("x")) and is_finite(qr.get("y")) and Wf > 0 and Hf > 0
                and not any(e.startswith(f"qr_codes[{i}].") for e in errors)):
            if not (0 <= float(qr["x"]) <= Wf and 0 <= float(qr["y"]) <= Hf):
                errors.append(f"qr_codes[{i}] must be inside the field")

    obstacles = world.get("obstacles", []) or []
    if not isinstance(obstacles, list):
        errors.append("obstacles must be a list")
        obstacles = []
    if len(obstacles) > MAX_OBSTACLES:
        errors.append(f"too many obstacles (max {MAX_OBSTACLES})")
    obstacle_ids = set()
    for i, ob in enumerate(obstacles):
        if not isinstance(ob, dict):
            errors.append(f"obstacles[{i}] must be an object")
            continue
        otype = ob.get("type")
        oid = ob.get("id")
        if oid is not None:
            if not valid_name(oid):
                errors.append(f"obstacles[{i}].id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{{0,63}}$")
            elif oid in obstacle_ids:
                errors.append(f"obstacles[{i}].id must be unique")
            obstacle_ids.add(oid)
        check_finite(errors, ob.get("x"), f"obstacles[{i}].x")
        check_finite(errors, ob.get("y"), f"obstacles[{i}].y")
        if otype == "barrel":
            check_positive(errors, ob.get("diameter_m"), f"obstacles[{i}].diameter_m")
            check_positive(errors, ob.get("height_m"), f"obstacles[{i}].height_m")
        elif otype == "pedestrian":
            if oid is None:
                errors.append(f"obstacles[{i}].id is required for pedestrian")
            check_positive(errors, ob.get("diameter_m"), f"obstacles[{i}].diameter_m")
            check_positive(errors, ob.get("height_m"), f"obstacles[{i}].height_m")
            if "mass_kg" in ob:
                check_positive(errors, ob.get("mass_kg"), f"obstacles[{i}].mass_kg")
                if (is_finite(ob.get("mass_kg"))
                        and float(ob["mass_kg"]) > MAX_PEDESTRIAN_MASS_KG):
                    errors.append(
                        f"obstacles[{i}].mass_kg must be <= {MAX_PEDESTRIAN_MASS_KG}")
            _validate_motion(errors, i, ob.get("motion"), Wf, Hf)
        elif otype == "box":
            size = ob.get("size_m")
            if not (isinstance(size, list) and len(size) == 3):
                errors.append(f"obstacles[{i}].size_m must be [x, y, z]")
            else:
                for j in range(3):
                    check_positive(errors, size[j], f"obstacles[{i}].size_m[{j}]")
            check_finite(errors, ob.get("yaw_rad", 0.0), f"obstacles[{i}].yaw_rad")
        else:
            errors.append(f"obstacles[{i}].type must be 'barrel', 'box' or 'pedestrian'")
            continue
        if "motion" in ob and ob.get("motion") is not None and otype != "pedestrian":
            errors.append(f"obstacles[{i}].motion is only supported for pedestrian")
        if (is_finite(ob.get("x")) and is_finite(ob.get("y")) and Wf > 0 and Hf > 0
                and not any(e.startswith(f"obstacles[{i}].") for e in errors)):
            if not _obstacle_footprint_inside(ob, Wf, Hf):
                errors.append(f"obstacles[{i}] must be fully inside the field")
            if _point_in_obstacle(ob, sx, sy):
                errors.append("track.start must not overlap obstacles")

    if directory is not None:
        img_path = Path(directory) / "track.png"
        if not img_path.is_file():
            errors.append("track.png is missing")
        else:
            img = cv2.imread(str(img_path), cv2.IMREAD_UNCHANGED)
            if img is None:
                errors.append("track.png is not a readable image")
            else:
                ih, iw = img.shape[:2]
                if not (1 <= iw <= MAX_TRACK_DIM and 1 <= ih <= MAX_TRACK_DIM):
                    errors.append(f"track.png dimensions must be within 1..{MAX_TRACK_DIM}")
    raise_if(errors)


def validate_world_dir(directory: Path) -> Dict[str, Any]:
    directory = Path(directory)
    json_path = directory / "world.json"
    if not json_path.is_file():
        raise ValidationError(["world.json is missing"])
    try:
        world = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValidationError([f"world.json is not valid JSON: {exc}"])
    validate_world_data(world, name=directory.name, directory=directory)
    return world


def validate_route_data(route: Any, world: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Validate a generated route.json document."""
    errors: List[str] = []
    if not isinstance(route, dict):
        raise ValidationError(["route.json must be a JSON object"])
    if route.get("closed") is not True:
        errors.append("route.closed must be true")
    pts = route.get("points")
    if not isinstance(pts, list) or not (3 <= len(pts) <= 200000):
        errors.append("route.points must be a list of at least 3 points")
    else:
        w = h = None
        if isinstance(world, dict):
            try:
                w = float(world["track"]["width_m"])
                h = float(world["track"]["height_m"])
            except Exception:
                w = h = None
        for i, p in enumerate(pts):
            if not isinstance(p, (list, tuple)) or len(p) != 2:
                errors.append(f"route.points[{i}] must be [x, y]")
                break
            if not (is_finite(p[0]) and is_finite(p[1])):
                errors.append(f"route.points[{i}] must be finite")
                break
            if w is not None and h is not None:
                if not (0.0 <= float(p[0]) <= w and 0.0 <= float(p[1]) <= h):
                    errors.append(f"route.points[{i}] is outside the field")
                    break
    length = route.get("length_m")
    if length is not None:
        check_positive(errors, length, "route.length_m")
    if errors:
        raise ValidationError(errors)
    return route


def load_world_route(directory: Path,
                     world: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Read and validate an optional world route.json; return None if absent/invalid."""
    path = Path(directory) / "route.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return validate_route_data(data, world=world)
    except Exception:
        return None


def save_world_route(directory: Path, route: Dict[str, Any]) -> Path:
    """Atomically write a route.json into an existing world directory."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ValidationError([f"world '{directory.name}' not found"])
    validate_route_data(route)
    path = directory / "route.json"
    tmp = directory / f".route.tmp-{uuid.uuid4().hex[:8]}"
    tmp.write_text(json.dumps(route, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    try:
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return path


def upload_world(data_dir: Path, name: str, world_bytes: bytes, track_png_bytes: bytes,
                 overwrite: bool = False) -> Path:
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    if len(world_bytes) > MAX_UPLOAD_BYTES or len(track_png_bytes) > MAX_UPLOAD_BYTES:
        raise ValidationError(["uploaded file exceeds 10MiB limit"])
    try:
        world = json.loads(world_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValidationError([f"world.json is not valid JSON: {exc}"])
    validate_world_data(world, name=name)
    img = cv2.imdecode(np.frombuffer(track_png_bytes, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValidationError(["track.png is not a readable image"])
    ih, iw = img.shape[:2]
    if not (1 <= iw <= MAX_TRACK_DIM and 1 <= ih <= MAX_TRACK_DIM):
        raise ValidationError([f"track.png dimensions must be within 1..{MAX_TRACK_DIM}"])

    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    dest = root / name
    if dest.exists() and not overwrite:
        raise ValidationError([f"world '{name}' already exists (set overwrite=1)"])
    tmp = root / f".{name}.tmp-{uuid.uuid4().hex[:8]}"
    tmp.mkdir(parents=True, exist_ok=False)
    backup = None
    try:
        (tmp / "world.json").write_bytes(world_bytes)
        (tmp / "track.png").write_bytes(track_png_bytes)
        validate_world_data(json.loads((tmp / "world.json").read_text(encoding="utf-8")),
                            name=name, directory=tmp)
        if dest.exists():
            backup = root / f".{name}.bak-{uuid.uuid4().hex[:8]}"
            os.rename(dest, backup)
        os.rename(tmp, dest)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        if backup is not None and backup.exists() and not dest.exists():
            os.rename(backup, dest)
        raise
    return dest


def delete_world(data_dir: Path, name: str) -> None:
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    dest = Path(data_dir) / name
    if not dest.is_dir():
        raise ValidationError([f"world '{name}' not found"])
    shutil.rmtree(dest)


def set_world_background(data_dir: Path, name: str, theme: str) -> None:
    """Atomically update ``background`` in an existing world.json."""
    if not valid_name(name):
        raise ValidationError(["name must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"])
    if theme not in SKYBOX_THEMES:
        raise ValidationError([f"background must be one of {list(SKYBOX_THEMES)}"])
    root = Path(data_dir)
    dest = root / name
    json_path = dest / "world.json"
    if not json_path.is_file():
        raise ValidationError([f"world '{name}' not found"])
    try:
        world = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValidationError([f"world.json is not valid JSON: {exc}"])
    if not isinstance(world, dict):
        raise ValidationError(["world.json must be a JSON object"])
    world["background"] = theme
    validate_world_data(world, name=name, directory=dest)
    tmp = dest / f".world.tmp-{uuid.uuid4().hex[:8]}"
    tmp.write_text(json.dumps(world, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    try:
        os.replace(tmp, json_path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def list_worlds(data_dir: Path) -> List[Dict[str, Any]]:
    root = Path(data_dir)
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        item: Dict[str, Any] = {"name": d.name, "valid": True, "errors": [],
                                "world": None, "background": "default",
                                "route": None}
        try:
            world = validate_world_dir(d)
            item["world"] = world
            item["background"] = str(world.get("background") or "default")
            tr = world.get("track", {})
            item["summary"] = {
                "width_m": tr.get("width_m"), "height_m": tr.get("height_m"),
                "obstacles": len(world.get("obstacles", []) or []),
                "fog_polygons": len(tr.get("fog_polygons", []) or []),
                "qr_codes": len(world.get("qr_codes", []) or []),
            }
            route = load_world_route(d, world=world)
            if route is not None:
                stats = route.get("stats") if isinstance(route.get("stats"), dict) else {}
                item["route"] = {
                    "points": len(route.get("points", [])),
                    "length_m": route.get("length_m"),
                    "min_road_clearance_m": stats.get("min_road_clearance_m"),
                    "max_curvature_1_m": stats.get("max_curvature_1_m"),
                    "warnings": route.get("warnings", []),
                }
        except ValidationError as exc:
            item["valid"] = False
            item["errors"] = exc.errors
        except Exception as exc:
            item["valid"] = False
            item["errors"] = [str(exc)]
        out.append(item)
    return out


def _rect_axes(yaw: float):
    c, s = math.cos(yaw), math.sin(yaw)
    return (c, s), (-s, c)


def _obb_overlap(c1, yaw1, hx1, hy1, c2, yaw2, hx2, hy2) -> bool:
    a1, b1 = _rect_axes(yaw1)
    a2, b2 = _rect_axes(yaw2)
    dx, dy = c2[0] - c1[0], c2[1] - c1[1]
    for ax, ay in (a1, b1, a2, b2):
        dist = abs(dx * ax + dy * ay)
        r1 = hx1 * abs(a1[0] * ax + a1[1] * ay) + hy1 * abs(b1[0] * ax + b1[1] * ay)
        r2 = hx2 * abs(a2[0] * ax + a2[1] * ay) + hy2 * abs(b2[0] * ax + b2[1] * ay)
        if dist > r1 + r2 + 1e-9:
            return False
    return True


def _circle_obb_overlap(cc, r, rect_c, yaw, hx, hy) -> bool:
    a, b = _rect_axes(yaw)
    dx, dy = cc[0] - rect_c[0], cc[1] - rect_c[1]
    lx, ly = dx * a[0] + dy * a[1], dx * b[0] + dy * b[1]
    qx = max(-hx, min(hx, lx))
    qy = max(-hy, min(hy, ly))
    return (lx - qx) ** 2 + (ly - qy) ** 2 <= r * r + 1e-12


def validate_vehicle_fits_world(world: Dict[str, Any], vehicle: Dict[str, Any]) -> None:
    """Session-start check: vehicle 2D footprint must not overlap obstacles."""
    v = vehicle.get("vehicle", {})
    geom = {**{"wheelbase_m": 0.132, "track_width_m": 0.153,
               "wheel_radius_m": 0.032, "wheel_width_m": 0.027}, **v}
    start = world.get("track", {}).get("start", {})
    cx, cy = float(start.get("x", 0.0)), float(start.get("y", 0.0))
    yaw = float(start.get("yaw_rad", 0.0))
    hx = float(geom["wheelbase_m"]) / 2.0 + float(geom["wheel_radius_m"])
    hy = float(geom["track_width_m"]) / 2.0 + float(geom["wheel_width_m"]) / 2.0
    W = float(world.get("track", {}).get("width_m", 0.0))
    H = float(world.get("track", {}).get("height_m", 0.0))
    a, b = _rect_axes(yaw)
    for sx, sy in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
        px = cx + sx * hx * a[0] + sy * hy * b[0]
        py = cy + sx * hx * a[1] + sy * hy * b[1]
        if px < -1e-9 or px > W + 1e-9 or py < -1e-9 or py > H + 1e-9:
            raise ValidationError(["vehicle footprint leaves the field at start"])
    for i, ob in enumerate(world.get("obstacles", []) or []):
        ox, oy = float(ob["x"]), float(ob["y"])
        if ob.get("type") in CIRCLE_OBSTACLES:
            r = float(ob["diameter_m"]) / 2.0
            if _circle_obb_overlap((ox, oy), r, (cx, cy), yaw, hx, hy):
                raise ValidationError([f"vehicle footprint overlaps obstacles[{i}] at start"])
        elif ob.get("type") == "box":
            sx, sy = float(ob["size_m"][0]), float(ob["size_m"][1])
            if _obb_overlap((cx, cy), yaw, hx, hy, (ox, oy),
                            float(ob.get("yaw_rad", 0.0)), sx / 2.0, sy / 2.0):
                raise ValidationError([f"vehicle footprint overlaps obstacles[{i}] at start"])



