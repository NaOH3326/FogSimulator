from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from portal.generators import (
    build_shape_track, create_vehicle_from_form, create_world_from_image_form,
    create_world_from_shape_form, normalize_track_image, update_vehicle_from_form,
    update_world_from_image_form, vehicle_form_values, vehicle_from_form,
)
from portal.validation import ValidationError
from portal.vehicles import validate_vehicle_data
from portal.worlds import list_worlds, validate_world_dir


def _png_bytes(w=120, h=80, color=(60, 120, 200)):
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = color
    return cv2.imencode(".png", img)[1].tobytes()


def test_shape_track_generators(tmp_path):
    data = tmp_path / "worlds"
    world_dir = create_world_from_shape_form(data, {
        "name": "ovalw", "width_m": "6", "height_m": "4",
        "shape": "oval", "lane_width_m": "0.45", "background": "stars",
        "description": "oval test",
    })
    world = validate_world_dir(world_dir)
    assert world["background"] == "stars"
    assert world["track"]["width_m"] == 6.0
    img = cv2.imread(str(world_dir / "track.png"), cv2.IMREAD_GRAYSCALE)
    assert img.shape == (800, 1200)
    assert (img == 205).any() and (img == 35).any() and (img == 25).any()
    assert world["track"]["start"]["yaw_rad"] == 0.0

    world_dir2 = create_world_from_shape_form(data, {
        "name": "stadiumw", "width_m": "8", "height_m": "4",
        "shape": "stadium", "background": "solar_system",
    })
    assert validate_world_dir(world_dir2)["background"] == "solar_system"
    with pytest.raises(ValidationError):
        create_world_from_shape_form(data, {
            "name": "stadiumw", "width_m": "8", "height_m": "4",
            "shape": "stadium",
        })
    with pytest.raises(ValidationError):
        create_world_from_shape_form(data, {
            "name": "tiny", "width_m": "0.8", "height_m": "0.8",
            "shape": "oval", "lane_width_m": "0.9",
        })
    with pytest.raises(ValidationError):
        create_world_from_shape_form(data, {
            "name": "badshape", "width_m": "6", "height_m": "4",
            "shape": "spiral",
        })
    with pytest.raises(ValidationError):
        create_world_from_shape_form(data, {
            "name": "badbg", "width_m": "6", "height_m": "4",
            "shape": "oval", "background": "neon",
        })


def test_build_shape_track_direct():
    img, start = build_shape_track("stadium", 6.0, 4.0, 0.45)
    assert img.dtype == np.uint8 and img.shape[1] == 1200
    assert 0 < start["x"] < 6.0 and 0 < start["y"] < 4.0


def test_image_world_generator(tmp_path):
    data = tmp_path / "worlds"
    meta = {
        "start": {"x": 1.0, "y": 2.0, "yaw_rad": 0.5},
        "obstacles": [
            {"id": "b1", "type": "barrel", "x": 3.0, "y": 2.0,
             "diameter_m": 0.3, "height_m": 0.5},
            {"id": "ped1", "type": "pedestrian", "x": 4.0, "y": 2.0,
             "diameter_m": 0.4, "height_m": 1.65, "mass_kg": 0.5,
             "motion": {"mode": "loop", "speed_mps": 0.8,
                        "waypoints": [[4.0, 2.0], [5.0, 2.0]]}},
        ],
        "fog_polygons": [[[2.0, 3.0], [3.0, 3.0], [3.0, 3.5], [2.0, 3.5]]],
        "qr_codes": [
            {"id": "qr1", "content": "lap-01", "x": 5.5, "y": 1.0,
             "size_m": 0.25, "height_m": 0.25, "yaw_rad": 0.0},
        ],
    }
    world_dir = create_world_from_image_form(data, {
        "name": "imgw", "width_m": "6", "height_m": "4",
        "background": "stars", "world_meta": json.dumps(meta),
    }, _png_bytes())
    world = validate_world_dir(world_dir)
    assert world["background"] == "stars"
    tr = world["track"]
    assert tr["start"] == {"x": 1.0, "y": 2.0, "yaw_rad": 0.5}
    assert tr["fog_polygons"] == meta["fog_polygons"]
    assert world["obstacles"][1]["motion"]["mode"] == "loop"
    assert world["qr_codes"][0]["content"] == "lap-01"
    thumb = cv2.imread(str(world_dir / "track.png"))
    assert thumb is not None and thumb.shape[:2] == (80, 120)
    items = list_worlds(data)
    assert any(w["name"] == "imgw" and w["valid"] and w["background"] == "stars"
               for w in items)

    with pytest.raises(ValidationError):
        create_world_from_image_form(data, {
            "name": "nometa", "width_m": "6", "height_m": "4",
            "world_meta": "{}",
        }, _png_bytes())
    with pytest.raises(ValidationError):
        create_world_from_image_form(data, {
            "name": "badmeta", "width_m": "6", "height_m": "4",
            "world_meta": "not json",
        }, _png_bytes())
    with pytest.raises(ValidationError):
        create_world_from_image_form(data, {
            "name": "badimg", "width_m": "6", "height_m": "4",
            "world_meta": json.dumps(meta),
        }, b"not an image")


def test_normalize_track_image_scales_and_alpha():
    big = np.zeros((100, 5000, 3), dtype=np.uint8)
    out = normalize_track_image(cv2.imencode(".png", big)[1].tobytes())
    img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_UNCHANGED)
    assert max(img.shape[:2]) == 4096
    rgba = np.zeros((10, 10, 4), dtype=np.uint8)
    rgba[:, :, :] = 255
    out2 = normalize_track_image(cv2.imencode(".png", rgba)[1].tobytes())
    img2 = cv2.imdecode(np.frombuffer(out2, np.uint8), cv2.IMREAD_UNCHANGED)
    assert img2.shape == (10, 10, 3)
    with pytest.raises(ValidationError):
        normalize_track_image(b"")


def test_vehicle_generator(tmp_path):
    data = tmp_path / "vehicles"
    dest = create_vehicle_from_form(data, {
        "name": "gencar", "mass_kg": "0.8", "cam_width": "640",
        "cam_height": "360", "cam_fps": "30", "self_collision": "1",
    })
    assert dest == data / "gencar.json"
    vehicle = json.loads(dest.read_text())
    validate_vehicle_data(vehicle, name="gencar")
    assert vehicle["vehicle"]["physics"]["mass_kg"] == 0.8
    assert vehicle["vehicle"]["physics"]["self_collision"] is True
    assert vehicle["sensors"]["camera"]["width"] == 640
    assert vehicle["sensors"]["camera"]["fps"] == 30

    v = vehicle_from_form({"name": "defaults"})
    assert v["id"] == "defaults" and v["vehicle"]["physics"]["mass_kg"] == 0.65

    with pytest.raises(ValidationError):
        create_vehicle_from_form(data, {"name": "gencar", "mass_kg": "0.8"})
    with pytest.raises(ValidationError):
        create_vehicle_from_form(data, {"name": "bad", "mass_kg": "-1"})
    with pytest.raises(ValidationError):
        create_vehicle_from_form(data, {"name": "bad", "body_y_m": "0.5"})
    with pytest.raises(ValidationError):
        create_vehicle_from_form(data, {"name": "bad", "steering_limit_rad": "0.2"})


def test_vehicle_generator_defaults_match_sample():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    sample = json.loads((root / "samples" / "vehicles" / "demo_car.json").read_text())
    generated = vehicle_from_form({"name": "demo_car"})
    assert generated == sample


def test_world_and_vehicle_edit_preserves_fields(tmp_path):
    world_dir = create_world_from_image_form(tmp_path / "worlds", {
        "name": "editw", "width_m": "6", "height_m": "4",
        "world_meta": json.dumps({"start": {"x": 1.0, "y": 2.0, "yaw_rad": 0.0}}),
    }, _png_bytes())
    world_path = world_dir / "world.json"
    world = json.loads(world_path.read_text())
    world["track"]["lane_width_m"] = 0.45
    world["track"]["finish"] = {"x": 5.0, "y": 2.0, "radius_m": 0.3}
    world_path.write_text(json.dumps(world))
    (world_dir / "route.json").write_text("{}")
    meta = {"start": {"x": 1.0, "y": 2.0, "yaw_rad": 0.0},
            "obstacles": [], "qr_codes": [],
            "fog_polygons": [[[0.0, 0.0], [2.0, 0.0], [2.0, 2.0], [0.0, 2.0]]]}
    update_world_from_image_form(tmp_path / "worlds", "editw", {
        "description": "edited", "width_m": "6", "height_m": "4",
        "background": "stars", "world_meta": json.dumps(meta),
    })
    saved = validate_world_dir(world_dir)
    assert saved["description"] == "edited" and saved["background"] == "stars"
    assert saved["track"]["fog_polygons"] == meta["fog_polygons"]
    assert saved["track"]["lane_width_m"] == 0.45
    assert saved["track"]["finish"] == {"x": 5.0, "y": 2.0, "radius_m": 0.3}
    assert (world_dir / "route.json").is_file()
    update_world_from_image_form(tmp_path / "worlds", "editw", {
        "width_m": "7", "height_m": "4", "world_meta": json.dumps(meta),
    })
    assert not (world_dir / "route.json").exists()
    (world_dir / "route.json").write_text("{}")
    update_world_from_image_form(tmp_path / "worlds", "editw", {
        "width_m": "7", "height_m": "4", "world_meta": json.dumps(meta),
    }, image_bytes=_png_bytes(80, 60, (10, 20, 30)))
    assert not (world_dir / "route.json").exists()
    assert cv2.imread(str(world_dir / "track.png")).shape[:2] == (60, 80)

    vdir = tmp_path / "vehicles"
    dest = create_vehicle_from_form(vdir, {"name": "editcar", "mass_kg": "0.8"})
    custom = json.loads(dest.read_text())
    custom["vehicle"]["servo_calibration"] = [[-45, -0.45], [0, 0], [45, 0.45]]
    custom["sensors"]["imu"]["accel_noise_sigma"] = 0.123
    dest.write_text(json.dumps(custom))
    update_vehicle_from_form(vdir, "editcar", {
        "name": "editcar", "mass_kg": "0.9", "cam_width": "640",
    })
    edited = json.loads(dest.read_text())
    assert edited["vehicle"]["physics"]["mass_kg"] == 0.9
    assert edited["sensors"]["camera"]["width"] == 640
    assert edited["sensors"]["imu"]["accel_noise_sigma"] == 0.123
    assert edited["vehicle"]["servo_calibration"] == custom["vehicle"]["servo_calibration"]
    assert vehicle_form_values(edited)["mass_kg"] == 0.9
    with pytest.raises(ValidationError):
        update_vehicle_from_form(vdir, "missing", {"name": "missing"})
