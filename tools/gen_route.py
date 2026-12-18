#!/usr/bin/env python3
"""Generate the full complex-element lap route for national2025.

The road network contains two roundabouts (bottom-left R50 ring, bottom-right
R60 ring), a bottom-middle crossing loop (teardrop island, two diagonal legs
crossing at an X), a tall serpentine (E5) with the obstacle on its middle leg,
plus the parking/charging branches.  A local centerline follower otherwise
shortcuts at intersections, so this tool builds an ordered full-course route
by A* pathfinding through the driveable mask (distance-transform weighted to
stay centered) between explicit waypoints that force the loop detours.

Roundabout rule: each roundabout ring is a full circle tangent to a diagonal
straight.  The route must enter the ring at the straight-ring tangency, go
all the way round the island (360 degrees) and leave at the same tangency, so
the loop touches the straight and the route self-intersects there.  The
bottom-middle loop has no bypass: it is driven by the lane centreline through
its X crossing, which also makes the route self-intersect at the X.

Outputs:
  worlds_sample/national2025/route.json   (world coordinates, closed lap)
  client/examples/national2025_route.h    (embedded C arrays for lap_demo.c)
  /tmp/route_preview.png                  (debug overlay)

Run from repo root:
    python3 tools/gen_route.py --write
"""
from __future__ import annotations

import heapq
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_track as GT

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


# Ordered waypoints (world metres) forcing a full lap:
# bottom straight -> lower-left roundabout (full 360 clockwise ring at the
# tangency, route self-touches the diagonal there) -> left snake & top straight
# -> outer top-right -> tall serpentine (obstacle) -> lower-right roundabout
# (full 360 counter-clockwise ring at the tangency, route self-touches) ->
# bottom-middle crossing loop (lane centreline: entry leg -> ring -> exit leg,
# legs cross at the X so the route self-intersects there) -> bottom straight.
WAYPOINTS = [
    (1.867, 0.236),                       # start/finish zebra heading west
    (1.45, 0.236), (0.90, 0.24), (0.40, 0.38), (0.27, 0.90),
    # bottom-left corner curve onto the NE diagonal (y = x + 0.7065)
    (0.62, 1.33), (1.00, 1.71),
    # lower-left roundabout: clockwise full 360 ring around the island,
    # entering and exiting at the straight-ring tangency BL_TAN.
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
    # lower-right roundabout: counter-clockwise full 360 ring around the
    # island, entering and exiting at the straight-ring tangency BR_TAN.
    *_ring(BR_C, BR_R, 135, 45, 8), BR_TAN,
    (5.70, 0.95), (5.39, 0.63), (5.00, 0.29), (4.35, 0.47),
    # bottom-middle crossing loop: natural lane centreline (no bypass):
    # entry diagonal -> X -> ring (270 clockwise around the island) -> X ->
    # exit diagonal; the two diagonals cross at BM_X, so the route
    # self-intersects there.
    BM_X, *_ring(BM_C, BM_R, 225, -45, 7), BM_X,
    (3.67, 0.71), (3.24, 0.33),
    # bottom straight back to finish (approaching from east heading west)
    (2.69, 0.24), (2.09, 0.24), (1.867, 0.236),
]
OBSTACLE_CENTER = (GT.OBSTACLE["x"], GT.OBSTACLE["y"])
# Center the route in the free corridor between the box right edge (x=5.812)
# and the road right edge (x=6.120).  Both sides then keep ~64 mm clearance
# for the 180 mm wide car.
OBSTACLE_OFFSET_M = 0.050  # shift right of travel direction around obstacle
OBSTACLE_SPAN_M = 0.60


def _road_mask_100():
    img, road200, _summary = GT.build_track(
        GT.Path("worlds_sample/national2025/layout_reference.png"))
    m = cv2.resize(road200.astype(np.uint8) * 255, (W_MASK, H_MASK),
                   interpolation=cv2.INTER_AREA) > 127
    return m


def _world_to_px(x, y):
    px = int(round(x / W_M * (W_MASK - 1)))
    py = int(round((1.0 - y / H_M) * (H_MASK - 1)))
    return max(0, min(W_MASK - 1, px)), max(0, min(H_MASK - 1, py))


def _px_to_world(px, py):
    x = px * W_M / (W_MASK - 1)
    y = (1.0 - py / (H_MASK - 1)) * H_M
    return x, y


def _snap_to_road(mask, dt, x, y, radius_m=0.22):
    """Snap a waypoint to the best-centered road cell nearby."""
    px, py = _world_to_px(x, y)
    r = int(math.ceil(radius_m * SCALE))
    best = None
    for dy in range(-r, r + 1):
        yy = py + dy
        if yy < 0 or yy >= H_MASK:
            continue
        for dx in range(-r, r + 1):
            xx = px + dx
            if xx < 0 or xx >= W_MASK or not mask[yy, xx]:
                continue
            d_w = math.hypot(dx, dy) / SCALE
            # Prefer nearby cells with high boundary clearance (lane centre).
            score = d_w + 0.25 * max(0.0, 0.20 - dt[yy, xx] / SCALE)
            if best is None or score < best[0]:
                best = (score, xx, yy)
    if best is None:
        raise RuntimeError(f"no road near waypoint ({x:.3f}, {y:.3f})")
    return best[1], best[2]


def _astar(mask, dt, start, goal):
    """8-neighbour A* weighted toward the lane centre."""
    sx, sy = start
    gx, gy = goal
    clear = 0.5 * LANE_W * SCALE
    pen_floor = 0.0
    pen_scale = 10.0

    def cell_pen(px, py):
        c = dt[py, px]
        v = max(0.0, 1.0 - c / max(clear, 1.0))
        return 1.0 + pen_scale * v * v + pen_floor

    start_i = sy * W_MASK + sx
    goal_i = gy * W_MASK + gx
    open_h = [(0.0, start_i)]
    came = {}
    gscore = {start_i: 0.0}
    closed = set()
    steps = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
             (1, 1, 1.41421356), (1, -1, 1.41421356),
             (-1, 1, 1.41421356), (-1, -1, 1.41421356))
    while open_h:
        _, cur = heapq.heappop(open_h)
        if cur in closed:
            continue
        if cur == goal_i:
            break
        closed.add(cur)
        cy, cx = divmod(cur, W_MASK)
        cg = gscore[cur]
        pc = cell_pen(cx, cy)
        for dx, dy, step in steps:
            nx, ny = cx + dx, cy + dy
            if nx < 0 or ny < 0 or nx >= W_MASK or ny >= H_MASK:
                continue
            if not mask[ny, nx]:
                continue
            ni = ny * W_MASK + nx
            if ni in closed:
                continue
            ng = cg + step * 0.5 * (pc + cell_pen(nx, ny))
            if ng < gscore.get(ni, 1e30):
                gscore[ni] = ng
                came[ni] = cur
                h = math.hypot(gx - nx, gy - ny)
                heapq.heappush(open_h, (ng + h, ni))
    if goal_i not in came and goal_i != start_i:
        raise RuntimeError(f"A* failed from {start} to {goal}")
    path = [goal_i]
    cur = goal_i
    while cur != start_i:
        cur = came[cur]
        path.append(cur)
    path.reverse()
    return [divmod(i, W_MASK)[::-1] for i in path]  # (px, py)


def _resample_closed(pts, step=0.02):
    p = np.asarray(pts, dtype=np.float64)
    closed = np.vstack([p, p[:1]])
    seg = np.hypot(np.diff(closed[:, 0]), np.diff(closed[:, 1]))
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    n = max(16, int(round(total / step)))
    targets = np.linspace(0.0, total, n, endpoint=False)
    out = np.empty((n, 2), dtype=np.float64)
    for i, s in enumerate(targets):
        k = int(np.searchsorted(cum, s, side="right") - 1)
        k = max(0, min(k, len(p) - 1))
        t = (s - cum[k]) / max(seg[k], 1e-12)
        out[i] = closed[k] * (1.0 - t) + closed[k + 1] * t
    return out, total


def _smooth_closed(pts, rounds=2):
    p = np.asarray(pts, dtype=np.float64)
    w = np.array([1.0, 4.0, 6.0, 4.0, 1.0]) / 16.0
    for _ in range(rounds):
        acc = np.zeros_like(p)
        for k, wk in enumerate(w):
            acc += wk * np.roll(p, k - 2, axis=0)
        p = acc
    return p


def _curvature_array(route, h=0.18):
    """Signed curvature of a uniformly sampled closed polyline."""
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


def _min_curvature_smooth(route, dt, target=2.35, iters=800, min_clear=0.098):
    """Locally round high-curvature kinks from the raw A* path.

    Only points whose curvature exceeds `target` are relaxed; regular R50
    corners keep their geometry and lap length.  A gentle distance-transform
    guard prevents the relaxation from cutting into a road edge/island.
    """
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
            px = np.clip(np.rint(p[:, 0] / W_M * (W_MASK - 1)).astype(int),
                         1, W_MASK - 2)
            py = np.clip(np.rint((1.0 - p[:, 1] / H_M) * (H_MASK - 1)).astype(int),
                         1, H_MASK - 2)
            low = dt[py, px] / SCALE < min_clear
            if np.any(low):
                gx = dt[py, px + 1] - dt[py, px - 1]
                gy = dt[py + 1, px] - dt[py - 1, px]
                mag = np.hypot(gx, gy)
                scale = np.where(low & (mag > 1e-9),
                                 np.minimum(0.004, mag * 0.5) / np.maximum(mag, 1e-9),
                                 0.0)
                p[:, 0] += gx * scale
                p[:, 1] -= gy * scale
    return p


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
    # Extra Gaussian smoothing removes A* grid kinks so curvature feedforward
    # stays quiet at 50 Hz; four 5-tap passes at 20 mm are still local enough
    # to preserve the R50 corners and obstacle corridor.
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
    xs = ", ".join(f"{x:.4f}" for x in route[:, 0])
    ys = ", ".join(f"{y:.4f}" for y in route[:, 1])
    lines = [
        "/* Auto-generated by tools/gen_route.py --write. Do not edit. */",
        "#ifndef NATIONAL2025_ROUTE_H",
        "#define NATIONAL2025_ROUTE_H",
        f"#define NATIONAL2025_ROUTE_N {len(route)}",
        "static const float NATIONAL2025_ROUTE_X[NATIONAL2025_ROUTE_N] = {",
        xs,
        "};",
        "static const float NATIONAL2025_ROUTE_Y[NATIONAL2025_ROUTE_N] = {",
        ys,
        "};",
        "#endif",
        "",
    ]
    Path("client/examples/national2025_route.h").write_text(
        "\n".join(lines), encoding="utf-8")


def main():
    route, total, dt, idx0 = build_route()
    info = _validate_route(route, dt)
    print(json.dumps(info, indent=2))
    # preview overlay
    img = cv2.imread("worlds_sample/national2025/track.png", 0)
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
        Path("worlds_sample/national2025/route.json").write_text(
            json.dumps(out, ensure_ascii=False) + "\n", encoding="utf-8")
        _write_header(route)
        print(f"wrote route.json ({len(route)} pts, {info['length_m']} m) "
              f"and client/examples/national2025_route.h")


if __name__ == "__main__":
    main()
