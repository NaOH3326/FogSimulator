#!/usr/bin/env python3
"""Standalone FogSim lap demo (protocol v2): fast centerline following.

Camera JPEG frames (CAM_INIT 640x360) are decoded with OpenCV.  Dark lane
boundaries are offset inward along their local normal to get accurate
centerline points, accumulated in a short sliding map using IMU yaw-rate and a
motor-model speed estimate.  The demo runs a Stanley/curvature controller,
pushes a PUT_PROC debug overlay for Web Algo View and uses the IMU gyro, so it
also exercises FogSim v2.1 features (envconfig disturbances, PUT_PROC, IMU,
Ackermann steering).  Run the session with envconfig `foggy_demo` to test the
camera fog/noise/blur/IMU disturbances.

Usage:
  python3 user/examples/py/lap_demo.py [socket_path] [session] [options]
  --speed MPS            cruise speed (default 2.0)
  --lateral-accel MPS2   cornering lateral accel limit (default 12.0; braking preview uses it)
  --max-servo DEG        steering clamp in servo degrees (default 45)
  --timeout SEC          overall timeout (default 60)
  --no-proc              disable PUT_PROC debug image push
  --debug                print per-frame diagnostics
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional, Tuple

import cv2
import numpy as np

try:
    _repo_root = Path(__file__).resolve().parents[3]
    if (_repo_root / "user" / "api").is_dir():
        sys.path.insert(0, str(_repo_root))
except (IndexError, OSError):
    # Uploaded as a single file (/workspace/lap_demo.py): py_api comes from
    # the prebuilt SDK on PYTHONPATH (/opt/fogsim/python).
    pass
from user.api import py_api  # noqa: E402

LANE_WIDTH_M = 0.45
# C1 car model: body 200 x 180 x 80 mm, wheels 64 mm dia x 27 mm wide,
# servo mapping estimated as +/-45 deg -> +/-0.45 rad center wheel angle
# (Ackermann inner wheel reaches ~0.59 rad, within steering_limit_rad=0.60).
CAM_MOUNT_X = 0.085
CAM_MOUNT_Z = 0.20
CAM_MOUNT_PITCH_DEG = -5.0      # vehicle convention: positive = pitch up
CAM_HFOV_DEG = 120.0
WHEELBASE_M = 0.132
TRACK_WIDTH_M = 0.153
STEERING_LIMIT_RAD = 0.45
SERVO_DEG_PER_RAD = 45.0 / 0.45
MOTOR_TAU_S = 0.08
MOTOR_MAX_ACCEL = 3.0
MOTOR_MAX_SPEED = 3.0
REAR_AXLE_TO_CENTER = 0.5 * WHEELBASE_M


@dataclass
class LaneObservation:
    center_px: Optional[float]
    error: Optional[float]
    finish_score: float
    dark_rows: int
    rows_used: int
    raw_centers: Tuple[Tuple[float, float], ...] = ()
    target: Optional[Tuple[float, float]] = None


def _median_fast(arr: np.ndarray) -> float:
    """Fast 1-D median (upper median for even sizes) to avoid np.median
    dispatch overhead inside the per-row image loop."""
    n = arr.size
    if n == 0:
        return 0.0
    return float(np.partition(arr, n // 2)[n // 2])


def _runs(mask: np.ndarray, min_len: int = 1) -> List[Tuple[int, int]]:
    idx = np.flatnonzero(mask)
    if idx.size == 0:
        return []
    breaks = np.flatnonzero(np.diff(idx) > 1)
    starts = np.concatenate(([0], breaks + 1))
    ends = np.concatenate((breaks, [idx.size - 1]))
    out = []
    for s, e in zip(starts, ends):
        a, b = int(idx[s]), int(idx[e])
        if b - a + 1 >= min_len:
            out.append((a, b))
    return out


def analyze_lane(pixels, width: int, height: int, *,
                 roi_lo: float = 0.52, roi_hi: float = 0.95,
                 row_step: int = 2, lane_width_m: float = LANE_WIDTH_M,
                 hfov_deg: float = CAM_HFOV_DEG,
                 mount_x: float = CAM_MOUNT_X,
                 mount_z: float = CAM_MOUNT_Z,
                 mount_pitch_deg: float = CAM_MOUNT_PITCH_DEG,
                 target_lookahead: float = 0.55) -> LaneObservation:
    """Detect centerline points and start/finish zebra rows in an RGB frame."""
    if isinstance(pixels, (bytes, bytearray, memoryview)):
        arr = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3)
    else:
        arr = np.asarray(pixels, dtype=np.uint8)
    if arr.ndim == 2:
        rgb = cv2.cvtColor(arr, cv2.COLOR_GRAY2RGB)
    elif arr.shape[2] == 4:
        rgb = cv2.cvtColor(arr, cv2.COLOR_RGBA2RGB)
    else:
        rgb = arr
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    sm = cv2.GaussianBlur(gray, (5, 5), 1.0)
    f = (width * 0.5) / math.tan(math.radians(hfov_deg) * 0.5)
    cx = width * 0.5
    cy = height * 0.5
    y_top = max(int(cy + 0.055 * height), int(round(height * roi_lo * 0.88)))
    y_top = min(y_top, height - 8)
    y_bot = min(height - 1, int(round(height * 0.965)))
    y_top = min(y_top, max(0, int(height * roi_lo)))
    y_bot = min(y_bot, max(y_top + 4, int(height * roi_hi)))
    rows = list(range(y_bot, y_top - 1, -row_step))
    band = max(6, int(width * 0.035))
    half_w = 0.5 * lane_width_m
    side_pts: dict[str, List[Tuple[float, float, float]]] = {"L": [], "R": []}
    dark_rows = 0
    # Finish zebra rows are scanned over the full lower view: at close range
    # the wide bars sit below the centerline ROI cutoff.
    z_bot = min(height - 1, int(round(height * 0.965)))
    z_rows = list(range(z_bot, y_top - 1, -row_step))
    row_set = set(rows)
    z_set = set(z_rows)
    zebra_rows = 0
    roi_rows = max(1, len(rows))
    for y in sorted(row_set | z_set, reverse=True):
        g = sm[y]
        med = _median_fast(g)
        thr = med - max(18.0, 0.22 * med)
        dark = g < thr
        runs = _runs(dark, 2)
        dark_frac = float(dark.mean()) if runs else 0.0
        wide_run = any((b - a + 1) >= max(12, int(width * 0.085))
                       for a, b in runs)
        is_zebra = ((len(runs) >= 4 and 0.10 <= dark_frac <= 0.75)
                    or (len(runs) >= 2 and wide_run
                        and 0.12 <= dark_frac <= 0.75))
        if y in z_set and is_zebra:
            zebra_rows += 1
        if y not in row_set:
            continue
        if runs:
            dark_rows += 1
        if is_zebra:
            continue
        for a, b in runs:
            xc = 0.5 * (a + b)
            lseg = g[max(0, a - band):max(0, a - 2)]
            rseg = g[min(width, b + 3):min(width, b + band)]
            if lseg.size < 2 or rseg.size < 2:
                continue
            lb = _median_fast(lseg); rb = _median_fast(rseg)
            contrast = min(lb, rb) - float(g[a:b + 1].mean())
            if contrast < 8.0:
                continue
            side = None
            if lb < rb - 2.0:
                side = "R"
            elif rb < lb - 2.0:
                side = "L"
            if side is None:
                continue
            th = -math.radians(mount_pitch_deg)  # positive = pitched down
            q_down = (y - cy) / f
            denom = math.sin(th) + q_down * math.cos(th)
            if denom <= 1e-4:
                continue
            s_ray = mount_z / denom
            x_car = mount_x + s_ray * (math.cos(th) - q_down * math.sin(th))
            y_car = -((xc - cx) / f) * s_ray
            if 0.25 <= x_car <= 3.2 and abs(y_car) < 3.0:
                side_pts[side].append((x_car, y_car, min(1.0, contrast / 35.0)))
    centers: List[Tuple[float, float, float]] = []
    for side, pts in side_pts.items():
        if len(pts) < 2:
            continue
        arrp = np.array([(p[0], p[1]) for p in pts], dtype=np.float64)
        confs = [p[2] for p in pts]
        npts = len(pts)
        for i in range(npts):
            x, yv = arrp[i]
            dx = arrp[:, 0] - x
            dy = arrp[:, 1] - yv
            d2 = dx * dx + dy * dy
            if npts > 12:
                part = np.argpartition(d2, 11)[:12]
            else:
                part = np.arange(npts)
            idx = [int(j) for j in part if 1e-8 < d2[j] <= 0.2025]
            if len(idx) >= 2:
                nb = arrp[idx]
                q = nb - nb.mean(axis=0)
                cxx = float(np.mean(q[:, 0] * q[:, 0]))
                cyy = float(np.mean(q[:, 1] * q[:, 1]))
                cxy = float(np.mean(q[:, 0] * q[:, 1]))
                theta = 0.5 * math.atan2(2.0 * cxy, cxx - cyy)
                T = np.array([math.cos(theta), math.sin(theta)])
            elif len(idx) == 1:
                T = arrp[idx[0]] - arrp[i]
                nrm = float(math.hypot(T[0], T[1]))
                if nrm < 1e-8:
                    continue
                T = T / nrm
            else:
                continue
            if T[0] < 0 or (abs(T[0]) < 1e-4 and T[1] < 0):
                T = -T
            if T[0] < 0.10:
                continue
            if side == "L":
                n = np.array([T[1], -T[0]])
            else:
                n = np.array([-T[1], T[0]])
            c = np.array([x, yv]) + half_w * n
            if abs(c[1]) > 0.95 or c[0] < 0.12 or c[0] > 2.2:
                continue
            centers.append((float(c[0]), float(c[1]), confs[i]))
    if len(centers) >= 5:
        ca = np.array([(c[0], c[1]) for c in centers], dtype=np.float64)
        keep = []
        for c in centers:
            d = np.hypot(ca[:, 0] - c[0], ca[:, 1] - c[1])
            if int(np.count_nonzero((d > 1e-4) & (d <= 0.15))) >= 2:
                keep.append(c)
        if len(keep) >= 4:
            centers = keep
    target = None
    if centers:
        carr = np.array([(c[0], c[1]) for c in centers], dtype=np.float64)
        rr = np.hypot(carr[:, 0] + REAR_AXLE_TO_CENTER, carr[:, 1])
        ld = float(target_lookahead)
        if rr.min() > ld:
            k = int(np.argmin(rr))
            target = (float(carr[k, 0]), float(carr[k, 1]))
        elif rr.max() <= ld:
            near = rr >= rr.max() - 0.06
            target = (_median_fast(carr[near, 0]), _median_fast(carr[near, 1]))
        else:
            near = np.abs(rr - ld) <= 0.05
            if not np.any(near):
                near[int(np.argmin(np.abs(rr - ld)))] = True
            target = (_median_fast(carr[near, 0]), _median_fast(carr[near, 1]))
    finish_score = zebra_rows / max(1, len(z_rows))
    if centers:
        us = []
        for x0, y0, c0 in centers:
            t = max(0.05, x0)
            us.append((cx - (y0 / t) * f, c0))
        wsum = sum(w for _, w in us)
        center_px = sum(u * w for u, w in us) / wsum if wsum > 0 else None
        error = (center_px - cx) / cx if center_px is not None else None
        raw_centers = tuple((c[0], c[1]) for c in centers)
        rows_used = len(centers)
    else:
        center_px = None; error = None; raw_centers = (); rows_used = 0
    return LaneObservation(center_px=center_px, error=error,
                           finish_score=finish_score, dark_rows=dark_rows,
                           rows_used=rows_used, raw_centers=raw_centers,
                           target=target)


def _fit_circle_ls(lp: np.ndarray):
    x = lp[:, 0]; y = lp[:, 1]
    A = np.stack([x, y, np.ones_like(x)], axis=1)
    b = -(x * x + y * y)
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    C = np.array([-sol[0] / 2, -sol[1] / 2])
    r2 = C[0] ** 2 + C[1] ** 2 - sol[2]
    if r2 <= 1e-5:
        return None
    R = math.sqrt(r2)
    rms = float(np.sqrt(np.mean((np.hypot(x - C[0], y - C[1]) - R) ** 2)))
    return C, R, rms


def _circle_three(p1, p2, p3):
    ax, ay = float(p1[0]), float(p1[1])
    bx, by = float(p2[0]), float(p2[1])
    cx, cy = float(p3[0]), float(p3[1])
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-8:
        return None
    a2 = ax * ax + ay * ay
    b2 = bx * bx + by * by
    c2 = cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    C = np.array([ux, uy])
    return C, math.hypot(ax - ux, ay - uy)


def _robust_fit(lp: np.ndarray, seed: int = 2025):
    """RANSAC line/circle fit, tolerating occasional outlier map points."""
    n = len(lp)
    if n < 4:
        return None
    rng = np.random.default_rng(seed)
    tol = 0.025
    lcnt = 0; lline = None
    for _ in range(30):
        i, j = rng.choice(n, 2, replace=False)
        d = lp[j] - lp[i]
        nrm = float(np.hypot(d[0], d[1]))
        if nrm < 0.03:
            continue
        d = d / nrm
        N = np.array([-d[1], d[0]])
        cnt = int(np.count_nonzero(np.abs((lp - lp[i]) @ N) < tol))
        if cnt > lcnt:
            lcnt = cnt; lline = (lp[i], d)
    line_cent = None; line_T = None; lrms = 9.0
    if lline is not None:
        p0, d = lline
        N = np.array([-d[1], d[0]])
        inl = lp[np.abs((lp - p0) @ N) < tol]
        if len(inl) >= 3:
            cent = inl.mean(axis=0)
            q = inl - cent
            wv, vv = np.linalg.eigh(q.T @ q)
            T = vv[:, 1]
            if T[0] < 0:
                T = -T
            line_cent = cent; line_T = T
            lcnt = len(inl)
            lrms = float(np.sqrt(np.mean(((inl - cent) @ np.array([-T[1], T[0]])) ** 2)))
    ccnt = 0; cfit = None
    for _ in range(55):
        idx = rng.choice(n, 3, replace=False)
        c3 = _circle_three(lp[idx[0]], lp[idx[1]], lp[idx[2]])
        if c3 is None:
            continue
        C, R = c3
        if not (0.28 <= R <= 2.5):
            continue
        cnt = int(np.count_nonzero(np.abs(np.hypot(lp[:, 0] - C[0],
                                                     lp[:, 1] - C[1]) - R) < tol))
        if cnt > ccnt:
            ccnt = cnt; cfit = (C, R)
    circle_C = None; circle_R = None; crms = 9.0
    if cfit is not None:
        C, R = cfit
        for _ in range(2):
            inl = lp[np.abs(np.hypot(lp[:, 0] - C[0], lp[:, 1] - C[1]) - R) < tol]
            if len(inl) < 4:
                break
            fc = _fit_circle_ls(inl)
            if fc is None:
                break
            C, R, crms = fc
            ccnt = len(inl)
        if 0.28 <= R <= 2.5 and crms < 0.035:
            circle_C = C; circle_R = R
    if (circle_C is not None and ccnt >= 6
            and ccnt >= 0.85 * lcnt
            and ccnt >= int(0.45 * n)):
        return {"kind": "circle", "C": circle_C, "R": circle_R,
                "inliers": ccnt, "rms": crms}
    if line_cent is not None and lcnt >= 3:
        return {"kind": "line", "cent": line_cent, "T": line_T,
                "inliers": lcnt, "rms": lrms}
    return None


def _trimmed_poly(xs: np.ndarray, ys: np.ndarray, deg: int = 3):
    keep = np.ones(len(xs), dtype=bool)
    coef = None
    for _ in range(4):
        if int(np.count_nonzero(keep)) < deg + 2:
            break
        V = np.vander(xs[keep], deg + 1, increasing=True)
        try:
            coef, *_ = np.linalg.lstsq(V, ys[keep], rcond=None)
        except Exception:
            return None, keep
        res = np.abs(np.vander(xs, deg + 1, increasing=True) @ coef - ys)
        thr = max(0.03, float(np.percentile(res[keep], 70)))
        new_keep = res <= thr
        if int(np.count_nonzero(new_keep)) < deg + 2:
            break
        if np.array_equal(new_keep, keep):
            break
        keep = new_keep
    return coef, keep


def _ransac_circle(lp: np.ndarray, seed: int = 2025, tol: float = 0.03,
                   iters: int = 40):
    """RANSAC circle fit tolerating outlier branches in the sliding map."""
    n = len(lp)
    if n < 4:
        return None
    rng = np.random.default_rng(seed)
    best_cnt = 0
    best = None
    for _ in range(iters):
        idx = rng.choice(n, 3, replace=False)
        c3 = _circle_three(lp[idx[0]], lp[idx[1]], lp[idx[2]])
        if c3 is None:
            continue
        C, R = c3
        if not (0.28 <= R <= 2.8):
            continue
        res = np.abs(np.hypot(lp[:, 0] - C[0], lp[:, 1] - C[1]) - R)
        cnt = int(np.count_nonzero(res < tol))
        if cnt > best_cnt:
            best_cnt = cnt
            best = (C, R)
    if best is None or best_cnt < 4:
        return None
    C, R = best
    inl = lp[np.abs(np.hypot(lp[:, 0] - C[0],
                             lp[:, 1] - C[1]) - R) < tol]
    for _ in range(2):
        if len(inl) < 4:
            break
        fc = _fit_circle_ls(inl)
        if fc is None:
            break
        C, R, rms = fc
        inl = lp[np.abs(np.hypot(lp[:, 0] - C[0],
                                 lp[:, 1] - C[1]) - R) < tol]
    fc = _fit_circle_ls(inl) if len(inl) >= 4 else None
    if fc is None:
        return None
    C, R, rms = fc
    if not (0.28 <= R <= 2.8):
        return None
    return C, R, float(rms), int(len(inl))


def _ransac_line(lp: np.ndarray, seed: int = 2025, tol: float = 0.025,
                 iters: int = 30):
    n = len(lp)
    if n < 2:
        return None
    rng = np.random.default_rng(seed)
    best_cnt = 0
    best = None
    for _ in range(iters):
        i, j = rng.choice(n, 2, replace=False)
        d = lp[j] - lp[i]
        nr = float(np.hypot(d[0], d[1]))
        if nr < 0.03:
            continue
        d = d / nr
        N = np.array([-d[1], d[0]])
        cnt = int(np.count_nonzero(np.abs((lp - lp[i]) @ N) < tol))
        if cnt > best_cnt:
            best_cnt = cnt
            best = (lp[i], d)
    if best is None or best_cnt < 3:
        return None
    p0, d = best
    N = np.array([-d[1], d[0]])
    inl = lp[np.abs((lp - p0) @ N) < tol]
    if len(inl) < 2:
        return None
    cent = inl.mean(axis=0)
    q = inl - cent
    wv, vv = np.linalg.eigh(q.T @ q)
    T = vv[:, 1]
    if T[0] < 0:
        T = -T
    N = np.array([-T[1], T[0]])
    rms = float(np.sqrt(np.mean(((inl - cent) @ N) ** 2)))
    return cent, T, float(rms), int(len(inl))


def fit_local_state(pts: np.ndarray, win: float = 0.75):
    """Robust local path state around the car rear axle.

    Returns (kappa, heading_err, cross_track, tangent, pproj) or None.
    """
    if len(pts) < 6:
        return None
    lp = pts[np.hypot(pts[:, 0], pts[:, 1]) <= win]
    if len(lp) < 6:
        return None
    n = len(lp)
    cf = _ransac_circle(lp)
    lf = _ransac_line(lp)
    ccnt = cf[3] if cf is not None else 0
    lcnt = lf[3] if lf is not None else 0
    line_rms = lf[2] if lf is not None else 9.0
    use_circle = (cf is not None and cf[2] <= 0.035
                  and 0.28 <= cf[1] <= 1.8
                  and ccnt >= max(7, int(0.42 * n))
                  and ccnt >= 0.9 * max(lcnt, 1)
                  and cf[2] <= max(0.015, 0.9 * line_rms))
    if use_circle:
        C, R, _rms, _cnt = cf
        d0 = float(np.hypot(C[0], C[1]))
        if d0 < 1e-6:
            return None
        rv = np.array([-C[0] / d0, -C[1] / d0])
        pproj = C + R * rv
        T = np.array([-rv[1], rv[0]])
        if T[0] < 0.0:
            T = -T
        if T[0] < 0.1:
            return None
        N = np.array([-T[1], T[0]])
        ksign = 1.0 if float(np.dot(C - pproj, N)) > 0 else -1.0
        e = float(np.dot(-pproj, N))
        return (ksign / R, float(math.atan2(T[1], T[0])), e, T, pproj)
    if lf is not None:
        cent, T, _rms, _cnt = lf
        if T[0] < 0:
            T = -T
        if T[0] < 0.1:
            T = np.array([1.0, 0.0])
        N = np.array([-T[1], T[0]])
        foot = cent - N * float(np.dot(cent, N))
        e = float(np.dot(-foot, N))
        return (0.0, float(math.atan2(T[1], T[0])), e, T, foot)
    return None

class PathMap:
    """Short sliding centerline map in the current rear-axle frame."""
    X_MIN = -0.80
    X_MAX = 2.20
    Y_MAX = 1.00
    GRID_M = 0.020

    def __init__(self) -> None:
        self.pts = np.zeros((0, 2), dtype=np.float64)

    def _clean(self) -> None:
        if not len(self.pts):
            return
        m = ((self.pts[:, 0] > self.X_MIN) & (self.pts[:, 0] < self.X_MAX)
             & (np.abs(self.pts[:, 1]) < self.Y_MAX))
        self.pts = self.pts[m]
        if not len(self.pts):
            return
        keys = np.round(self.pts / self.GRID_M).astype(np.int64)
        order = np.lexsort((keys[:, 1], keys[:, 0]))
        p = self.pts[order]
        k = keys[order]
        new_cell = np.r_[True, np.any(k[1:] != k[:-1], axis=1)]
        starts = np.flatnonzero(new_cell)
        counts = np.diff(np.r_[starts, len(p)]).astype(np.float64)
        sums = np.add.reduceat(p, starts, axis=0)
        self.pts = sums / counts[:, None]

    def advance(self, ds: float, dpsi: float) -> None:
        if len(self.pts):
            cp, sp = math.cos(-dpsi), math.sin(-dpsi)
            # The map is maintained in the rear-axle frame: the axle moves
            # along the heading by ds and the body rotates by dpsi.
            p = self.pts - np.array([ds, 0.0])
            self.pts = np.stack([cp * p[:, 0] - sp * p[:, 1],
                                 sp * p[:, 0] + cp * p[:, 1]], axis=1)
        self._clean()

    def add_observations(self, raw_centers) -> None:
        if not raw_centers:
            return
        # Observations are measured from the body center (camera frame);
        # shift by half the wheelbase to the rear-axle map frame.
        newp = np.array([(c[0] + REAR_AXLE_TO_CENTER, c[1])
                         for c in raw_centers], dtype=np.float64)
        if len(self.pts) >= 12 and len(newp) >= 4:
            # Anchoring the map longitudinally to fresh observations removes
            # wheel-slip / motor-model speed scale drift on the real car.
            dmat = np.sqrt(((newp[:, None, :] - self.pts[None, :, :]) ** 2)
                           .sum(2))
            nearest = np.argmin(dmat, axis=1)
            dmin = dmat[np.arange(len(newp)), nearest]
            vec = newp - self.pts[nearest]
            good = (dmin < 0.35) & (np.abs(vec[:, 1]) < 0.22)
            if int(np.count_nonzero(good)) >= 3:
                corr = float(np.median(vec[good, 0]))
                corr = max(-0.03, min(0.03, corr))
                self.pts = self.pts + np.array([corr, 0.0])
        if len(newp):
            self.pts = np.vstack([self.pts, newp]) if len(self.pts) else newp
            self._clean()

    def local_state(self):
        if len(self.pts) < 12:
            return None
        return fit_local_state(self.pts, win=0.75)

    def curvature_near(self, target: np.ndarray, radius: float = 0.30) -> float:
        if len(self.pts) < 6:
            return 0.0
        dd = np.hypot(self.pts[:, 0] - target[0], self.pts[:, 1] - target[1])
        k = int(np.argmin(dd))
        if dd[k] > 0.22:
            return 0.0
        lp = self.pts[np.hypot(self.pts[:, 0] - self.pts[k, 0],
                               self.pts[:, 1] - self.pts[k, 1]) <= radius]
        if len(lp) < 5:
            return 0.0
        cf = _ransac_circle(lp, iters=24)
        if cf is None:
            return 0.0
        _C, R, rms, cnt = cf
        if not (0.25 <= R <= 3.0) or rms > 0.025 or cnt < 5:
            return 0.0
        return 1.0 / R


class Odometry:
    """Brake-free motor-model speed + gyro yaw-rate odometry for the map."""
    def __init__(self) -> None:
        self.v_left = 0.0
        self.v_right = 0.0
        self.v = 0.0
        self.last_capture_ns: Optional[int] = None
        self.last_imu_ts: Optional[int] = None
        self.last_gz = 0.0
        self.have_gz = False
        self.last_steer_rad = 0.0

    def note_steering(self, servo_deg: float) -> None:
        self.last_steer_rad = max(-STEERING_LIMIT_RAD, min(
            STEERING_LIMIT_RAD, servo_deg / SERVO_DEG_PER_RAD))

    @staticmethod
    def _channel(current: float, target: float, dt: float) -> float:
        dv = (target - current) * (1.0 - math.exp(-dt / MOTOR_TAU_S))
        lim = MOTOR_MAX_ACCEL * dt
        dv = max(-lim, min(lim, dv))
        return max(-MOTOR_MAX_SPEED, min(MOTOR_MAX_SPEED, current + dv))

    def step(self, capture_ns: int, imu, previous_left_cmd: float,
             previous_right_cmd: float):
        """Return (ds_estimate, dpsi, dt_sim) since the previous frame."""
        if self.last_capture_ns is None:
            dt = 0.0
        else:
            dt = (int(capture_ns) - int(self.last_capture_ns)) * 1e-9
            dt = max(0.0, min(0.5, dt))
        self.last_capture_ns = int(capture_ns)
        if dt > 0.0:
            self.v_left = self._channel(self.v_left, previous_left_cmd, dt)
            self.v_right = self._channel(self.v_right, previous_right_cmd, dt)
            self.v = 0.5 * (self.v_left + self.v_right)
        gz = self.last_gz
        if imu is not None:
            ts = getattr(imu, "ts_ns", None)
            if ts is not None and ts != self.last_imu_ts:
                val = float(getattr(imu, "gz", 0.0))
                if math.isfinite(val) and abs(val) < 20.0:
                    gz = val
                    self.last_gz = val
                    self.have_gz = True
                self.last_imu_ts = ts
        if not self.have_gz:
            # no IMU yet: fall back to the kinematic bicycle model
            gz = self.v * math.tan(self.last_steer_rad) / WHEELBASE_M
        ds = self.v * dt
        dpsi = gz * dt
        return ds, dpsi, dt


class LapController:
    """Centerline controller: Stanley + curvature feed-forward, pure-pursuit fallback."""
    def __init__(self, speed: float = 2.0, max_servo: float = 45.0,
                 lateral_accel: float = 12.0, corner_min: float = 0.35,
                 k_heading: float = 1.8, k_lateral: float = 2.0,
                 preview: float = 0.06, warmup_speed: float = 0.8,
                 k_yaw: float = 0.08, steer_alpha: float = 0.70,
                 a_brake: float = 2.5) -> None:
        self.speed = float(speed)
        self.max_servo = min(float(max_servo), STEERING_LIMIT_RAD * SERVO_DEG_PER_RAD)
        self.a_lat = float(lateral_accel)
        self.a_brake = float(a_brake)
        self.corner_min = float(corner_min)
        self.k_head = float(k_heading)
        self.k_lat = float(k_lateral)
        self.k_yaw = float(k_yaw)
        self.steer_alpha = max(0.05, min(1.0, float(steer_alpha)))
        self.preview = float(preview)
        self.warmup_speed = float(warmup_speed)
        self.filt_tgt: Optional[float] = None
        self.last_servo = 0.0
        self.has_servo = False
        self.last_kappa = 0.0
        self.last_he = 0.0
        self.last_e = 0.0

    def control(self, obs: LaneObservation, path_map: PathMap, speed_est: float,
                yaw_rate: float = 0.0):
        """Return (servo_deg, speed_mps, mode)."""
        delta = self.last_servo / SERVO_DEG_PER_RAD
        mode = "warmup"
        st = path_map.local_state()
        near_r = (float(np.hypot(path_map.pts[:, 0],
                                 path_map.pts[:, 1]).min())
                  if len(path_map.pts) else 9.0)
        if st is not None and near_r < 0.35:
            mode = "map"
            kappa, he, e, T, pproj = st
            # During a blind corner the map briefly falls back to a line
            # fit whose heading can flip; keep the last circular state.
            if abs(kappa) < 0.05 and abs(self.last_kappa) >= 0.30:
                curve_ahead = (not obs.raw_centers) or (
                    obs.target is not None and abs(obs.target[1]) > 0.14)
                if curve_ahead:
                    kappa = self.last_kappa
                    he = 0.7 * self.last_he
                    e = 0.7 * self.last_e
                else:
                    self.last_kappa = 0.0
            if abs(kappa) >= 0.05:
                self.last_kappa = kappa
                self.last_he = he
                self.last_e = e
            pv = self.preview * (0.6 + abs(speed_est))
            k_preview = path_map.curvature_near(pproj + T * pv, radius=0.30)
            if abs(kappa) > 0.05 and k_preview > 0:
                k_preview *= (1.0 if kappa >= 0 else -1.0)
            delta = (math.atan(WHEELBASE_M * kappa) + self.k_head * he
                     - math.atan(self.k_lat * e / (abs(speed_est) + 0.35)))
            # Damp yaw-rate overshoot with IMU gz (reduces left-right weave).
            yaw_corr = -self.k_yaw * (yaw_rate - speed_est * kappa)
            delta += max(-0.12, min(0.12, yaw_corr))
            k_cmd = abs(math.tan(max(-STEERING_LIMIT_RAD, min(
                STEERING_LIMIT_RAD, delta)))) / WHEELBASE_M
            k_ahead = max(abs(kappa), abs(k_preview), k_cmd, 0.06)
            v_des = min(self.speed, math.sqrt(self.a_lat / k_ahead))
            # Braking preview: limit entry speed so the motor model can slow
            # down (a_brake) before an upcoming corner.
            for look in (0.15, 0.35, 0.60, 0.90, 1.25):
                kk = path_map.curvature_near(pproj + T * look, radius=0.32)
                if kk > 0.05:
                    vc = max(self.corner_min, math.sqrt(self.a_lat / kk))
                    v_allow = math.sqrt(vc * vc + 2.0 * self.a_brake * look)
                    v_des = min(v_des, v_allow)
            v_des = max(self.corner_min, v_des)
        else:
            if obs.target is not None:
                xt, yt = obs.target
                tdist = math.hypot(xt + REAR_AXLE_TO_CENTER, yt)
                if tdist <= 1.35 * 0.55:
                    if self.filt_tgt is None:
                        self.filt_tgt = yt
                    self.filt_tgt = 0.75 * yt + 0.25 * self.filt_tgt
                    xr = xt + REAR_AXLE_TO_CENTER
                    delta = math.atan2(2.0 * WHEELBASE_M * self.filt_tgt,
                                       xr * xr + self.filt_tgt * self.filt_tgt)
            kcmd = abs(math.tan(max(-STEERING_LIMIT_RAD, min(
                STEERING_LIMIT_RAD, delta)))) / WHEELBASE_M
            v_des = min(self.warmup_speed, self.speed,
                        math.sqrt(max(self.a_lat, 0.8) / max(kcmd, 0.08)))
            v_des = max(self.corner_min, v_des)
        servo_raw = max(-self.max_servo, min(
            self.max_servo, delta * SERVO_DEG_PER_RAD))
        if self.has_servo:
            servo_cmd = (self.steer_alpha * servo_raw
                         + (1.0 - self.steer_alpha) * self.last_servo)
        else:
            servo_cmd = servo_raw
            self.has_servo = True
        self.last_servo = servo_cmd
        return servo_cmd, v_des, mode

def _debug_overlay(rgb: np.ndarray, obs: LaneObservation, path_map: PathMap,
                   hud: str) -> np.ndarray:
    """Build a 320x180 BGR debug image for PUT_PROC / Algo View."""
    h, w = rgb.shape[:2]
    vis = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), (320, 180),
                     interpolation=cv2.INTER_AREA)
    sx, sy = 320.0 / max(1, w), 180.0 / max(1, h)
    f = (w * 0.5) / math.tan(math.radians(CAM_HFOV_DEG) * 0.5)
    cx, cy = w * 0.5, h * 0.5

    th = -math.radians(CAM_MOUNT_PITCH_DEG)  # positive = pitched down

    def proj(x_car: float, y_car: float):
        xf = x_car - CAM_MOUNT_X
        depth = xf * math.cos(th) + CAM_MOUNT_Z * math.sin(th)
        if depth <= 0.15:
            return None
        down = -xf * math.sin(th) + CAM_MOUNT_Z * math.cos(th)
        v = cy + (down / depth) * f
        u = cx - (y_car / depth) * f
        if 0 <= u < w and 0 <= v < h:
            return int(u * sx), int(v * sy)
        return None

    for px, py in path_map.pts:
        p = proj(px - REAR_AXLE_TO_CENTER, py)
        if p is not None:
            cv2.circle(vis, p, 1, (0, 220, 80), -1)
    for x, y in obs.raw_centers:
        p = proj(x, y)
        if p is not None:
            cv2.circle(vis, p, 1, (255, 220, 0), -1)
    if obs.target is not None:
        p = proj(obs.target[0], obs.target[1])
        if p is not None:
            cv2.circle(vis, p, 4, (0, 0, 255), 1)
    cv2.putText(vis, hud, (6, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.36,
                (230, 240, 250), 1, cv2.LINE_AA)
    return vis


def _make_api(socket_path: str, session: str):
    cfg = py_api.CApiSimConfig(socket_path=socket_path, session=session, timeout_s=2.0)
    return SimpleNamespace(
        config=cfg,
        motor_p=py_api.CApiMotorParam(config=cfg),
        motor_r=py_api.CApiMotorRuntime(),
        motor_h=py_api.CApiMotorHandle(),
        servo_p=py_api.CApiServoParam(config=cfg),
        servo_r=py_api.CApiServoRuntime(),
        servo_h=py_api.CApiServoHandle(),
        imu_p=py_api.CApiImuParam(config=cfg),
        imu_r=py_api.CApiImuRuntime(),
        imu_h=py_api.CApiImuHandle(),
        fb_p=py_api.CApiFbParam(config=cfg, width=640, height=360, gray=0, quality=85),
        fb_r=py_api.CApiFbRuntime(),
        fb_h=py_api.CApiFbHandle(),
        proc_p=py_api.CApiProcessedParam(config=cfg),
        proc_r=py_api.CApiProcessedRuntime(),
        proc_h=py_api.CApiProcessedHandle(),
    )


def _init_api(api) -> int:
    steps = (
        (py_api.c_api_motor_init, api.motor_p, api.motor_r, api.motor_h),
        (py_api.c_api_servo_init, api.servo_p, api.servo_r, api.servo_h),
        (py_api.c_api_imu_init, api.imu_p, api.imu_r, api.imu_h),
        (py_api.c_api_fb_init, api.fb_p, api.fb_r, api.fb_h),
        (py_api.c_api_processed_init, api.proc_p, api.proc_r, api.proc_h),
    )
    for fn, p, r, h in steps:
        rc = fn(p, r, h)
        if rc != py_api.ERR_OK:
            return rc
    return py_api.ERR_OK


def connect_with_retry(socket_path: str, session: str, attempts: int = 60):
    last_rc = py_api.ERR_OK
    for _ in range(attempts):
        api = _make_api(socket_path, session)
        rc = _init_api(api)
        if rc == py_api.ERR_OK:
            return api
        last_rc = rc
        if rc != py_api.ERR_INVALID_STATE:
            raise RuntimeError(f"c_api init failed: {rc}")
        time.sleep(0.5)
    raise RuntimeError(f"c_api init not ready after retries: {last_rc}")


def run_demo(socket_path: str, session: str, *, speed: float = 2.0,
             max_servo: float = 45.0, timeout: float = 60.0,
             debug: bool = False, proc: bool = True,
             lateral_accel: float = 12.0, proc_every: int = 1) -> int:
    api = connect_with_retry(socket_path, session)
    t0 = time.monotonic()
    last_seq: Optional[int] = None
    odom = Odometry()
    path_map = PathMap()
    ctrl = LapController(speed=speed, max_servo=max_servo,
                         lateral_accel=lateral_accel)
    armed = False
    low_frames = 0
    finish_hits = 0
    finish_pending = False
    pending_dist = 0.0
    dist_tot = 0.0
    odom_x = 0.0
    odom_y = 0.0
    odom_yaw = 0.0
    last_left_cmd = 0.0
    last_right_cmd = 0.0
    last_err = 0.0
    last_log = t0
    frame_idx = 0
    proc_ok = bool(proc)
    lap_done = False
    lap_time = 0.0
    try:
        while True:
            now = time.monotonic()
            if now - t0 > timeout:
                print(f"timeout after {timeout:.0f}s before finish detection",
                      file=sys.stderr)
                return 1
            rc = py_api.c_api_get_fb(api.fb_h)
            if rc == py_api.ERR_QUEUE_EMPTY:
                time.sleep(0.01)
                continue
            if rc != py_api.ERR_OK:
                print(f"c_api_get_fb error: {rc}", file=sys.stderr)
                return 1
            seq = int(api.fb_r.seq)
            if last_seq is not None and seq == last_seq:
                time.sleep(0.002)
                continue
            last_seq = seq
            width = int(api.fb_r.width)
            height = int(api.fb_r.height)
            capture_ns = int(api.fb_r.capture_ns)
            nbytes = int(api.fb_r.bytes)
            buf = api.fb_r.buf
            jpeg = bytes(buf[:nbytes]) if buf is not None else b""
            img = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8),
                               cv2.IMREAD_COLOR)
            if img is None:
                continue
            if img.shape[1] != width or img.shape[0] != height:
                img = cv2.resize(img, (width, height))
            rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            obs = analyze_lane(rgb, width, height)
            imu = None
            if py_api.c_api_get_imu(api.imu_h) == py_api.ERR_OK:
                imu = api.imu_r
            ds, dpsi, dt_sim = odom.step(capture_ns, imu,
                                         last_left_cmd, last_right_cmd)
            if dt_sim > 0.0:
                path_map.advance(ds, dpsi)
                dist_tot += abs(ds)
                mid = odom_yaw + 0.5 * dpsi
                odom_x += ds * math.cos(mid)
                odom_y += ds * math.sin(mid)
                odom_yaw += dpsi
            path_map.add_observations(obs.raw_centers)
            servo_cmd, v_des, mode = ctrl.control(
                obs, path_map, odom.v, yaw_rate=odom.last_gz)
            # Ackermann differential drive: inner wheels slower than outer
            # wheels so the tyres roll without scrubbing through tight corners.
            wheel_rad = max(-STEERING_LIMIT_RAD, min(
                STEERING_LIMIT_RAD, servo_cmd / SERVO_DEG_PER_RAD))
            diff = 0.5 * TRACK_WIDTH_M * math.tan(wheel_rad) / WHEELBASE_M
            v_left = max(-MOTOR_MAX_SPEED, min(MOTOR_MAX_SPEED,
                                               v_des * (1.0 - diff)))
            v_right = max(-MOTOR_MAX_SPEED, min(MOTOR_MAX_SPEED,
                                                v_des * (1.0 + diff)))
            api.servo_r.angle_deg = float(servo_cmd)
            api.motor_r.left_mps = float(v_left)
            api.motor_r.right_mps = float(v_right)
            py_api.c_api_set_servo(api.servo_h)
            py_api.c_api_set_motorspeed(api.motor_h)
            last_left_cmd, last_right_cmd = v_left, v_right
            odom.note_steering(servo_cmd)
            err = obs.error if obs.error is not None else last_err
            last_err = err

            elapsed = now - t0
            if not armed:
                if elapsed > 0.8 and obs.finish_score < 0.06:
                    low_frames += 1
                    if low_frames >= 3:
                        armed = True
                else:
                    low_frames = 0
            else:
                # Only accept the start/finish zebra after returning near the
                # starting pose; complex tracks contain other zebra-like marks.
                near_start = math.hypot(odom_x, odom_y) < 1.8
                if (obs.finish_score > 0.18 and elapsed > 5.0
                        and near_start and dist_tot > 4.0):
                    finish_hits += 1
                else:
                    finish_hits = 0
                if finish_hits >= 2 and not finish_pending:
                    finish_pending = True
                    pending_dist = dist_tot
                if finish_pending and dist_tot - pending_dist >= 0.45:
                    lap_done = True
                    lap_time = elapsed

            if debug or now - last_log >= 1.0:
                last_log = now
                cx = "-" if obs.center_px is None else f"{obs.center_px:.0f}"
                print(f"t={elapsed:5.1f}s seq={seq} mode={mode} "
                      f"cx={cx} err={err:+.3f} servo={servo_cmd:+5.1f} "
                      f"v={v_des:.2f} map={len(path_map.pts)} "
                      f"fin={obs.finish_score:.2f} armed={int(armed)}",
                      flush=True)

            if proc_ok and frame_idx % max(1, proc_every) == 0:
                try:
                    hud = (f"{mode} t={elapsed:.1f}s v={v_des:.2f} "
                           f"steer={servo_cmd:+.0f} fin={obs.finish_score:.2f}")
                    vis = _debug_overlay(rgb, obs, path_map, hud)
                    ok, enc = cv2.imencode(".jpg", vis, [
                        int(cv2.IMWRITE_JPEG_QUALITY), 70])
                    if ok:
                        jpg = enc.tobytes()
                        api.proc_r.jpeg = jpg
                        api.proc_r.len = len(jpg)
                        api.proc_r.width = vis.shape[1]
                        api.proc_r.height = vis.shape[0]
                        api.proc_r.gray = 0
                        api.proc_r.quality = 70
                        api.proc_r.seq = seq
                        api.proc_r.capture_ns = capture_ns
                        if py_api.c_api_send_processed(api.proc_h) != py_api.ERR_OK:
                            proc_ok = False
                except Exception:
                    proc_ok = False
            frame_idx += 1
            if lap_done:
                print(f"LAP COMPLETE in {lap_time:.1f}s (seq={seq}, "
                      f"map_pts={len(path_map.pts)})", flush=True)
                return 0
            time.sleep(0.001)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    finally:
        try:
            api.motor_r.left_mps = 0.0
            api.motor_r.right_mps = 0.0
            py_api.c_api_set_motorspeed(api.motor_h)
            api.servo_r.angle_deg = 0.0
            py_api.c_api_set_servo(api.servo_h)
        except Exception:
            pass


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="FogSim centerline lap demo")
    parser.add_argument("socket_path", nargs="?",
                        default=os.environ.get("FOGSIM_API_SOCK", ""))
    parser.add_argument("session", nargs="?",
                        default=os.environ.get("FOGSIM_SESSION", ""))
    parser.add_argument("--speed", type=float, default=2.0,
                        help="cruise speed in m/s (default 2.0)")
    parser.add_argument("--lateral-accel", type=float, default=12.0,
                        help="cornering lateral acceleration limit (default 12.0)")
    parser.add_argument("--max-servo", type=float, default=45.0,
                        help="steering clamp in servo degrees (default 45)")
    parser.add_argument("--timeout", type=float, default=60.0,
                        help="overall timeout in seconds (default 60)")
    parser.add_argument("--no-proc", action="store_true",
                        help="disable PUT_PROC debug image push (Algo View)")
    parser.add_argument("--proc-every", type=int, default=1,
                        help="push PUT_PROC every N camera frames (default 1 = ~50 Hz)")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args(argv)
    if not args.socket_path:
        parser.error("socket_path or FOGSIM_API_SOCK is required")
    try:
        return run_demo(args.socket_path, args.session,
                        speed=args.speed, max_servo=args.max_servo,
                        timeout=args.timeout, debug=args.debug,
                        proc=not args.no_proc,
                        proc_every=max(1, args.proc_every),
                        lateral_accel=args.lateral_accel)
    except RuntimeError as exc:
        print(f"c_api error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"connection error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
