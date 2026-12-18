from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from portal.worlds import validate_vehicle_fits_world, validate_world_data
from worker import worldgen

ROOT = Path(__file__).resolve().parents[1]
WORLD_DIR = ROOT / "samples" / "worlds" / "national2025"


def _load_lap_demo():
    spec = importlib.util.spec_from_file_location(
        "lap_demo", ROOT / "user" / "examples" / "py" / "lap_demo.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_national2025_world_is_valid_and_generates():
    world = json.loads((WORLD_DIR / "world.json").read_text())
    vehicle = json.loads((ROOT / "samples" / "vehicles" / "demo_car.json").read_text())
    validate_world_data(world, name="national2025", directory=WORLD_DIR)
    validate_vehicle_fits_world(world, vehicle)
    assert world["track"]["width_m"] == pytest.approx(7.416)
    assert world["track"]["height_m"] == pytest.approx(5.235)
    assert world["track"]["lane_width_m"] == pytest.approx(0.45)
    start = world["track"]["start"]
    assert start["yaw_rad"] == pytest.approx(3.141593, abs=1e-5)
    assert start["x"] == pytest.approx(1.867, abs=0.01)
    assert start["y"] == pytest.approx(0.236, abs=0.01)
    assert len(world["obstacles"]) == 1
    ob = world["obstacles"][0]
    assert ob["type"] == "box"
    assert ob["x"] == pytest.approx(5.742, abs=0.01)
    assert ob["y"] == pytest.approx(3.635, abs=0.01)
    img = cv2.imread(str(WORLD_DIR / "track.png"), cv2.IMREAD_UNCHANGED)
    assert img is not None and img.shape[0] > 800 and img.shape[1] > 1200
    # Outer road edge fills the official 7.416 m x 5.235 m field.
    road = img < 230
    ys, xs = road.nonzero()
    assert xs.min() <= 2 and xs.max() >= img.shape[1] - 3
    assert ys.min() <= 2 and ys.max() >= img.shape[0] - 3
    # Full complex track (not the old single loop): texture has the four
    # roundabout/loop islands plus the infield as enclosed off-track holes.
    holes = (img > 220).astype(np.uint8)
    nh, _labels, stats, _cent = cv2.connectedComponentsWithStats(holes, 4)
    inner_holes = []
    for i in range(1, nh):
        x, y, w, h = [int(stats[i, k]) for k in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP,
                                                cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT)]
        if x > 2 and y > 2 and x + w < img.shape[1] - 2 and y + h < img.shape[0] - 2:
            inner_holes.append(int(stats[i, cv2.CC_STAT_AREA]))
    assert sum(1 for a in inner_holes if 5000 < a < 50000) == 4
    # Full route through the complex elements (loops + serpentine + obstacle)
    route = json.loads((WORLD_DIR / "route.json").read_text())
    pts = np.array(route["points"], dtype=float)
    assert route["closed"] is True
    assert len(pts) > 1000
    seg = np.hypot(np.diff(np.vstack([pts, pts[:1]]), axis=0)[:, 0],
                   np.diff(np.vstack([pts, pts[:1]]), axis=0)[:, 1])
    length = float(seg.sum())
    assert 33.0 < length < 40.0
    assert np.hypot(pts[0, 0] - start["x"], pts[0, 1] - start["y"]) < 0.01
    assert (WORLD_DIR / "route.json").is_file()
    assert (ROOT / "user" / "examples" / "c" / "national2025_route.h").is_file()
    # Obstacle avoidance: route is shifted right of the box right edge.
    obs_xy = np.array([ob["x"], ob["y"]])
    i_obs = int(np.argmin(np.hypot(pts[:, 0] - obs_xy[0], pts[:, 1] - obs_xy[1])))
    assert pts[i_obs, 0] - (ob["x"] + ob["size_m"][0] / 2.0) > 0.12
    # Driveable road area corresponds to the full complex track (not the old
    # 22 m single loop): interior road ~205, background 240, boundary 35.
    road_px = int(((img >= 150) & (img < 230)).sum())
    approx_len = road_px / (200.0 * 200.0) / 0.45
    assert 30.0 < approx_len < 45.0
    scene = worldgen.build_scene_text(world, vehicle, "/dev/shm/fogsim/x/state.bin")
    assert "size 7.416 5.235" in scene
    assert "start 1.867 0.236 3.14159" in scene
    assert "obstacle box 5.742 3.635 0.14 0.24 0.15" in scene
    assert "camera 1280 720 120 2" in scene
    assert "camera_mount 0.085 0 0.2 -5" in scene
    wbt = worldgen.build_world_wbt(
        world, vehicle, str(WORLD_DIR / "track.png"), "/tmp/sid",
        "/dev/shm/fogsim/x/state.bin")
    assert "Plane { size 7.416 5.235 }" in wbt
    assert "Plane { size 2 9.235 }" in wbt or "Plane { size 2 9.235" in wbt
    assert "Box { size 11.416 0.1 9.235 }" in wbt
    assert "obstacle_box" in wbt


def _synthetic_frame(*, zebra: bool) -> bytes:
    # RGB888: sky (140,166,199), off-track (186,193,201), road (166,173,181).
    h, w = 480, 640
    import numpy as np
    img = np.empty((h, w, 3), dtype=np.uint8)
    img[:] = (140, 166, 199)
    img[270:, :] = (186, 193, 201)
    img[300:, 200:440] = (166, 173, 181)
    img[300:, 196:202] = (35, 35, 35)
    img[300:, 438:444] = (35, 35, 35)
    if zebra:
        for x in range(220, 420, 60):
            img[340:420, x:x + 20] = (25, 25, 25)
    return img.tobytes()


def test_lap_demo_lane_center_and_finish_detection():
    demo = _load_lap_demo()
    obs = demo.analyze_lane(_synthetic_frame(zebra=False), 640, 480)
    assert obs.center_px == pytest.approx(320.0, abs=12.0)
    assert obs.error == pytest.approx(0.0, abs=0.04)
    assert obs.finish_score < 0.1
    assert obs.rows_used > 10
    zobs = demo.analyze_lane(_synthetic_frame(zebra=True), 640, 480)
    assert zobs.finish_score > 0.28
