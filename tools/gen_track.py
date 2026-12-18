#!/usr/bin/env python3
"""Generate the complete 2025 national smart-car preliminary track.

Source: the official schematic in
``worlds_sample/national2025/layout_reference.png`` (7.416 m x 5.235 m field,
42.008 m total track length, 58 pieces).  The drawing contains every complex
element: four roundabout / loop islands, the slanted parking branch, the
charging parking lot, the temporary parking bay and the obstacle box marked
"障碍".  We extract the driveable road area from the schematic so the texture
preserves the real topology instead of approximating it with a single loop.

Texture gray levels: road = 205, lane boundaries = 35, off-track = 240, start
zebra = 25.  Static obstacles are rendered as 3D solids by worker/worldgen.py
from world.json; the black block is removed from the texture so the lane is
continuous underneath.

Run from the repo root:
    python3 tools/gen_track.py --write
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
LANE_W = 0.45  # boundary-line centre to boundary-line centre (measured)
W_PX = int(round(W_M * SCALE))
H_PX = int(round(H_M * SCALE))

# Pixel calibration of layout_reference.png (2000 x 1366): union of the thick
# boundary components; aspect ratio 1535/1085 = 7.416/5.235.
REF_W, REF_H = 2000, 1366
REF_CROP = (137, 166, 1535, 1085)  # x0, y0, width, height (outer road edge)
# Zebra bar centre measured on the bottom straight (heading west) and lane
# centreline measured between the two dark boundary centrelines.
START = (1.867, 0.236, math.pi)
# Black obstacle block in the right vertical lane, against the left boundary.
OBSTACLE_BBOX = (1312, 473, 28, 50)  # px in reference image
OBSTACLE = {
    "id": "obstacle_box",
    "type": "box",
    "x": 5.742,
    "y": 3.635,
    "size_m": [0.14, 0.24, 0.15],
    "yaw_rad": 0.0,
}


def extract_road_mask(ref_path: Path = Path(
        "worlds_sample/national2025/layout_reference.png")) -> np.ndarray:
    """Extract the connected driveable road mask from the reference drawing.

    Thick black lane boundaries are the connected dark components larger than
    800 px.  Flood-filling white background from the corner leaves every
    region enclosed by boundaries; the largest enclosed region is the full
    connected road network (all branches, loops and parking bays).  Labels,
    measurements, zebra bars, title and legend stay out of the boundary mask.
    """
    img = cv2.imread(str(ref_path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise FileNotFoundError(f"cannot read reference image: {ref_path}")
    if img.shape != (REF_H, REF_W):
        raise ValueError(f"unexpected reference image size {img.shape}; "
                         f"expected {(REF_H, REF_W)}")
    dark = (img < 130).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(dark, 8)
    bnd = np.zeros_like(dark)
    kept = 0
    for i in range(1, n):
        area = int(stats[i, cv2.CC_STAT_AREA])
        x = int(stats[i, cv2.CC_STAT_LEFT])
        y = int(stats[i, cv2.CC_STAT_TOP])
        if area >= 800 and x < 1700 and y > 120:
            bnd[labels == i] = 1
            kept += 1
    if kept < 5:
        raise RuntimeError(f"only {kept} boundary components found")
    bnd = cv2.morphologyEx(bnd, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    free = (1 - bnd).astype(np.uint8)
    ffmask = np.zeros((img.shape[0] + 2, img.shape[1] + 2), np.uint8)
    cv2.floodFill(free, ffmask, (0, 0), 2)
    enclosed = ((bnd == 0) & (free != 2)).astype(np.uint8)
    n2, labels2, stats2, _ = cv2.connectedComponentsWithStats(enclosed, 4)
    if n2 <= 1:
        raise RuntimeError("no enclosed road region found")
    idx = 1 + int(np.argmax(stats2[1:, cv2.CC_STAT_AREA]))
    road = (labels2 == idx).astype(np.uint8)
    # Restore the road under the static obstacle box (rendered separately).
    # The black box overlaps the lane's left boundary line by 4 px; only fill
    # the driveable interior x >= 1316 so the lane keeps its normal width.
    _ox, oy, ow, oh = OBSTACLE_BBOX
    road[oy:oy + oh, 1316:_ox + ow] = 1
    road = cv2.morphologyEx(road, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    return road


def _draw_zebra(img: np.ndarray, x: float, y: float, heading: float,
                lane_w: float, scale: float) -> None:
    """Black/white zebra band across the lane at (x, y) heading `heading`."""
    t = np.array([math.cos(heading), math.sin(heading)])
    nrm = np.array([-t[1], t[0]])
    p = np.array([x, y])
    band_len = 0.28
    nx = 9
    rows = 2
    for row in range(rows):
        for j in range(nx):
            if (j + row) % 2 == 0:
                continue
            a = -lane_w / 2 + lane_w * j / nx
            b = -lane_w / 2 + lane_w * (j + 1) / nx
            s0 = -band_len / 2 + band_len * row / rows
            s1 = s0 + band_len / rows
            quad = []
            for s, q in ((s0, a), (s1, a), (s1, b), (s0, b)):
                v = p + t * s + nrm * q
                quad.append([v[0] * scale, (H_M - v[1]) * scale])
            cv2.fillConvexPoly(img, np.round(np.array(quad)).astype(np.int32), 25)


def build_track(ref_path: Path):
    """Return (clean track texture, road mask, summary dict)."""
    src_road = extract_road_mask(ref_path)
    x0, y0, cw, ch = REF_CROP
    crop = (src_road[y0:y0 + ch, x0:x0 + cw] * 255).astype(np.uint8)
    resized = cv2.resize(crop, (W_PX, H_PX), interpolation=cv2.INTER_LINEAR)
    road = resized > 127
    # Remove tiny off-track specks left by labels / tick marks in the source
    # schematic; real roundabout islands are > 10,000 px at 200 px/m.
    nh, hl, hs, _ = cv2.connectedComponentsWithStats((~road).astype(np.uint8), 4)
    for i in range(1, nh):
        if int(hs[i, cv2.CC_STAT_AREA]) < 500:
            x, y, w, h = [int(hs[i, k]) for k in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP,
                                                  cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT)]
            if x > 1 and y > 1 and x + w < W_PX - 1 and y + h < H_PX - 1:
                road[hl == i] = True
    # Boundary ring sits just outside the driveable interior so the distance
    # between boundary centre lines matches LANE_W (0.45 m).
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    dil = cv2.dilate(road.astype(np.uint8), k) > 0
    ring = dil & ~road
    img = np.full((H_PX, W_PX), 240, dtype=np.uint8)
    img[road] = 205
    img[ring] = 35
    _draw_zebra(img, START[0], START[1], START[2], LANE_W, SCALE)
    # Summary metrics and enclosed off-track holes (islands / infield).
    px_per_m_x = cw / W_M
    area_m2 = float(src_road.sum()) / (px_per_m_x * (ch / H_M))
    holes_mask = (~road).astype(np.uint8)
    nh, hl, hs, hc = cv2.connectedComponentsWithStats(holes_mask, 4)
    islands = []
    for i in range(1, nh):
        x, y, w, h = [int(hs[i, k]) for k in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP,
                                              cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT)]
        if x <= 1 or y <= 1 or x + w >= W_PX - 1 or y + h >= H_PX - 1:
            continue  # outside background touches the texture border
        if int(hs[i, cv2.CC_STAT_AREA]) < 400:
            continue
        cx, cy = hc[i]
        islands.append({
            "area_m2": round(float(hs[i, cv2.CC_STAT_AREA]) / (SCALE * SCALE), 3),
            "x": round(float(cx) / SCALE, 3),
            "y": round(float(H_PX - cy) / SCALE, 3),
        })
    summary = {
        "field_m": [W_M, H_M],
        "lane_width_m": LANE_W,
        "road_area_m2": round(area_m2, 2),
        "approx_length_m": round(area_m2 / LANE_W, 2),
        "islands": islands,
    }
    return img, road, summary


def build_world_json() -> dict:
    return {
        "schema_version": 1,
        "id": "national2025",
        "description": "2025 全国大学生智能车竞赛完全模型组预赛完整赛道"
                       "（环岛、停车区、充电停车场、障碍）",
        "track": {
            "image": "track.png",
            "width_m": W_M,
            "height_m": H_M,
            "lane_width_m": LANE_W,
            "start": {"x": START[0], "y": START[1],
                      "yaw_rad": round(START[2], 6)},
            "finish": {"x": START[0], "y": START[1], "radius_m": 0.25},
            "fog_polygons": [],
        },
        "obstacles": [dict(OBSTACLE)],
    }


def main() -> None:
    ref_path = Path("worlds_sample/national2025/layout_reference.png")
    img, road, summary = build_track(ref_path)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    ys, xs = np.nonzero(img < 230)
    print(f"texture {img.shape[1]}x{img.shape[0]} dark bbox "
          f"x=[{xs.min()},{xs.max()}] y=[{ys.min()},{ys.max()}]")
    world = build_world_json()
    if "--write" in sys.argv:
        out_dir = Path("worlds_sample/national2025")
        out_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out_dir / "track.png"), img)
        (out_dir / "world.json").write_text(
            json.dumps(world, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        prev = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        sp = (int(round(START[0] * SCALE)),
              int(round((H_M - START[1]) * SCALE)))
        cv2.circle(prev, sp, 10, (0, 0, 255), 2)
        cv2.imwrite("/tmp/track_preview.png", prev)
        print("wrote", out_dir)
        print(json.dumps(world, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
