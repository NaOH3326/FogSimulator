"""Worker post-processing: BGRA->RGB888, convex fog white-out, OSD overlay.

Writes the processed camera slot from the raw slot; handles epoch/valid so a
reset masks the snapshot (GET_FB -> NO_FRAME) until a new raw frame arrives.
"""

from __future__ import annotations

import math
import threading
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from . import frames
from .state import Frame, FrameMeta, FMT_RGB888, StateBuffer


def bgra_to_rgb(pixels: bytes, width: int, height: int) -> np.ndarray:
    arr = np.frombuffer(pixels, dtype=np.uint8)
    if arr.size != width * height * 4:
        raise ValueError("raw BGRA payload size mismatch")
    bgra = arr.reshape(height, width, 4)
    return np.ascontiguousarray(bgra[:, :, [2, 1, 0]])


def point_in_convex_polygon(poly: Sequence[Sequence[float]], x: float, y: float,
                            eps: float = 1e-9) -> bool:
    """Convex polygon test including boundary (winding agnostic)."""
    n = len(poly)
    if n < 3:
        return False
    sign = 0
    for i in range(n):
        x1, y1 = float(poly[i][0]), float(poly[i][1])
        x2, y2 = float(poly[(i + 1) % n][0]), float(poly[(i + 1) % n][1])
        cross = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
        if abs(cross) <= eps:
            continue
        s = 1 if cross > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


def camera_fogged(world: Dict[str, Any], car_pose: Tuple[float, float, float],
                  mount: Tuple[float, float, float, float]) -> bool:
    polys = world.get("track", {}).get("fog_polygons", []) or []
    if not polys:
        return False
    cx, cy = frames.camera_ground_point(car_pose[0], car_pose[1], car_pose[2],
                                        mount[0], mount[1])
    return any(point_in_convex_polygon(p, cx, cy) for p in polys)


def _ray_circle(ox: float, oy: float, dx: float, dy: float,
                cx: float, cy: float, r: float) -> Optional[float]:
    fx, fy = ox - cx, oy - cy
    a = dx * dx + dy * dy
    b = 2 * (fx * dx + fy * dy)
    c = fx * fx + fy * fy - r * r
    disc = b * b - 4 * a * c
    if disc < 0 or a <= 1e-15:
        return None
    sq = math.sqrt(disc)
    t1 = (-b - sq) / (2 * a)
    t2 = (-b + sq) / (2 * a)
    if t1 >= 0:
        return t1
    if t2 >= 0:
        return t2
    return None


def _ray_box(ox: float, oy: float, dx: float, dy: float, cx: float, cy: float,
             yaw: float, sx: float, sy: float) -> Optional[float]:
    c, s = math.cos(-yaw), math.sin(-yaw)
    lx, ly = c * (ox - cx) - s * (oy - cy), s * (ox - cx) + c * (oy - cy)
    ldx, ldy = c * dx - s * dy, s * dx + c * dy
    hx, hy = sx / 2.0, sy / 2.0
    tmin, tmax = -math.inf, math.inf
    for o, d, h in ((lx, ldx, hx), (ly, ldy, hy)):
        if abs(d) < 1e-15:
            if o < -h or o > h:
                return None
        else:
            t1, t2 = (-h - o) / d, (h - o) / d
            if t1 > t2:
                t1, t2 = t2, t1
            tmin, tmax = max(tmin, t1), min(tmax, t2)
            if tmin > tmax:
                return None
    if tmax < 0:
        return None
    return tmin if tmin >= 0 else tmax


def raycast_obstacles(world: Dict[str, Any], ox: float, oy: float,
                      angle: float, max_range: float) -> Optional[Tuple[float, float]]:
    dx, dy = math.cos(angle), math.sin(angle)
    best: Optional[float] = None
    for ob in world.get("obstacles", []) or []:
        t = None
        if ob.get("type") == "barrel":
            t = _ray_circle(ox, oy, dx, dy, float(ob["x"]), float(ob["y"]),
                            float(ob["diameter_m"]) / 2.0)
        elif ob.get("type") == "box":
            sx, sy = ob["size_m"][0], ob["size_m"][1]
            t = _ray_box(ox, oy, dx, dy, float(ob["x"]), float(ob["y"]),
                         float(ob.get("yaw_rad", 0.0)), float(sx), float(sy))
        if t is not None and 0 <= t <= max_range:
            if best is None or t < best:
                best = t
    if best is None:
        return None
    return (ox + best * dx, oy + best * dy)


def compute_osd_pixels(world: Dict[str, Any], vehicle: Dict[str, Any],
                       car_pose: Tuple[float, float, float]) -> List[Tuple[int, int]]:
    osd = {**{"enabled": False, "range_m": 1.5, "scan_angles": 60}, **vehicle.get("osd", {})}
    if not osd.get("enabled"):
        return []
    cam = vehicle.get("sensors", {}).get("camera", {})
    width = int(cam.get("width", 640))
    height = int(cam.get("height", 480))
    hfov = math.radians(float(cam.get("fov_deg", 60.0)))
    mount_cfg = cam.get("mount", {})
    mx = float(mount_cfg.get("x_m", 0.12))
    my = float(mount_cfg.get("y_m", 0.0))
    mz = float(mount_cfg.get("z_m", 0.16))
    pitch_deg = float(mount_cfg.get("pitch_deg", 0.0))
    intr = frames.CameraIntrinsics(width, height, hfov)
    n = max(1, min(720, int(osd.get("scan_angles", 60))))
    max_range = float(osd.get("range_m", 1.5))
    out: List[Tuple[int, int]] = []
    for i in range(n):
        off = 0.0 if n == 1 else -hfov / 2.0 + hfov * i / (n - 1)
        hit = raycast_obstacles(world, car_pose[0], car_pose[1],
                                car_pose[2] + off, max_range)
        if hit is None:
            continue
        u, v, depth = frames.project_camera_point_ex(
            (hit[0], hit[1], mz), car_pose, (mx, my, mz, pitch_deg), intr)
        if depth <= 0:
            continue
        px, py = int(round(u)), int(round(v))
        if 0 <= px < width and 0 <= py < height:
            out.append((px, py))
    return out


def _draw_dots(rgb: np.ndarray, pixels: Iterable[Tuple[int, int]],
               color: Sequence[int], radius: int = 1) -> None:
    h, w = rgb.shape[0], rgb.shape[1]
    col = np.array([int(c) for c in color], dtype=np.uint8)
    for x, y in pixels:
        x0, x1 = max(0, x - radius), min(w, x + radius + 1)
        y0, y1 = max(0, y - radius), min(h, y + radius + 1)
        if x0 < x1 and y0 < y1:
            rgb[y0:y1, x0:x1, :] = col


def process_raw_frame(raw: Frame, world: Dict[str, Any], vehicle: Dict[str, Any]) -> np.ndarray:
    w, h = raw.meta.width, raw.meta.height
    rgb = bgra_to_rgb(raw.pixels, w, h)
    pose = (raw.meta.pose_x, raw.meta.pose_y, raw.meta.pose_yaw)
    cam = vehicle.get("sensors", {}).get("camera", {})
    mount_cfg = cam.get("mount", {})
    mount = (float(mount_cfg.get("x_m", 0.12)), float(mount_cfg.get("y_m", 0.0)),
             float(mount_cfg.get("z_m", 0.16)), float(mount_cfg.get("pitch_deg", 0.0)))
    if camera_fogged(world, pose, mount):
        rgb[:, :, :] = 255
    osd_pixels = compute_osd_pixels(world, vehicle, pose)
    if osd_pixels:
        osd = {**{"color_rgb": [255, 0, 0]}, **vehicle.get("osd", {})}
        _draw_dots(rgb, osd_pixels, osd.get("color_rgb", [255, 0, 0]))
    return rgb


class PostProcessor:
    """Runs in a background thread; sole writer of the processed frame slot."""

    def __init__(self, state_path: str, world: Dict[str, Any], vehicle: Dict[str, Any],
                 poll_s: float = 0.005):
        self.state_path = state_path
        self.world = world
        self.vehicle = vehicle
        self.poll_s = poll_s
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.processed_epoch = 0
        self.processed_seq: Optional[int] = 0
        self.last_version = -1
        self.error: Optional[str] = None

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="fogsim-postproc", daemon=True)
        self._thread.start()

    def step_once(self, buf: StateBuffer) -> bool:
        version = buf.raw.version()
        raw = buf.raw.read()
        m = raw.meta
        if m.epoch != self.processed_epoch or not m.valid:
            if m.epoch != self.processed_epoch or self.processed_seq != 0:
                buf.processed.write(FrameMeta(
                    epoch=m.epoch, seq=0, capture_ns=0, width=buf.layout.proc_w,
                    height=buf.layout.proc_h, format=FMT_RGB888, valid=0, bytes=0), b"")
                self.processed_epoch = m.epoch
                self.processed_seq = 0
                self.last_version = version
                return True
            return False
        if version == self.last_version and m.seq == self.processed_seq:
            return False
        rgb = process_raw_frame(raw, self.world, self.vehicle)
        meta = FrameMeta(
            epoch=m.epoch, seq=m.seq, capture_ns=m.capture_ns,
            width=m.width, height=m.height, format=FMT_RGB888, valid=1,
            pose_x=m.pose_x, pose_y=m.pose_y, pose_yaw=m.pose_yaw,
            bytes=int(rgb.size))
        buf.processed.write(meta, rgb.tobytes())
        self.processed_epoch = m.epoch
        self.processed_seq = m.seq
        self.last_version = version
        return True

    def run(self) -> None:
        try:
            with StateBuffer.open(self.state_path) as buf:
                while not self._stop.is_set():
                    did = False
                    try:
                        did = self.step_once(buf)
                    except Exception as exc:
                        self.error = f"{type(exc).__name__}: {exc}"
                    if not did:
                        self._stop.wait(self.poll_s)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"

