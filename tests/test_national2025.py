from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import cv2
import pytest

from portal.worlds import validate_vehicle_fits_world, validate_world_data
from worker import worldgen

ROOT = Path(__file__).resolve().parents[1]
WORLD_DIR = ROOT / "worlds_sample" / "national2025"


def _load_lap_demo():
    spec = importlib.util.spec_from_file_location(
        "lap_demo", ROOT / "client" / "examples" / "lap_demo.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_national2025_world_is_valid_and_generates():
    world = json.loads((WORLD_DIR / "world.json").read_text())
    vehicle = json.loads((ROOT / "vehicles_sample" / "demo_car.json").read_text())
    validate_world_data(world, name="national2025", directory=WORLD_DIR)
    validate_vehicle_fits_world(world, vehicle)
    assert world["track"]["width_m"] == pytest.approx(7.416)
    assert world["track"]["height_m"] == pytest.approx(5.235)
    start = world["track"]["start"]
    assert start["yaw_rad"] == pytest.approx(3.141593, abs=1e-5)
    img = cv2.imread(str(WORLD_DIR / "track.png"), cv2.IMREAD_UNCHANGED)
    assert img is not None and img.shape[0] > 800 and img.shape[1] > 1200
    scene = worldgen.build_scene_text(world, vehicle, "/dev/shm/fogsim/x/state.bin")
    assert "size 7.416 5.235" in scene
    assert "start 2.76 0.62 3.14159" in scene
    wbt = worldgen.build_world_wbt(
        world, vehicle, str(WORLD_DIR / "track.png"), "/tmp/sid",
        "/dev/shm/fogsim/x/state.bin")
    assert "Plane { size 7.416 5.235 }" in wbt
    assert "Box { size 7.416 0.1 5.235 }" in wbt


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
