"""Worker camera pipeline: BGRA->RGB888 sensor image + envconfig perturbations.

The ``processed`` slot carries the *real* full-resolution camera image plus
optional envconfig disturbances (no OSD / simulator overlays). ``world.json``
``track.fog_polygons`` act as zero-visibility fog zones: when the camera ground
point lies inside any polygon the whole camera frame is pure white (Free View
is never affected). The ``fb`` JPEG slot is generated from the same image
according to the latest ``cam_init`` request (resize / grayscale / quality
cap). Legacy OSD raycasting helpers remain for compatibility/tests only.
"""

from __future__ import annotations

import math
import threading
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from . import frames
from .envconfig import resolve_envconfig
from .state import (
    FB_CAPACITY, FMT_JPEG, FMT_RGB888, MODE_GRAY, CamConfig, Frame, FrameMeta,
    StateBuffer, StateBufferBusy,
)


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


def apply_camera_fog(rgb: np.ndarray, env: Dict[str, Any],
                     vehicle: Optional[Dict[str, Any]] = None) -> np.ndarray:
    """Depth-approximated optical fog for the onboard camera only.

    Webots' global ``Fog`` node also fogs the supervisor Free View, which makes
    zoomed-out debugging unusable. Fog is therefore applied here on the real
    camera image (processed/FB slots), leaving the Free View slot untouched.
    Distance is estimated by intersecting each camera ray with the ground
    plane; rays above the horizon are treated as fully attenuated.
    """
    fog = env.get("fog", {})
    if not fog.get("enabled"):
        return rgb
    vis = float(fog.get("visibility_m", 10.0))
    if vis <= 0.0:
        return rgb
    fog_type = str(fog.get("fog_type", "EXPONENTIAL2"))
    color = np.asarray(fog.get("color_rgb", [235, 240, 245]), dtype=np.float32)
    color = np.clip(color, 0.0, 255.0)
    h, w = rgb.shape[:2]
    if h <= 0 or w <= 0:
        return rgb

    cam_cfg = (vehicle or {}).get("sensors", {}).get("camera", {}) if vehicle else {}
    mount = cam_cfg.get("mount", {}) if isinstance(cam_cfg, dict) else {}
    hfov = math.radians(float(cam_cfg.get("fov_deg", 60.0)))
    pitch = math.radians(float(mount.get("pitch_deg", 0.0)))
    cam_h = max(0.001, float(mount.get("z_m", 0.16)))
    # Estimate at reduced resolution; fog is smooth and this keeps 720p cheap.
    scale = max(1, int(math.ceil(max(w / 640.0, h / 360.0))))
    fw, fh = max(2, (w + scale - 1) // scale), max(2, (h + scale - 1) // scale)
    f = (fw * 0.5) / math.tan(hfov * 0.5)
    # Pixel rays in camera frame: +X forward, +Y left, +Z up. Match
    # worker.frames.project_camera_point_ex's u/v sign conventions.
    u = (np.arange(fw, dtype=np.float32) + 0.5 - fw * 0.5)
    v = (np.arange(fh, dtype=np.float32) + 0.5 - fh * 0.5)
    left = -(u / f)[None, :]
    v_over_f = (v / f)[:, None]
    cp, sp = math.cos(pitch), math.sin(pitch)
    # Convert camera-local (forward=1, up=-v/f) to car frame (fwd, up=up).
    fwd = (cp + v_over_f * sp).astype(np.float32)
    up = (sp - v_over_f * cp).astype(np.float32)
    down = -up
    ray_len = np.sqrt(fwd * fwd + left * left + up * up)
    # For downward rays: t = cam_height / down; Euclidean distance = t * |ray|.
    safe_down = np.where(down > 1e-5, down, 1e-5)
    dist = np.where(down > 1e-5, (cam_h / safe_down) * ray_len, 1e6).astype(np.float32)
    t = np.clip(dist / vis, 0.0, 1.0)
    if fog_type == "LINEAR":
        factor = t
    elif fog_type == "EXPONENTIAL":
        k = 3.0
        factor = (1.0 - np.exp(-k * t)) / (1.0 - math.exp(-k))
    else:  # EXPONENTIAL2
        k = 3.0
        factor = (1.0 - np.exp(-(k * t) * (k * t))) / (1.0 - math.exp(-(k * k)))
    factor = np.clip(factor, 0.0, 1.0).astype(np.float32)
    if (fh, fw) != (h, w):
        factor = cv2.resize(factor, (w, h), interpolation=cv2.INTER_LINEAR)
    factor = factor[:, :, None]
    out = rgb.astype(np.float32) * (1.0 - factor) + color[None, None, :] * factor
    return np.clip(out, 0.0, 255.0).astype(np.uint8)


def apply_camera_env(rgb: np.ndarray, env: Dict[str, Any], epoch: int,
                     seq: int, capture_ns: int) -> Optional[np.ndarray]:
    """Apply envconfig camera/lighting sensor disturbances deterministically.

    Returns None when the frame is dropped (camera.dropout_prob).
    """
    cam = env.get("camera", {})
    light = env.get("lighting", {})
    p_drop = float(cam.get("dropout_prob", 0.0))
    ev = float(light.get("exposure_ev", 0.0)) + float(cam.get("exposure_ev", 0.0))
    hz = float(light.get("flicker_hz", 0.0))
    depth = float(light.get("flicker_depth", 0.0))
    tint = light.get("tint_rgb", [1.0, 1.0, 1.0])
    t0, t1, t2 = float(tint[0]), float(tint[1]), float(tint[2])
    gamma = float(cam.get("gamma", 1.0))
    blur = float(cam.get("blur_sigma_px", 0.0))
    mlen = float(cam.get("motion_blur_length_px", 0.0))
    sigma = float(cam.get("noise_gaussian_sigma", 0.0))
    sp = float(cam.get("salt_pepper_prob", 0.0))
    if (p_drop <= 0.0 and abs(ev) < 1e-12 and not (hz > 0.0 and depth > 0.0)
            and abs(t0 - 1.0) < 1e-9 and abs(t1 - 1.0) < 1e-9
            and abs(t2 - 1.0) < 1e-9 and abs(gamma - 1.0) < 1e-9
            and blur <= 0.0 and mlen < 2.0 and sigma <= 0.0 and sp <= 0.0):
        return rgb
    seed = int(env.get("seed", 0) or 0)
    rng = np.random.default_rng(
        (seed * 2654435761 + int(epoch) * 1000003 + int(seq) * 7919) & 0xFFFFFFFF)
    if p_drop > 0.0 and rng.random() < p_drop:
        return None
    img = rgb.astype(np.float32)
    gain = 2.0 ** ev
    if hz > 0.0 and depth > 0.0:
        t = float(capture_ns) / 1e9
        gain *= max(0.0, 1.0 + depth * 0.5 * math.sin(2.0 * math.pi * hz * t))
    img *= gain
    img *= np.array([t0, t1, t2], dtype=np.float32)
    if abs(gamma - 1.0) > 1e-9:
        np.clip(img, 0.0, 255.0, out=img)
        img = 255.0 * np.power(img / 255.0, 1.0 / gamma)
    if blur > 0.0:
        img = cv2.GaussianBlur(img, (0, 0), sigmaX=blur, sigmaY=blur,
                               borderType=cv2.BORDER_REFLECT)
    if mlen >= 2.0:
        n = max(2, min(101, int(round(mlen))))
        kernel = np.zeros((n, n), dtype=np.float32)
        c = (n - 1) / 2.0
        ang = math.radians(float(cam.get("motion_blur_angle_deg", 0.0)))
        for t in np.linspace(-c, c, max(2, n)):
            x = int(round(c + t * math.cos(ang)))
            y = int(round(c + t * math.sin(ang)))
            if 0 <= x < n and 0 <= y < n:
                kernel[y, x] = 1.0
        s = float(kernel.sum())
        if s > 0.0:
            img = cv2.filter2D(img, -1, kernel / s, borderType=cv2.BORDER_REFLECT)
    if sigma > 0.0:
        img = img + rng.normal(0.0, sigma, img.shape).astype(np.float32)
    if sp > 0.0:
        r = rng.random(img.shape[:2])
        img[r < sp * 0.5] = 0.0
        img[r > 1.0 - sp * 0.5] = 255.0
    return np.clip(img, 0.0, 255.0).astype(np.uint8)


def process_raw_frame(raw: Frame, world: Optional[Dict[str, Any]] = None,
                      vehicle: Optional[Dict[str, Any]] = None,
                      envconfig: Optional[Dict[str, Any]] = None) -> Optional[np.ndarray]:
    """Return the real camera image for one raw frame (None if dropped)."""
    w, h = raw.meta.width, raw.meta.height
    rgb = bgra_to_rgb(raw.pixels, w, h)
    if world is not None:
        polys = world.get("track", {}).get("fog_polygons") or []
        if polys:
            cam_cfg = (vehicle or {}).get("sensors", {}).get("camera", {}) \
                if vehicle else {}
            mount_cfg = cam_cfg.get("mount", {}) if isinstance(cam_cfg, dict) else {}
            mount = (float(mount_cfg.get("x_m", 0.0)),
                     float(mount_cfg.get("y_m", 0.0)),
                     float(mount_cfg.get("z_m", 0.16)),
                     float(mount_cfg.get("pitch_deg", 0.0)))
            m = raw.meta
            pose = (float(m.pose_x), float(m.pose_y), float(m.pose_yaw))
            if camera_fogged(world, pose, mount):
                return np.full((h, w, 3), 255, dtype=np.uint8)
    env = resolve_envconfig(envconfig)
    rgb = apply_camera_fog(rgb, env, vehicle)
    return apply_camera_env(rgb, env, raw.meta.epoch, raw.meta.seq,
                            raw.meta.capture_ns)


def encode_camera_fb(rgb: np.ndarray, width: int, height: int, mode: int,
                     quality: int, quality_cap: int = 100
                     ) -> Tuple[bytes, int, int, int, int]:
    """Resize / grayscale / JPEG-encode the real camera image for GET_FB."""
    img = rgb
    h, w = img.shape[:2]
    tw, th = int(width), int(height)
    if tw <= 0 or th <= 0:
        tw, th = w, h
    if (w, h) != (tw, th):
        interp = cv2.INTER_AREA if (tw < w or th < h) else cv2.INTER_LINEAR
        img = cv2.resize(img, (tw, th), interpolation=interp)
    if int(mode) == MODE_GRAY:
        enc_img = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    else:
        # OpenCV JPEG encoder expects BGR; camera pixels are RGB.
        enc_img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    out_h, out_w = enc_img.shape[:2]
    q = max(1, min(100, int(quality), int(quality_cap)))
    jpg = b""
    while q >= 1:
        ok, enc = cv2.imencode(".jpg", enc_img, [int(cv2.IMWRITE_JPEG_QUALITY), q])
        if ok:
            jpg = enc.tobytes()
            if len(jpg) <= FB_CAPACITY:
                break
        if q <= 10:
            break
        q = max(10, q - 15)
    if not jpg:
        raise RuntimeError("JPEG encode failed")
    if len(jpg) > FB_CAPACITY:
        raise RuntimeError("JPEG exceeds FB slot capacity")
    return jpg, out_w, out_h, int(mode), int(q)


class PostProcessor:
    """Background camera pipeline; writes processed RGB + FB JPEG slots."""

    def __init__(self, state_path: str, world: Dict[str, Any], vehicle: Dict[str, Any],
                 poll_s: float = 0.005, envconfig: Optional[Dict[str, Any]] = None):
        self.state_path = state_path
        self.world = world
        self.vehicle = vehicle
        self.env = resolve_envconfig(envconfig)
        self.poll_s = poll_s
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.processed_epoch = 0
        self.processed_seq: Optional[int] = 0
        self.last_version = -1
        self.cfg = CamConfig(quality=80)
        self.cfg_req_seq = -1
        self.error: Optional[str] = None

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="fogsim-postproc", daemon=True)
        self._thread.start()

    def _apply_config(self, buf: StateBuffer, req: CamConfig, epoch: int) -> None:
        self.cfg = req
        try:
            buf.fb.invalidate(epoch, 0)
        except Exception:
            pass
        try:
            buf.write_cam_config_applied(req.req_seq, req.width, req.height,
                                         req.mode, req.quality)
        except Exception:
            pass
        self.last_version = -1

    def step_once(self, buf: StateBuffer) -> bool:
        version = buf.raw.version()
        raw = buf.raw.read(max_retries=1000)
        m = raw.meta
        changed = False
        try:
            req = buf.read_cam_config_request(max_retries=1000)
        except Exception:
            req = self.cfg
        if req.req_seq != self.cfg_req_seq:
            self._apply_config(buf, req, m.epoch if m.valid else buf.reset_epoch())
            self.cfg_req_seq = req.req_seq
            changed = True
        if m.epoch != self.processed_epoch or not m.valid:
            if (m.epoch != self.processed_epoch or self.processed_seq != 0 or changed):
                buf.processed.write(FrameMeta(
                    epoch=m.epoch, seq=0, capture_ns=0, width=buf.layout.proc_w,
                    height=buf.layout.proc_h, format=FMT_RGB888, valid=0, bytes=0), b"")
                buf.fb.invalidate(m.epoch, 0)
                self.processed_epoch = m.epoch
                self.processed_seq = 0
                self.last_version = version
                return True
            return False
        if version == self.last_version and m.seq == self.processed_seq and not changed:
            return False
        rgb = process_raw_frame(raw, self.world, self.vehicle, envconfig=self.env)
        if rgb is None:
            # Simulated camera frame drop: hold the previous processed/FB frame.
            self.processed_epoch = m.epoch
            self.processed_seq = m.seq
            self.last_version = version
            return False
        meta = FrameMeta(
            epoch=m.epoch, seq=m.seq, capture_ns=m.capture_ns,
            width=m.width, height=m.height, format=FMT_RGB888, valid=1,
            pose_x=m.pose_x, pose_y=m.pose_y, pose_yaw=m.pose_yaw,
            bytes=int(rgb.size))
        buf.processed.write(meta, rgb.tobytes())
        cfg = self.cfg
        cap = int(self.env["camera"].get("jpeg_quality_cap", 100))
        jpg, ow, oh, mode, quality = encode_camera_fb(
            rgb, cfg.width or buf.layout.raw_w, cfg.height or buf.layout.raw_h,
            cfg.mode, cfg.quality, cap)
        fb_meta = FrameMeta(
            epoch=m.epoch, seq=m.seq, capture_ns=m.capture_ns,
            width=ow, height=oh, format=FMT_JPEG, valid=1,
            pose_x=m.pose_x, pose_y=m.pose_y, pose_yaw=m.pose_yaw,
            bytes=len(jpg), mode=mode, quality=quality)
        buf.fb.write(fb_meta, jpg)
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
                    except StateBufferBusy:
                        # Normal seqlock contention under high frame rates; retry silently.
                        did = False
                    except Exception as exc:
                        self.error = f"{type(exc).__name__}: {exc}"
                    if not did:
                        self._stop.wait(self.poll_s)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"

