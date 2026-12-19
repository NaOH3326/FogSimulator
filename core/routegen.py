"""Generic closed-lap route planner for FogSim worlds.

Reads a world's grayscale track image, builds a drivable mask, finds
center-weighted A* segments through user supplied waypoints, smooths the
closed loop and reports length / clearance / curvature stats.  Used by the
web portal route generation panel and callable from tests or tools.
"""

from __future__ import annotations

import heapq
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .geom import CIRCLE_OBSTACLES

MAX_ROUTE_WAYPOINTS = 128
ROUTE_STEP_M = 0.03
ROAD_MAX_GRAY = 232
BASE_SCALE = 100.0
MAX_GRID_CELLS = 700_000
MAX_GRID_SIDE = 1400
OBSTACLE_MARGIN_M = 0.04
DEFAULT_LANE_W = 0.45


class RouteError(ValueError):
    """Raised when a route cannot be planned from the given inputs."""


def _pick_scale(width_m: float, height_m: float) -> float:
    if not (math.isfinite(width_m) and math.isfinite(height_m)) or width_m <= 0 or height_m <= 0:
        raise RouteError("world track dimensions must be positive")
    scale = BASE_SCALE
    longest = max(width_m, height_m)
    if longest * scale > MAX_GRID_SIDE:
        scale = MAX_GRID_SIDE / longest
    area = width_m * height_m
    if area * scale * scale > MAX_GRID_CELLS:
        scale = math.sqrt(MAX_GRID_CELLS / area)
    return max(1.0, scale)


def _world_to_px(x: float, y: float, width_m: float, height_m: float,
                 w_px: int, h_px: int) -> Tuple[int, int]:
    px = int(round(x / width_m * (w_px - 1)))
    py = int(round((1.0 - y / height_m) * (h_px - 1)))
    return max(0, min(w_px - 1, px)), max(0, min(h_px - 1, py))


def _px_to_world(px, py, width_m: float, height_m: float,
                 w_px: int, h_px: int):
    x = px * width_m / max(1, w_px - 1)
    y = (1.0 - py / max(1, h_px - 1)) * height_m
    return x, y


def _exclude_obstacles(mask: np.ndarray, world: Dict[str, Any],
                       width_m: float, height_m: float,
                       w_px: int, h_px: int) -> None:
    obstacles = world.get("obstacles") or []
    if not isinstance(obstacles, list) or not obstacles:
        return
    xs = np.linspace(0.0, width_m, w_px)
    ys = np.linspace(height_m, 0.0, h_px)
    xx, yy = np.meshgrid(xs, ys)
    margin = OBSTACLE_MARGIN_M
    for ob in obstacles:
        if not isinstance(ob, dict):
            continue
        try:
            ox, oy = float(ob["x"]), float(ob["y"])
        except Exception:
            continue
        typ = ob.get("type")
        if typ in CIRCLE_OBSTACLES:
            try:
                r = float(ob["diameter_m"]) / 2.0 + margin
            except Exception:
                continue
            mask[(xx - ox) ** 2 + (yy - oy) ** 2 <= r * r] = False
        elif typ == "box":
            try:
                sx, sy = float(ob["size_m"][0]), float(ob["size_m"][1])
                yaw = float(ob.get("yaw_rad", 0.0))
            except Exception:
                continue
            c, s = math.cos(yaw), math.sin(yaw)
            dx, dy = xx - ox, yy - oy
            lx = c * dx + s * dy
            ly = -s * dx + c * dy
            hit = (np.abs(lx) <= sx / 2.0 + margin) & (np.abs(ly) <= sy / 2.0 + margin)
            mask[hit] = False


def _build_grid(track_path: Path, world: Dict[str, Any],
                exclude_obstacles: bool = True):
    if not track_path.is_file():
        raise RouteError("track.png is missing")
    img = cv2.imread(str(track_path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise RouteError("track.png is not a readable image")
    track = world.get("track") or {}
    width_m = float(track.get("width_m", 0))
    height_m = float(track.get("height_m", 0))
    scale = _pick_scale(width_m, height_m)
    w_px = max(8, int(round(width_m * scale)))
    h_px = max(8, int(round(height_m * scale)))
    interp = cv2.INTER_AREA if (img.shape[1] > w_px or img.shape[0] > h_px) else cv2.INTER_LINEAR
    gray = cv2.resize(img, (w_px, h_px), interpolation=interp)
    mask = (gray < ROAD_MAX_GRAY).astype(np.uint8)
    if mask.any():
        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    mask_bool = mask.astype(bool)
    if exclude_obstacles:
        _exclude_obstacles(mask_bool, world, width_m, height_m, w_px, h_px)
    if int(mask_bool.sum()) < max(32, int(w_px * h_px * 0.001)):
        raise RouteError("could not find a drivable track area in track.png")
    dt = cv2.distanceTransform(mask_bool.astype(np.uint8), cv2.DIST_L2, 5)
    return mask_bool, dt, scale, w_px, h_px, width_m, height_m


def _snap_to_road(mask: np.ndarray, dt: np.ndarray,
                  x: float, y: float, scale: float,
                  width_m: float, height_m: float,
                  w_px: int, h_px: int,
                  radius_m: float = 0.25) -> Tuple[int, int]:
    px, py = _world_to_px(x, y, width_m, height_m, w_px, h_px)
    r = max(3, int(math.ceil(radius_m * scale)))
    best = None
    for dy in range(-r, r + 1):
        yy = py + dy
        if yy < 0 or yy >= h_px:
            continue
        for dx in range(-r, r + 1):
            xx = px + dx
            if xx < 0 or xx >= w_px or not mask[yy, xx]:
                continue
            d_w = math.hypot(dx, dy) / scale
            score = d_w + 0.25 * max(0.0, 0.20 - dt[yy, xx] / scale)
            if best is None or score < best[0]:
                best = (score, xx, yy)
    if best is None:
        raise RouteError(
            f"waypoint ({x:.2f}, {y:.2f}) is not on the drivable track")
    return best[1], best[2]


def _astar(mask: np.ndarray, dt: np.ndarray, start: Tuple[int, int],
           goal: Tuple[int, int], scale: float,
           lane_w: float) -> List[Tuple[int, int]]:
    h_px, w_px = mask.shape
    sx, sy = start
    gx, gy = goal
    if start == goal:
        return [start]
    clear = max(0.5 * lane_w * scale, 1.0)

    def cell_pen(px: int, py: int) -> float:
        c = float(dt[py, px])
        v = max(0.0, 1.0 - c / clear)
        return 1.0 + 10.0 * v * v

    n = h_px * w_px
    start_i = sy * w_px + sx
    goal_i = gy * w_px + gx
    gscore = np.full(n, np.inf, dtype=np.float64)
    came = np.full(n, -1, dtype=np.int32)
    closed = bytearray(n)
    gscore[start_i] = 0.0
    open_h: List[Tuple[float, int]] = [(0.0, start_i)]
    steps = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
             (1, 1, 1.41421356), (1, -1, 1.41421356),
             (-1, 1, 1.41421356), (-1, -1, 1.41421356))
    found = False
    while open_h:
        _, cur = heapq.heappop(open_h)
        if closed[cur]:
            continue
        if cur == goal_i:
            found = True
            break
        closed[cur] = 1
        cy, cx = divmod(cur, w_px)
        cg = gscore[cur]
        pc = cell_pen(cx, cy)
        for dx, dy, step in steps:
            nx, ny = cx + dx, cy + dy
            if nx < 0 or ny < 0 or nx >= w_px or ny >= h_px:
                continue
            if not mask[ny, nx]:
                continue
            ni = ny * w_px + nx
            if closed[ni]:
                continue
            ng = cg + step * 0.5 * (pc + cell_pen(nx, ny))
            if ng < gscore[ni]:
                gscore[ni] = ng
                came[ni] = cur
                h = math.hypot(gx - nx, gy - ny)
                heapq.heappush(open_h, (ng + h, ni))
    if not found:
        raise RouteError("no drivable path between waypoints")
    path = [goal_i]
    cur = goal_i
    while cur != start_i:
        cur = int(came[cur])
        if cur < 0:
            raise RouteError("no drivable path between waypoints")
        path.append(cur)
    path.reverse()
    return [(i % w_px, i // w_px) for i in path]


def _resample_closed(pts, step: float = 0.02):
    p = np.asarray(pts, dtype=np.float64)
    closed = np.vstack([p, p[:1]])
    seg = np.hypot(np.diff(closed[:, 0]), np.diff(closed[:, 1]))
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    if total <= 1e-9:
        raise RouteError("route has zero length")
    n = max(16, int(round(total / step)))
    targets = np.linspace(0.0, total, n, endpoint=False)
    out = np.empty((n, 2), dtype=np.float64)
    for i, s in enumerate(targets):
        k = int(np.searchsorted(cum, s, side="right") - 1)
        k = max(0, min(k, len(p) - 1))
        t = (s - cum[k]) / max(seg[k], 1e-12)
        out[i] = closed[k] * (1.0 - t) + closed[k + 1] * t
    return out, total


def _smooth_closed(pts, rounds: int = 2):
    p = np.asarray(pts, dtype=np.float64)
    w = np.array([1.0, 4.0, 6.0, 4.0, 1.0]) / 16.0
    for _ in range(rounds):
        acc = np.zeros_like(p)
        for k, wk in enumerate(w):
            acc += wk * np.roll(p, k - 2, axis=0)
        p = acc
    return p


def _curvature_array(route, h: float = 0.18):
    n = len(route)
    seg = np.hypot(np.diff(route[:, 0]), np.diff(route[:, 1]))
    step = float(seg.mean()) if n else 0.03
    ip = max(1, int(round(h / max(step, 1e-6))))
    p0 = np.roll(route, ip, axis=0)
    p2 = np.roll(route, -ip, axis=0)
    v1 = route - p0
    v2 = p2 - route
    cross = v1[:, 0] * v2[:, 1] - v1[:, 1] * v2[:, 0]
    n1 = np.hypot(v1[:, 0], v1[:, 1])
    n2 = np.hypot(v2[:, 0], v2[:, 1])
    n0 = np.hypot(p2[:, 0] - p0[:, 0], p2[:, 1] - p0[:, 1])
    den = n1 * n2 * n0
    ks = np.zeros(n)
    good = den > 1e-9
    ks[good] = 2.0 * cross[good] / den[good]
    return ks


def _min_curvature_smooth(route, dt: np.ndarray, scale: float,
                          width_m: float, height_m: float,
                          w_px: int, h_px: int,
                          target: float = 2.35, iters: int = 800,
                          min_clear: float = 0.09):
    p = np.asarray(route, dtype=np.float64).copy()
    for it in range(iters):
        ks = _curvature_array(p, h=0.18)
        over = np.abs(ks) - target
        w = np.clip(over / 1.0, 0.0, 1.0)
        if w.max() <= 0.0:
            break
        ws = np.maximum(w, 0.5 * (np.roll(w, 1) + np.roll(w, -1)))
        lap = 0.5 * (np.roll(p, 1, axis=0) + np.roll(p, -1, axis=0)) - p
        p = p + 0.35 * ws[:, None] * lap
        if it % 20 == 0:
            px = np.clip(np.rint(p[:, 0] / width_m * (w_px - 1)).astype(int),
                         1, w_px - 2)
            py = np.clip(np.rint((1.0 - p[:, 1] / height_m) * (h_px - 1)).astype(int),
                         1, h_px - 2)
            low = dt[py, px] / scale < min_clear
            if np.any(low):
                gx = dt[py, px + 1] - dt[py, px - 1]
                gy = dt[py + 1, px] - dt[py - 1, px]
                mag = np.hypot(gx, gy)
                coeff = np.where(low & (mag > 1e-9),
                                 np.minimum(0.004, mag * 0.5) / np.maximum(mag, 1e-9),
                                 0.0)
                p[:, 0] += gx * coeff
                p[:, 1] -= gy * coeff
    return p


def parse_waypoints(raw: Any, width_m: float, height_m: float) -> List[Tuple[float, float]]:
    """Validate waypoint list: 2..MAX points inside the world field."""
    if not isinstance(raw, (list, tuple)):
        raise RouteError("waypoints must be a list of [x, y] pairs")
    if not (2 <= len(raw) <= MAX_ROUTE_WAYPOINTS):
        raise RouteError(f"need 2..{MAX_ROUTE_WAYPOINTS} route waypoints")
    out: List[Tuple[float, float]] = []
    for i, item in enumerate(raw):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise RouteError(f"waypoint {i + 1} must be [x, y]")
        try:
            x, y = float(item[0]), float(item[1])
        except Exception:
            raise RouteError(f"waypoint {i + 1} must be numeric")
        if not (math.isfinite(x) and math.isfinite(y)):
            raise RouteError(f"waypoint {i + 1} must be finite")
        if not (0.0 <= x <= width_m and 0.0 <= y <= height_m):
            raise RouteError(f"waypoint {i + 1} is outside the field")
        out.append((x, y))
    return out


def plan_route(track_path: Path, world: Dict[str, Any],
               waypoints: Sequence[Sequence[float]]) -> Dict[str, Any]:
    """Plan a closed route through ``waypoints`` on ``track.png``."""
    track_path = Path(track_path)
    track = world.get("track") or {}
    width_m = float(track.get("width_m", 0))
    height_m = float(track.get("height_m", 0))
    wps = parse_waypoints(waypoints, width_m, height_m)
    lane_w = float(track.get("lane_width_m", DEFAULT_LANE_W) or DEFAULT_LANE_W)
    lane_w = max(0.15, min(2.0, lane_w))

    mask, dt, scale, w_px, h_px, width_m, height_m = _build_grid(track_path, world)
    snapped: List[Tuple[int, int]] = []
    kept_wps: List[Tuple[float, float]] = []
    for i, (x, y) in enumerate(wps):
        try:
            px, py = _snap_to_road(mask, dt, x, y, scale, width_m, height_m, w_px, h_px)
        except RouteError as exc:
            raise RouteError(f"waypoint {i + 1}: {exc}") from exc
        if snapped and (px, py) == snapped[-1]:
            continue
        snapped.append((px, py))
        kept_wps.append((x, y))
    if len(snapped) < 2:
        raise RouteError("need at least two distinct waypoints on the track")

    all_px: List[Tuple[int, int]] = []
    count = len(snapped)
    for i in range(count):
        a = snapped[i]
        b = snapped[(i + 1) % count]
        try:
            seg = _astar(mask, dt, a, b, scale, lane_w)
        except RouteError as exc:
            raise RouteError(
                f"cannot connect waypoint {i + 1} to waypoint {(i + 1) % count + 1}: {exc}"
            ) from exc
        if all_px and seg and seg[0] == all_px[-1]:
            seg = seg[1:]
        all_px.extend(seg)
    if len(all_px) < 3:
        raise RouteError("route is too short")

    world_px = [_px_to_world(px, py, width_m, height_m, w_px, h_px)
                for px, py in all_px]
    dense, _ = _resample_closed(world_px, step=0.02)
    dense = _smooth_closed(dense, rounds=4)
    route, total = _resample_closed(dense, step=ROUTE_STEP_M)
    route = _min_curvature_smooth(
        route, dt, scale, width_m, height_m, w_px, h_px,
        min_clear=min(0.09, 0.2 * lane_w))
    route, total = _resample_closed(route, step=ROUTE_STEP_M)

    # Rotate so index 0 is the snapped first waypoint; keep the user's first
    # waypoint as the exact start when it already lies on drivable track.
    s0 = _px_to_world(snapped[0][0], snapped[0][1], width_m, height_m, w_px, h_px)
    d0 = np.hypot(route[:, 0] - s0[0], route[:, 1] - s0[1])
    route = np.roll(route, -int(np.argmin(d0)), axis=0)
    raw0 = kept_wps[0]
    p0x, p0y = _world_to_px(raw0[0], raw0[1], width_m, height_m, w_px, h_px)
    if mask[p0y, p0x] and math.hypot(raw0[0] - s0[0], raw0[1] - s0[1]) <= 0.25:
        route[0] = np.array(raw0, dtype=np.float64)
    else:
        route[0] = np.array(s0, dtype=np.float64)

    px = np.clip(np.rint(route[:, 0] / width_m * (w_px - 1)).astype(int), 0, w_px - 1)
    py = np.clip(np.rint((1.0 - route[:, 1] / height_m) * (h_px - 1)).astype(int), 0, h_px - 1)
    clearance = dt[py, px] / scale
    min_clear = float(clearance.min()) if len(clearance) else 0.0
    ks = _curvature_array(route, h=0.20)
    max_k = float(np.abs(ks).max()) if len(ks) else 0.0
    warnings: List[str] = []
    if min_clear < 0.08:
        warnings.append("route passes close to the track edge")

    points = [[round(float(x), 4), round(float(y), 4)] for x, y in route]
    result = {
        "closed": True,
        "length_m": round(float(total), 3),
        "points": points,
        "waypoints": [[round(float(x), 4), round(float(y), 4)] for x, y in kept_wps],
        "stats": {
            "points": len(points),
            "min_road_clearance_m": round(min_clear, 3),
            "max_curvature_1_m": round(max_k, 3),
        },
        "warnings": warnings,
    }
    return result


def render_route_preview(track_path: Path, world: Dict[str, Any],
                         route: Dict[str, Any], max_width: int = 1200) -> bytes:
    """Render a route overlay on the track image and return PNG bytes."""
    img = cv2.imread(str(track_path), cv2.IMREAD_COLOR)
    if img is None:
        raise RouteError("track.png is not a readable image")
    track = world.get("track") or {}
    width_m = float(track.get("width_m", 0))
    height_m = float(track.get("height_m", 0))
    if width_m <= 0 or height_m <= 0:
        raise RouteError("world track dimensions must be positive")
    ih, iw = img.shape[:2]
    thick = max(2, int(round(iw / 450.0)))
    radius = max(4, int(round(iw / 200.0)))

    # Obstacles (outline) for context.
    for ob in world.get("obstacles") or []:
        if not isinstance(ob, dict):
            continue
        try:
            ox, oy = float(ob["x"]), float(ob["y"])
        except Exception:
            continue
        if ob.get("type") in ("barrel", "pedestrian"):
            r = float(ob.get("diameter_m", 0.3)) / 2.0
            cx, cy = ox / width_m * (iw - 1), (1.0 - oy / height_m) * (ih - 1)
            rx = max(2, int(round(r / width_m * iw)))
            ry = max(2, int(round(r / height_m * ih)))
            cv2.ellipse(img, (int(round(cx)), int(round(cy))), (rx, ry),
                        0, 0, 360, (110, 110, 255), thick)
        elif ob.get("type") == "box":
            try:
                sx, sy = float(ob["size_m"][0]), float(ob["size_m"][1])
                yaw = float(ob.get("yaw_rad", 0.0))
            except Exception:
                continue
            c, s = math.cos(yaw), math.sin(yaw)
            corners = []
            for lx, ly in ((-sx / 2, -sy / 2), (sx / 2, -sy / 2),
                           (sx / 2, sy / 2), (-sx / 2, sy / 2)):
                wx = ox + c * lx - s * ly
                wy = oy + s * lx + c * ly
                corners.append((int(round(wx / width_m * (iw - 1))),
                                int(round((1.0 - wy / height_m) * (ih - 1)))))
            cv2.polylines(img, [np.array(corners, dtype=np.int32)],
                          True, (110, 110, 255), thick)

    pts = route.get("points") or []
    if len(pts) >= 2:
        arr = np.array([
            [int(round(float(x) / width_m * (iw - 1))),
             int(round((1.0 - float(y) / height_m) * (ih - 1)))]
            for x, y in pts
        ], dtype=np.int32)
        cv2.polylines(img, [arr], True, (255, 209, 102), thick, cv2.LINE_AA)
        cv2.circle(img, (int(arr[0, 0]), int(arr[0, 1])), radius,
                   (80, 255, 120), -1)
        for x, y in route.get("waypoints") or []:
            px = int(round(float(x) / width_m * (iw - 1)))
            py = int(round((1.0 - float(y) / height_m) * (ih - 1)))
            cv2.circle(img, (px, py), max(3, radius // 2), (255, 160, 255), -1)
    if iw > max_width:
        scale = float(max_width) / iw
        img = cv2.resize(img, (max_width, max(1, int(round(ih * scale)))),
                         interpolation=cv2.INTER_AREA)
    ok, enc = cv2.imencode(".png", img)
    if not ok:
        raise RouteError("failed to encode route preview")
    return enc.tobytes()


def render_route_header(route: Dict[str, Any], name: Optional[str] = None) -> str:
    """Render a route as a self-contained C header with standard symbols.

    The generated header exposes ``FOGSIM_ROUTE_NAME``, ``FOGSIM_ROUTE_LENGTH_M``,
    ``FOGSIM_ROUTE_N`` and the closed-loop coordinate arrays
    ``FOGSIM_ROUTE_X`` / ``FOGSIM_ROUTE_Y``.
    """
    if not isinstance(route, dict):
        raise RouteError("route must be an object")
    pts = route.get("points")
    if not isinstance(pts, list) or len(pts) < 3:
        raise RouteError("route has no usable points")
    xs: List[float] = []
    ys: List[float] = []
    for i, p in enumerate(pts):
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise RouteError(f"route point {i + 1} is invalid")
        try:
            x, y = float(p[0]), float(p[1])
        except Exception:
            raise RouteError(f"route point {i + 1} is invalid")
        if not (math.isfinite(x) and math.isfinite(y)):
            raise RouteError(f"route point {i + 1} is invalid")
        xs.append(x)
        ys.append(y)

    route_name = str(name if name is not None else (route.get("id") or "route"))
    safe = re.sub(r"[^A-Za-z0-9_]+", "_", route_name).strip("_").upper() or "ROUTE"
    if safe[0].isdigit():
        safe = "R_" + safe
    guard = f"FOGSIM_ROUTE_{safe}_H"
    cname = route_name.replace("\\", "\\\\").replace('"', '\\"')
    try:
        length = float(route.get("length_m")) if route.get("length_m") is not None else 0.0
    except Exception:
        length = 0.0
    if not math.isfinite(length):
        length = 0.0

    def _array(name_c: str, values: List[float]) -> str:
        lines = [
            f"static const float {name_c}[FOGSIM_ROUTE_N] = {{"
        ]
        chunk = 12
        for i in range(0, len(values), chunk):
            part = ", ".join(f"{v:.4f}f" for v in values[i:i + chunk])
            if i + chunk < len(values):
                part += ","
            lines.append("  " + part)
        lines.append("};")
        return "\n".join(lines)

    out = [
        f"/* Auto-generated by FogSim from worlds/{cname}/route.json. Do not edit. */",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        f'#define FOGSIM_ROUTE_NAME "{cname}"',
        f"#define FOGSIM_ROUTE_CLOSED 1",
        f"#define FOGSIM_ROUTE_LENGTH_M {length:.4f}f",
        f"#define FOGSIM_ROUTE_N {len(xs)}",
        "",
        _array("FOGSIM_ROUTE_X", xs),
        "",
        _array("FOGSIM_ROUTE_Y", ys),
        "",
        "#endif",
        "",
    ]
    return "\n".join(out)




