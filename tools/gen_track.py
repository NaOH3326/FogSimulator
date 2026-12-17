#!/usr/bin/env python3
"""Generate worlds_sample/national2025/{track.png,world.json}.

A simplified, driveable version of the 2025 national smart-car preliminary
track (7.416 m x 5.235 m). Roundabouts are removed and corners are widened to
suit the demo Ackermann car; the overall layout / perimeter is preserved.
Run from the repo root:  python tools/gen_track.py --write
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np

W_M = 7.416
H_M = 5.235
SCALE = 200  # px/m
LANE_W = 0.50
W_PX = int(round(W_M * SCALE))
H_PX = int(round(H_M * SCALE))

# Polygon corners of the simplified track in 2D world metres (x right, y up).
# Adjacent corners are joined by straight segments with circular fillets, so
# every corner radius is a known constant. Driving direction is clockwise:
# start/finish is on the bottom straight heading west (-X).
CORNERS = [
    (2.76, 0.62),   # start straight reference
    (0.68, 0.62),   # bottom-left corner
    (0.68, 1.90),   # lower-left rise
    (1.65, 2.80),   # left diagonal top
    (0.95, 4.60),   # top-left corner
    (3.95, 4.60),   # top straight end
    (4.50, 2.80),   # inward valley before right loop
    (6.18, 4.12),   # right loop top
    (6.84, 3.00),   # right side upper
    (6.55, 1.72),   # bottom-right outer
    (5.72, 1.04),   # bottom-right lobe
    (4.95, 1.25),   # bottom-right inner
    (4.32, 1.08),   # center-bottom rise
    (3.70, 0.62),   # approach to start straight
]
CORNER_RADII = [0.85] * len(CORNERS)


def fillet_closed(points, radii, arc_step_deg=4.0):
    """Closed straight + circular-fillet path; radii auto-shrink to fit."""
    pts = [np.array(p, dtype=float) for p in points]
    n = len(pts)
    radii = [float(r) for r in radii]
    din, dout, turns = [], [], []
    for i in range(n):
        a, b, c = pts[(i - 1) % n], pts[i], pts[(i + 1) % n]
        d1 = b - a
        d2 = c - b
        l1 = np.linalg.norm(d1)
        l2 = np.linalg.norm(d2)
        din.append(d1 / max(l1, 1e-12))
        dout.append(d2 / max(l2, 1e-12))
        turns.append(math.atan2(din[-1][0] * dout[-1][1] - din[-1][1] * dout[-1][0],
                                float(np.dot(din[-1], dout[-1]))))
    # Shrink radii where adjacent tangent lengths would overlap a segment.
    seg_len = [float(np.linalg.norm(pts[(i + 1) % n] - pts[i])) for i in range(n)]
    for _ in range(200):
        tlen = [radii[i] * math.tan(min(abs(turns[i]), math.pi - 1e-6) / 2)
                if abs(turns[i]) > 1e-9 else 0.0 for i in range(n)]
        changed = False
        for i in range(n):
            j = (i + 1) % n
            need = tlen[i] + tlen[j]
            if need > seg_len[i] - 1e-4 and need > 1e-9:
                scale = max(0.0, (seg_len[i] - 1e-4)) / need
                radii[i] *= scale
                radii[j] *= scale
                changed = True
        if not changed:
            break
    print("effective radii:", " ".join(f"{r:.2f}" for r in radii))
    out = []
    corners = []
    tlen = [radii[i] * math.tan(min(abs(turns[i]), math.pi - 1e-6) / 2)
            if abs(turns[i]) > 1e-9 else 0.0 for i in range(n)]
    for i in range(n):
        a, b, c = pts[(i - 1) % n], pts[i], pts[(i + 1) % n]
        d1, d2 = din[i], dout[i]
        phi = turns[i]
        if abs(phi) < 1e-6 or radii[i] < 1e-6:
            out.append(b.copy())
            corners.append((b.copy(), 0.0))
            continue
        p0 = b - d1 * tlen[i]
        p2 = b + d2 * tlen[i]
        left_n = np.array([-d1[1], d1[0]])
        sign = 1.0 if phi > 0 else -1.0
        center = p0 + left_n * radii[i] * sign
        a0 = math.atan2(p0[1] - center[1], p0[0] - center[0])
        a1 = a0 + phi
        steps = max(2, int(abs(math.degrees(phi)) / arc_step_deg) + 1)
        for k in range(steps + 1):
            ang = a0 + (a1 - a0) * k / steps
            out.append(center + radii[i] * np.array([math.cos(ang), math.sin(ang)]))
        corners.append((center, radii[i]))
    # Arc endpoints are tangent points; consecutive arcs are joined by straight
    # segments when drawing/sampling the closed polyline.
    return np.array(out), corners


def resample_closed(poly, count=2400):
    closed = np.vstack([poly, poly[0]])
    seg = np.linalg.norm(np.diff(closed, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    targets = np.linspace(0.0, total, count, endpoint=False)
    out = []
    for s in targets:
        i = int(np.searchsorted(cum, s, side="right") - 1)
        i = max(0, min(i, len(poly) - 1))
        t = (s - cum[i]) / max(seg[i], 1e-12)
        out.append(closed[i] * (1 - t) + closed[i + 1] * t)
    return np.array(out), total


def to_px(pts):
    out = np.empty_like(pts)
    out[:, 0] = pts[:, 0] * SCALE
    out[:, 1] = (H_M - pts[:, 1]) * SCALE
    return np.round(out).astype(np.int32)


def draw_zebra(img, path, scale):
    """Black/white zebra band across the lane at path[0] (start/finish)."""
    p = path[0]
    t = path[1] - path[-1]
    t = t / np.linalg.norm(t)
    nrm = np.array([-t[1], t[0]])
    band_len = 0.28
    nx = 7
    for row in range(2):
        for j in range(nx):
            if (j + row) % 2 == 0:
                continue
            a = -LANE_W / 2 + LANE_W * j / nx
            b = -LANE_W / 2 + LANE_W * (j + 1) / nx
            s0 = -band_len / 2 + band_len * row / 2
            s1 = s0 + band_len / 2
            quad = []
            for s, q in ((s0, a), (s1, a), (s1, b), (s0, b)):
                v = p + t * s + nrm * q
                quad.append([v[0] * scale, (H_M - v[1]) * scale])
            cv2.fillConvexPoly(img, np.round(np.array(quad)).astype(np.int32), 25)


def main():
    raw, corners = fillet_closed(CORNERS, CORNER_RADII)
    path, total = resample_closed(raw, 2400)
    start_wp = np.array(CORNERS[0], dtype=float)
    idx = int(np.argmin(np.linalg.norm(path - start_wp, axis=1)))
    path = np.roll(path, -idx, axis=0)
    min_radius = min(r for _, r in corners if r > 0) if corners else 0.0
    print(f"length={total:.2f}m min_corner_radius={min_radius:.2f}m")
    print(f"bounds x=[{path[:, 0].min():.2f},{path[:, 0].max():.2f}] "
          f"y=[{path[:, 1].min():.2f},{path[:, 1].max():.2f}]")

    pts_px = to_px(path)
    center = np.zeros((H_PX, W_PX), dtype=np.uint8)
    cv2.polylines(center, [pts_px], True, 255, 1, cv2.LINE_8)
    dist = cv2.distanceTransform(255 - center, cv2.DIST_L2, 5)
    half = LANE_W * 0.5 * SCALE
    img = np.full((H_PX, W_PX), 240, dtype=np.uint8)
    img[dist <= half] = 205
    img[(dist <= half + 2.2) & (dist > half - 2.2)] = 35
    draw_zebra(img, path, SCALE)

    out_dir = Path("worlds_sample/national2025")
    out_dir.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_dir / "track.png"), img)
    t = path[1] - path[-1]
    t = t / np.linalg.norm(t)
    heading = math.atan2(t[1], t[0])
    world = {
        "schema_version": 1,
        "id": "national2025",
        "track": {
            "image": "track.png",
            "width_m": W_M,
            "height_m": H_M,
            "start": {"x": round(float(path[0][0]), 3),
                      "y": round(float(path[0][1]), 3),
                      "yaw_rad": round(float(heading), 6)},
            "finish": {"x": round(float(path[0][0]), 3),
                       "y": round(float(path[0][1]), 3), "radius_m": 0.25},
            "fog_polygons": [],
        },
        "obstacles": [],
    }
    if "--write" in sys.argv:
        (out_dir / "world.json").write_text(json.dumps(world, indent=2) + "\n")
        prev = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        sp = pts_px[0]
        cv2.circle(prev, (int(sp[0]), int(sp[1])), 10, (0, 0, 255), 2)
        cv2.imwrite("/tmp/track_preview.png", prev)
        print("wrote", out_dir)
        print(json.dumps(world, indent=2))


if __name__ == "__main__":
    main()

