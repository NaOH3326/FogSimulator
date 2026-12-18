from __future__ import annotations

import copy
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from portal.validation import ValidationError, valid_name
from portal.vehicles import (
    list_vehicles, upload_vehicle, validate_vehicle_data, validate_vehicle_file,
)
from portal.worlds import (
    list_worlds, upload_world, validate_vehicle_fits_world, validate_world_data,
)


def _expect_error(fn, *args, contains="", **kwargs):
    with pytest.raises(ValidationError) as ei:
        fn(*args, **kwargs)
    if contains:
        assert contains in str(ei.value), str(ei.value)


def test_names_and_valid_samples(sample_world, sample_vehicle):
    for good in ("a", "A", "demo", "a.b-c_1", "x" * 64):
        assert valid_name(good)
    for bad in (".", "..", "-x", ".x", "a/b", "", "x" * 65, "has space", "é"):
        assert not valid_name(bad)
    validate_world_data(sample_world, name="demo")
    validate_vehicle_data(sample_vehicle, name="demo_car")
    validate_vehicle_fits_world(sample_world, sample_vehicle)


def test_world_validator_errors(sample_world):
    w = copy.deepcopy(sample_world)
    w["track"]["image"] = "other.png"
    _expect_error(validate_world_data, w, contains="track.image")
    w = copy.deepcopy(sample_world)
    w["track"]["fog_polygons"] = [[[0, 0], [2, 0], [1, 0.2], [2, 2]]]
    _expect_error(validate_world_data, w, contains="convex")
    w = copy.deepcopy(sample_world)
    w["obstacles"].append({"type": "barrel", "x": 5.95, "y": 2.0,
                           "diameter_m": 0.4, "height_m": 0.5})
    _expect_error(validate_world_data, w, contains="inside the field")
    w = copy.deepcopy(sample_world)
    w["track"]["start"] = {"x": 2.35, "y": 1.55, "yaw_rad": 0.0}
    _expect_error(validate_world_data, w, contains="start must not overlap")
    w = copy.deepcopy(sample_world)
    w["track"]["width_m"] = 201
    _expect_error(validate_world_data, w, contains="width_m")
    w = copy.deepcopy(sample_world)
    w["track"]["fog_polygons"] = [[[0, 0], [1, 0], [1, 1]]] * 65
    _expect_error(validate_world_data, w, contains="too many fog")
    w = copy.deepcopy(sample_world)
    w["obstacles"] = [{"type": "box", "x": 1, "y": 2, "size_m": [0.4, 0.4, 0.5],
                       "yaw_rad": 0.0}] * 201
    _expect_error(validate_world_data, w, contains="too many obstacles")
    w = copy.deepcopy(sample_world)
    w["id"] = "other"
    _expect_error(validate_world_data, w, name="demo", contains="equal world name")
    w = copy.deepcopy(sample_world)
    w["track"]["start"]["x"] = float("nan")
    _expect_error(validate_world_data, w, contains="finite")


def test_world_background_pedestrian_motion_qr_validators(sample_world):
    w = copy.deepcopy(sample_world)
    w["background"] = "stars"
    w["qr_codes"] = [{"id": "qr1", "content": "abc", "x": 1.0, "y": 2.0,
                      "size_m": 0.25, "height_m": 0.25, "yaw_rad": 0.0}]
    w["obstacles"].append({
        "id": "ped1", "type": "pedestrian", "x": 1.0, "y": 1.0,
        "diameter_m": 0.4, "height_m": 1.65, "mass_kg": 0.5,
        "motion": {"mode": "loop", "speed_mps": 0.8,
                   "waypoints": [[1.0, 1.0], [2.0, 1.0]]},
    })
    validate_world_data(w, name="demo")

    bad = copy.deepcopy(w)
    bad["background"] = "neon"
    _expect_error(validate_world_data, bad, contains="background")
    bad = copy.deepcopy(w)
    bad["qr_codes"][0]["content"] = "x" * 301
    _expect_error(validate_world_data, bad, contains="exceeds")
    bad = copy.deepcopy(w)
    bad["qr_codes"][0]["size_m"] = 3.0
    _expect_error(validate_world_data, bad, contains="size_m")
    bad = copy.deepcopy(w)
    bad["qr_codes"].append(dict(bad["qr_codes"][0]))
    _expect_error(validate_world_data, bad, contains="unique")
    bad = copy.deepcopy(w)
    bad["qr_codes"][0]["x"] = 99.0
    _expect_error(validate_world_data, bad, contains="inside the field")
    bad = copy.deepcopy(w)
    del bad["obstacles"][-1]["id"]
    _expect_error(validate_world_data, bad, contains="id is required")
    bad = copy.deepcopy(w)
    bad["obstacles"][-1]["motion"]["mode"] = "zigzag"
    _expect_error(validate_world_data, bad, contains="motion.mode")
    bad = copy.deepcopy(w)
    bad["obstacles"][-1]["motion"]["speed_mps"] = 9.0
    _expect_error(validate_world_data, bad, contains="speed_mps")
    bad = copy.deepcopy(w)
    bad["obstacles"][-1]["motion"]["waypoints"] = [[1.0, 1.0]]
    _expect_error(validate_world_data, bad, contains="waypoints")
    bad = copy.deepcopy(w)
    bad["obstacles"][-1]["motion"]["waypoints"][1] = [99.0, 1.0]
    _expect_error(validate_world_data, bad, contains="waypoints")
    bad = copy.deepcopy(w)
    bad["obstacles"][0]["motion"] = {"mode": "loop", "speed_mps": 0.5,
                                     "waypoints": [[1, 1], [2, 1]]}
    _expect_error(validate_world_data, bad, contains="only supported for pedestrian")
    bad = copy.deepcopy(w)
    bad["obstacles"].append({"type": "pedestrian", "x": 1.0, "y": 1.0,
                             "diameter_m": 0.4, "height_m": 1.6})
    _expect_error(validate_world_data, bad, contains="id is required")


def test_vehicle_validator_errors(sample_vehicle):
    v = copy.deepcopy(sample_vehicle)
    v["vehicle"]["physics"]["body_size_m"] = [0.16, 0.20, 0.06]
    _expect_error(validate_vehicle_data, v, contains="wheels must remain visible")
    v = copy.deepcopy(sample_vehicle)
    v["sensors"]["camera"]["mount"] = {"x_m": 0.0, "y_m": 0.0, "z_m": 0.08, "pitch_deg": 0}
    _expect_error(validate_vehicle_data, v, contains="outside the body box")
    v = copy.deepcopy(sample_vehicle)
    v["vehicle"]["servo_calibration"] = [[-45, -0.5], [-45, 0], [45, 0.5]]
    _expect_error(validate_vehicle_data, v, contains="strictly increasing")
    v = copy.deepcopy(sample_vehicle)
    v["vehicle"]["servo_calibration"] = [[-45, -0.5], [0, -0.5], [45, 0.5]]
    _expect_error(validate_vehicle_data, v, contains="strictly monotonic")
    v = copy.deepcopy(sample_vehicle)
    v["vehicle"]["physics"]["steering_limit_rad"] = 0.2
    _expect_error(validate_vehicle_data, v, contains="steering_limit_rad")
    v = copy.deepcopy(sample_vehicle)
    v["actuators"]["servo"]["latency_s"] = 0.1
    _expect_error(validate_vehicle_data, v, contains="latency_s")
    v = copy.deepcopy(sample_vehicle)
    v["sensors"]["camera"]["fps"] = 0
    _expect_error(validate_vehicle_data, v, contains="fps")
    v = copy.deepcopy(sample_vehicle)
    v["sensors"]["camera"]["width"] = 2000
    v["sensors"]["camera"]["height"] = 2000
    _expect_error(validate_vehicle_data, v, contains="4 MiB")
    v = copy.deepcopy(sample_vehicle)
    v["osd"] = {"enabled": True, "range_m": 0, "scan_angles": 2000, "color_rgb": [300, 0, 0]}
    _expect_error(validate_vehicle_data, v, contains="range_m")
    v = copy.deepcopy(sample_vehicle)
    v["id"] = "wrong"
    _expect_error(validate_vehicle_data, v, name="demo_car", contains="equal vehicle name")


def test_vehicle_footprint_overlap(sample_world, sample_vehicle):
    w = copy.deepcopy(sample_world)
    w["track"]["start"] = {"x": 2.3, "y": 1.55, "yaw_rad": 0.0}
    _expect_error(validate_vehicle_fits_world, w, sample_vehicle, contains="overlaps")
    w = copy.deepcopy(sample_world)
    w["track"]["start"] = {"x": 0.05, "y": 2.0, "yaw_rad": 0.0}
    _expect_error(validate_vehicle_fits_world, w, sample_vehicle, contains="leaves the field")


def test_atomic_upload_and_listing(tmp_path, sample_world, sample_vehicle):
    data = tmp_path / "data"
    world_bytes = json.dumps(sample_world).encode()
    png = cv2.imencode(".png", np.full((40, 60), 200, dtype=np.uint8))[1].tobytes()
    dest = upload_world(data / "worlds", "demo", world_bytes, png)
    assert (dest / "world.json").is_file() and (dest / "track.png").is_file()
    assert not list((data / "worlds").glob(".*tmp*"))
    _expect_error(upload_world, data / "worlds", "demo", world_bytes, png,
                  False, contains="already exists")
    world2 = copy.deepcopy(sample_world)
    world2["track"]["width_m"] = 7.0
    upload_world(data / "worlds", "demo", json.dumps(world2).encode(), png, overwrite=True)
    assert json.loads((data / "worlds" / "demo" / "world.json").read_text())["track"]["width_m"] == 7.0
    bad_world = copy.deepcopy(sample_world)
    bad_world["track"]["image"] = "bad.png"
    _expect_error(upload_world, data / "worlds", "demo", json.dumps(bad_world).encode(),
                  png, True, contains="track.image")
    assert json.loads((data / "worlds" / "demo" / "world.json").read_text())["track"]["width_m"] == 7.0
    assert not list((data / "worlds").glob(".*tmp*"))
    _expect_error(upload_world, data / "worlds", "..", world_bytes, png, True, contains="name must match")
    vbytes = json.dumps(sample_vehicle).encode()
    vdest = upload_vehicle(data / "vehicles", "demo_car", vbytes)
    assert vdest.is_file()
    _expect_error(upload_vehicle, data / "vehicles", "demo_car", vbytes, contains="already exists")
    worlds = list_worlds(data / "worlds")
    assert worlds[0]["name"] == "demo" and worlds[0]["valid"]
    vehicles = list_vehicles(data / "vehicles")
    assert vehicles[0]["name"] == "demo_car" and vehicles[0]["valid"]
    validate_vehicle_file(vdest)

