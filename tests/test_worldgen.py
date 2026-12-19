from __future__ import annotations

import json
from pathlib import Path

from worker import worldgen

ROOT = Path(__file__).resolve().parents[1]


def test_scene_text_has_required_lines(sample_world, sample_vehicle):
    scene = worldgen.build_scene_text(sample_world, sample_vehicle, "/dev/shm/fogsim/abc/state.bin")
    lines = scene.splitlines()
    assert lines[0] == "state_path /dev/shm/fogsim/abc/state.bin"
    text = "\n".join(lines)
    for expected in (
        "start 0.5 2 0", "size 6 4",
        "servo_calib 3 -45 -0.45 | 0 0 | 45 0.45",
        "servo tau 0 max_rate 300 deadband 0 latency 0 refresh 50 load 0.35",
        "motor tau 0.08 max_accel 3 max_speed 3 wheel_radius 0.032 wheel_width 0.027 steering_limit 0.6 wheelbase 0.132 track 0.153",
        "camera 1280 720 120 2",
        "camera_mount 0.085 0 0.2 -5",
        "freecam 1280 720 3",
        "imu_noise 0.02 0.005 0 0 0 0 0 0",
        "imu_seed 12345",
        "env_imu extra_accel 0 extra_gyro 0 dropout 0 seed 0 scale 1 1 1 1 1 1 walk 0 0 0 0 0 0",
        "fogpoly 4 3 1 5 1 5 3 3 3",
        "obstacle barrel 2.35 1.55 0.3 0.5",
        "obstacle box 4.1 2.6 0.4 0.4 0.5 0",
    ):
        assert expected in text, expected


def test_world_wbt_structure(sample_world, sample_vehicle, tmp_path):
    sid = tmp_path / "sid"
    sid.mkdir()
    tex = str((ROOT / "samples" / "worlds" / "national2025" / "track.png").resolve())
    wbt = worldgen.build_world_wbt(sample_world, sample_vehicle, tex, str(sid.resolve()),
                                   "/dev/shm/fogsim/abc/state.bin")
    checks = [
        "#VRML_SIM R2025a utf8", "basicTimeStep 10", 'coordinateSystem "EUN"',
        'gpsCoordinateSystem "local"',
        'material1 "tire"', 'material2 "default"', "coulombFriction 1", f'url "{tex}"',
        f'controllerArgs [ "{sid.resolve()}" ]', 'controller "car_bridge"',
        'name "car"', "physics Physics { density -1 mass 0.65 }",
        "DEF FREECAM Robot", 'name "freecam_robot"', "supervisor TRUE",
        'controller "freecam"',
        "Camera {", 'name "cam"', "Gyro {", "Accelerometer {", "InertialUnit {",
        'GPS { name "gps" }',
        'name "steer_l"', 'name "steer_r"',
        'name "wheel_fl"', 'name "wheel_fr"', 'name "wheel_rl"', 'name "wheel_rr"',
        "axis 0 1 0", "axis 0 0 1", "Cylinder { height 0.027 radius 0.032 }",
        "Box { size 0.16 0.06 0.12 }", "translation 0.085 0.2 0",
        "rotation -0.998099", "near 0.05", "far 120", "Plane { size 6 4 }",
        'name "ground_collision"', "Box { size 10 0.1 8 }",
        'name "platform_border_0"', "Plane { size 2 8 }",
        'name "platform_border_2"', "Plane { size 6 2 }",
        "obstacle_b1", "obstacle_box1",
        "fieldOfView 2.0944",
    ]
    for needle in checks:
        assert needle in wbt, needle
    assert "translation 0 0.05 0" in wbt  # body center gc 0.02 + h/2 0.03
    assert "width 1280\n      height 720" in wbt
    assert "width 1280\n      height 720\n      fieldOfView" in wbt  # fre ecam
    assert "Fog {" not in wbt  # ideal envconfig has no fog node
    assert "physics Physics { density -1 mass 0.03 }" in wbt  # wheel mass field
    assert "Box { size 0.03712 0.0032 0.02862 }" in wbt  # alloy wheel spokes
    assert "Cylinder { height 0.02754 radius 0.01984 }" in wbt  # metallic rim
    # Tech-looking body shell, glass canopy, neon accents, LiDAR puck and wing.
    assert "emissiveColor" in wbt and "transparency 0.28" in wbt
    assert "rotation 1 0 0 1.5708" in wbt  # vertical LiDAR puck
    assert "rotation 0 0 1 -0.16" in wbt  # sloped hood plate
    assert "Box { size 0.01 0.014 0.0744 }" in wbt  # thin rear light bar (not a slab)
    assert "maxTorque 0.1625" in wbt  # drive torque scaled for the light C1 car
    assert "maxTorque 1.96133" in wbt  # steering servo ~20 kgf*cm
    assert 'GPS { name "gps" }' in wbt  # gpsCoordinateSystem is on WorldInfo
    assert 'GPS { name "gps" gpsCoordinateSystem' not in wbt
    assert "boundingObject Pose {" in wbt
    # Physics must be a field of Robot/Solid, never a child node.
    assert "\n    Physics" not in wbt
    # EUN is Y-up: Plane normal is local +Z, so the ground visual plane and
    # barrel Cylinders must be rotated Rx(-90deg) to stand upright/horizontal.
    assert 'name "ground"\n  children [\n    Shape' in wbt
    ground_block = wbt.split('name "ground"', 1)[0].rsplit("Solid {", 1)[1]
    assert "rotation 1 0 0 -1.5708" in ground_block
    barrel_block = wbt.split("obstacle_b1", 1)[0].rsplit("Solid {", 1)[1]
    assert "rotation 1 0 0 -1.5708" in barrel_block


def test_generate_worldgen_layout_and_controllers_copy(tmp_path, sample_world, sample_vehicle):
    sid = tmp_path / "session"
    sid.mkdir()
    app_root = tmp_path / "app"
    for name in ("car_bridge", "freecam"):
        d = app_root / "controllers" / name
        d.mkdir(parents=True)
        (d / name).write_text("#!/bin/sh\nexit 0\n")
    state_path = "/dev/shm/fogsim/session/state.bin"
    paths = worldgen.generate_worldgen(str(sid), state_path, sample_world, sample_vehicle,
                                       app_root=str(app_root))
    wbt = Path(paths["wbt_path"])
    scene = Path(paths["scene_path"])
    assert wbt == sid / "worlds" / "world.wbt" and wbt.is_file()
    assert scene == sid / "scene.txt" and scene.is_file()
    assert state_path in scene.read_text()
    copied = sid / "controllers" / "car_bridge" / "car_bridge"
    assert copied.is_file() and copied.stat().st_mode & 0o111
    assert (sid / "controllers" / "freecam" / "freecam").is_file()
    (sid / "world.json").write_text(json.dumps(sample_world))
    (sid / "vehicle.json").write_text(json.dumps(sample_vehicle))
    assert json.loads((sid / "world.json").read_text())["id"] == "demo"
    assert json.loads((sid / "vehicle.json").read_text())["id"] == "demo_car"


def test_pedestrian_motion_qr_and_background(tmp_path, sample_world, sample_vehicle):
    world = json.loads(json.dumps(sample_world))
    world["background"] = "stars"
    world["obstacles"].append({
        "id": "ped1", "type": "pedestrian", "x": 1.0, "y": 2.0,
        "diameter_m": 0.4, "height_m": 1.65, "mass_kg": 0.5,
        "motion": {"mode": "loop", "speed_mps": 0.8,
                   "waypoints": [[1.0, 2.0], [2.0, 2.0], [2.0, 3.0]]},
    })
    world["qr_codes"] = [{
        "id": "qr1", "content": "marker-7", "x": 3.0, "y": 1.0,
        "size_m": 0.25, "height_m": 0.3, "yaw_rad": 0.2,
    }]
    sid = tmp_path / "sid"
    sid.mkdir()
    tex = str((ROOT / "samples" / "worlds" / "national2025" / "track.png").resolve())
    wbt = worldgen.build_world_wbt(world, sample_vehicle, tex, str(sid.resolve()),
                                   "/dev/shm/fogsim/abc/state.bin")
    assert "DEF OBSTACLE_ped1 Solid {" in wbt
    assert 'name "obstacle_ped1"' in wbt
    assert "physics Physics { density -1 mass 0.5 }" in wbt
    assert "boundingObject Pose {" in wbt
    assert "Sphere { radius" in wbt
    assert "backUrl [" in wbt and "frontUrl [" in wbt and "topUrl [" in wbt
    sky = sid / "worlds" / "skybox"
    for face in ("front", "back", "left", "right", "top", "bottom"):
        assert (sky / f"{face}.png").is_file()
    qr_path = sid / "worlds" / "qr" / "qr1.png"
    assert qr_path.is_file()
    assert f'url "{qr_path.resolve()}"' in wbt
    assert 'name "qr_qr1"' in wbt
    import cv2
    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(cv2.imread(str(qr_path)))
    assert decoded == "marker-7"
    scene = worldgen.build_scene_text(world, sample_vehicle,
                                      "/dev/shm/fogsim/abc/state.bin")
    assert "obstacle pedestrian 1 2 0.4 1.65" in scene
    assert "pedestrian OBSTACLE_ped1 ped1 0.4" in scene
    assert "motion OBSTACLE_ped1 ped1 loop 0.8 3 1 2 2 2 2 3" in scene

    # Default background keeps the plain skyColor Background block.
    default_wbt = worldgen.build_world_wbt(sample_world, sample_vehicle, tex,
                                           str(sid.resolve()),
                                           "/dev/shm/fogsim/abc/state.bin")
    assert "backUrl" not in default_wbt


def test_obstacle_def_names_unique(sample_world):
    world = {"obstacles": [
        {"type": "barrel", "x": 1, "y": 1, "diameter_m": 0.3, "height_m": 0.5},
        {"id": "a.b", "type": "barrel", "x": 2, "y": 1, "diameter_m": 0.3,
         "height_m": 0.5},
        {"id": "a_b", "type": "pedestrian", "x": 3, "y": 1, "diameter_m": 0.4,
         "height_m": 1.6},
    ]}
    names = worldgen.obstacle_def_names(world)
    assert len(names) == len(set(names)) == 3
    assert names[1] == "OBSTACLE_a_b" and names[2] == "OBSTACLE_a_b_2"
