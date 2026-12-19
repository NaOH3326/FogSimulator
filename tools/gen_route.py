#!/usr/bin/env python3
"""Generate national2025 route.json, route header and preview image.

Run from repo root: python3 tools/gen_route.py --write
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gen_track as GT
from core import routegen as RG
from core.routegen import render_route_header

SCALE = 100  # route-planning grid px/m
W_M, H_M = GT.W_M, GT.H_M
LANE_W = GT.LANE_W
W_MASK, H_MASK = int(round(W_M * SCALE)), int(round(H_M * SCALE))

# Islands / rings (world metres, measured on the layout reference):
BL_C, BL_R = (1.628, 1.633), 0.5      # lower-left roundabout, R50 ring
BR_C, BR_R = (6.443, 0.836), 0.6      # lower-right roundabout, R60 ring
BM_C, BM_R = (3.896, 1.612), 0.5      # bottom-middle crossing loop, R50
# Straight-ring tangency points (ring centreline meets the tangent diagonal):
BL_TAN = (1.274, 1.987)               # BL diagonal y = x + 0.7065
BR_TAN = (6.019, 1.260)               # BR diagonal y = x - 4.75
BM_X = (3.896, 0.904)                 # X crossing below the teardrop island


def _ring(center, radius, deg0, step_deg, count):
    """Arc waypoints around an island; first/last coincide with the tangency."""
    pts = []
    for k in range(count):
        a = math.radians(deg0 + step_deg * k)
        pts.append((round(center[0] + radius * math.cos(a), 4),
                    round(center[1] + radius * math.sin(a), 4)))
    return pts


# Ordered waypoints forcing the full lap (360-degree rings, X crossing).
WAYPOINTS = [
    (1.867, 0.236),                       # start/finish zebra heading west
    (1.45, 0.236), (0.90, 0.24), (0.40, 0.38), (0.27, 0.90),
    # bottom-left corner curve onto the NE diagonal (y = x + 0.7065)
    (0.62, 1.33), (1.00, 1.71),
    # lower-left 360 ring (clockwise)
    *_ring(BL_C, BL_R, 135, -45, 8), BL_TAN,
    (1.55, 2.26), (1.99, 2.71),
    # left S snake + top-left R50-90 + top straight
    (2.27, 3.11), (2.12, 3.63), (1.57, 3.73),
    (0.97, 3.73), (0.43, 3.83), (0.23, 4.34), (0.38, 4.85),
    (0.89, 5.00), (1.49, 5.00), (2.00, 5.00), (2.60, 5.00),
    (3.20, 5.00), (3.64, 4.96),           # N3 top straight / parking split
    # outer top-right R50-90 instead of diagonal parking shortcut
    (4.15, 4.95), (4.55, 4.88), (4.82, 4.55), (4.86, 3.74),
    # tall serpentine E5 (includes obstacle leg)
    (4.91, 3.12), (4.97, 2.54), (5.40, 2.28), (5.84, 2.55),
    (5.90, 3.13), (5.90, 3.73), (5.90, 4.33), (6.05, 4.85),
    (6.56, 5.00), (7.04, 4.83), (7.17, 4.32), (7.17, 3.72),
    (7.17, 3.12), (7.14, 2.53), (6.84, 2.09),
    # lower-right 360 ring (counter-clockwise)
    *_ring(BR_C, BR_R, 135, 45, 8), BR_TAN,
    (5.70, 0.95), (5.39, 0.63), (5.00, 0.29), (4.35, 0.47),
    # bottom-middle loop through the X crossing
    BM_X, *_ring(BM_C, BM_R, 225, -45, 7), BM_X,
    (3.67, 0.71), (3.24, 0.33),
    # bottom straight back to finish (approaching from east heading west)
    (2.69, 0.24), (2.09, 0.24), (1.867, 0.236),
]
OBSTACLE_CENTER = (GT.OBSTACLE["x"], GT.OBSTACLE["y"])
# Center the route in the corridor between box and road edge.
OBSTACLE_OFFSET_M = 0.050  # shift right of travel direction around obstacle
OBSTACLE_SPAN_M = 0.60


def _road_mask_100():
    img, road200, _summary = GT.build_track(
        GT.Path("tools/assets/national2025_layout.png"))
    m = cv2.resize(road200.astype(np.uint8) * 255, (W_MASK, H_MASK),
                   interpolation=cv2.INTER_AREA) > 127
    return m


def _world_to_px(x, y):
    return RG._world_to_px(x, y, W_M, H_M, W_MASK, H_MASK)


def _px_to_world(px, py):
    return RG._px_to_world(px, py, W_M, H_M, W_MASK, H_MASK)


def _snap_to_road(mask, dt, x, y, radius_m=0.22):
    return RG._snap_to_road(mask, dt, x, y, SCALE, W_M, H_M, W_MASK, H_MASK,
                            radius_m=radius_m)


def _astar(mask, dt, start, goal):
    return RG._astar(mask, dt, start, goal, SCALE, LANE_W)


def _resample_closed(pts, step=0.02):
    return RG._resample_closed(pts, step)


def _smooth_closed(pts, rounds=2):
    return RG._smooth_closed(pts, rounds)


def _curvature_array(route, h=0.18):
    return RG._curvature_array(route, h)


def _min_curvature_smooth(route, dt, target=2.35, iters=800, min_clear=0.098):
    return RG._min_curvature_smooth(route, dt, SCALE, W_M, H_M, W_MASK, H_MASK,
                                    target=target, iters=iters, min_clear=min_clear)


def build_route():
    mask = _road_mask_100()
    dt = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5)
    snapped = [_snap_to_road(mask, dt, x, y) for x, y in WAYPOINTS]
    all_px = []
    for a, b in zip(snapped[:-1], snapped[1:]):
        seg = _astar(mask, dt, a, b)
        if all_px and seg and seg[0] == all_px[-1]:
            seg = seg[1:]
        all_px.extend(seg)
    world = [_px_to_world(px, py) for px, py in all_px]
    dense, total0 = _resample_closed(world, step=0.02)
    # Smooth A* grid kinks while preserving corners.
    dense = _smooth_closed(dense, rounds=4)
    route, total = _resample_closed(dense, step=0.03)
    # Rotate closed route so point 0 is the start/finish position.
    d_start = np.hypot(route[:, 0] - WAYPOINTS[0][0],
                       route[:, 1] - WAYPOINTS[0][1])
    idx0 = int(np.argmin(d_start))
    route = np.roll(route, -idx0, axis=0)
    # Snap exact start (finish) pose to the documented start coordinate.
    route[0] = np.array(WAYPOINTS[0], dtype=np.float64)
    # Bake obstacle avoidance into the route: smooth rightward offset near
    # the static box because it intrudes from the left lane edge.
    ox, oy = OBSTACLE_CENTER
    di = np.hypot(route[:, 0] - ox, route[:, 1] - oy)
    i_obs = int(np.argmin(di))
    # cumulative arclength
    closed = np.vstack([route, route[:1]])
    seg = np.hypot(np.diff(closed[:, 0]), np.diff(closed[:, 1]))
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    L = float(cum[-1])
    s_obs = float(cum[i_obs])
    routed = route.copy()
    n = len(route)
    for i in range(n):
        # tangent from neighbours on the closed route
        a = route[(i - 2) % n]
        b = route[(i + 2) % n]
        tx, ty = b[0] - a[0], b[1] - a[1]
        nr = math.hypot(tx, ty)
        if nr < 1e-9:
            continue
        tx /= nr; ty /= nr
        ds = abs(cum[i] - s_obs)
        ds = min(ds, L - ds)
        if ds >= OBSTACLE_SPAN_M:
            continue
        w = 0.5 * (1.0 + math.cos(math.pi * ds / OBSTACLE_SPAN_M))
        # right normal = (ty, -tx)
        routed[i, 0] += OBSTACLE_OFFSET_M * w * ty
        routed[i, 1] += -OBSTACLE_OFFSET_M * w * tx
    # Round the few junction kinks to feasible curvature without changing the
    # ordinary R50 corners; then resample and restore the exact start index.
    routed = _min_curvature_smooth(routed, dt)
    routed, total = _resample_closed(routed, step=0.03)
    d_start = np.hypot(routed[:, 0] - WAYPOINTS[0][0],
                       routed[:, 1] - WAYPOINTS[0][1])
    idx0 = int(np.argmin(d_start))
    routed = np.roll(routed, -idx0, axis=0)
    routed[0] = np.array(WAYPOINTS[0], dtype=np.float64)
    return routed, total, dt, idx0


def _self_intersections(route, min_gap=8):
    """Return (i, j) index pairs of non-adjacent route segments crossing."""
    p = np.asarray(route, dtype=np.float64)
    n = len(p)
    q = np.roll(p, -1, axis=0)          # segment i: p[i] -> p[i+1]
    hits = []
    for i in range(n):
        # non-adjacent segments only, skipping the wrap-around neighbours
        j0 = i + min_gap
        j1 = n - (min_gap - i) if i < min_gap else n
        if j1 <= j0:
            continue
        js = np.arange(j0, j1)
        c = p[js]
        s = q[js] - c
        r = q[i] - p[i]
        den = r[0] * s[:, 1] - r[1] * s[:, 0]
        ok = np.abs(den) > 1e-12
        if not np.any(ok):
            continue
        ca = c[ok] - p[i]
        t = (ca[:, 0] * s[ok, 1] - ca[:, 1] * s[ok, 0]) / den[ok]
        u = (ca[:, 0] * r[1] - ca[:, 1] * r[0]) / den[ok]
        cross = (t > 0.0) & (t < 1.0) & (u > 0.0) & (u < 1.0)
        for k in np.nonzero(cross)[0]:
            j = int(js[ok][k])
            if j - i >= min_gap and n - (j - i) >= min_gap:
                hits.append((i, j))
    return hits


def _validate_route(route, dt):
    n = len(route)
    cl = np.vstack([route, route[:1]])
    seg = np.hypot(np.diff(cl[:, 0]), np.diff(cl[:, 1]))
    length = float(seg.sum())
    # clearance to the nearest road edge (excludes off-track)
    clear = []
    for x, y in route:
        px, py = _world_to_px(x, y)
        clear.append(float(dt[py, px]) / SCALE)
    min_clear = min(clear)
    # distance from obstacle centre to route and lateral side check
    ox, oy = OBSTACLE_CENTER
    d_obs = np.hypot(route[:, 0] - ox, route[:, 1] - oy)
    i = int(np.argmin(d_obs))
    # obstacle box right edge x = ox + 0.07; route should be to the right
    side_clear = (route[i, 0] - (ox + 0.07))  # centreline minus box right edge
    ks = _curvature_array(route, h=0.20)
    xi = _self_intersections(route)
    return {
        "points": n,
        "length_m": round(length, 3),
        "min_road_clearance_m": round(min_clear, 3),
        "max_curvature_1_m": round(float(np.abs(ks).max()), 3),
        "p99_curvature_1_m": round(float(np.percentile(np.abs(ks), 99)), 3),
        "self_intersections": [
            (round(float(route[i, 0]), 3), round(float(route[i, 1]), 3))
            for i, j in xi
        ],
        "obstacle_index": i,
        "obstacle_nearest_route_m": round(float(d_obs[i]), 3),
        "route_x_at_obstacle": round(float(route[i, 0]), 3),
        "route_y_at_obstacle": round(float(route[i, 1]), 3),
        "obstacle_right_edge_gap_m": round(float(side_clear), 3),
    }


def _write_header(route):
    pts = [[round(float(x), 4), round(float(y), 4)] for x, y in route]
    closed = np.vstack([route, route[:1]])
    length = float(np.hypot(np.diff(closed[:, 0]), np.diff(closed[:, 1])).sum())
    text = render_route_header(
        {"id": "national2025", "closed": True, "length_m": round(length, 3),
         "points": pts},
        name="national2025",
    )
    Path("user/examples/c/national2025_route.h").write_text(text, encoding="utf-8")


def main():
    route, total, dt, idx0 = build_route()
    info = _validate_route(route, dt)
    print(json.dumps(info, indent=2))
    # preview overlay
    img = cv2.imread("samples/worlds/national2025/track.png", 0)
    if img is not None:
        vis = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        sc = 200
        pts = np.round(np.stack([route[:, 0] * sc,
                                 (H_M - route[:, 1]) * sc], axis=1)).astype(np.int32)
        cv2.polylines(vis, [pts], True, (0, 0, 255), 2, cv2.LINE_AA)
        cv2.circle(vis, tuple(pts[0]), 6, (0, 255, 0), -1)
        ox, oy = OBSTACLE_CENTER
        cv2.circle(vis, (int(ox * sc), int((H_M - oy) * sc)), 5, (255, 0, 255), 2)
        cv2.imwrite("/tmp/route_preview.png", vis)
    if "--write" in sys.argv:
        out = {
            "id": "national2025",
            "description": "Full complex-element lap route: both roundabouts "
                           "(lower-left R50, lower-right R60) driven as full "
                           "360 ring loops at the straight-ring tangency so "
                           "the route self-intersects there; the bottom-middle "
                           "loop followed along the lane centreline through "
                           "its self-intersecting X crossing; outer top-right "
                           "corner, tall serpentine with obstacle avoidance "
                           "and bottom straight",
            "closed": True,
            "length_m": info["length_m"],
            "points": [[round(float(x), 4), round(float(y), 4)] for x, y in route],
        }
        Path("samples/worlds/national2025/route.json").write_text(
            json.dumps(out, ensure_ascii=False) + "\n", encoding="utf-8")
        _write_header(route)
        print(f"wrote route.json ({len(route)} pts, {info['length_m']} m) "
              f"and user/examples/c/national2025_route.h")


if __name__ == "__main__":
    main()
