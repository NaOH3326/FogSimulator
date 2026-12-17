from __future__ import annotations

import math
import subprocess
from pathlib import Path

import pytest

from worker import frames, worldgen

ROOT = Path(__file__).resolve().parents[1]


def test_frame_conversions():
    assert frames.webots_local_to_contract(1, 2, 3) == (1, -3, 2)
    assert frames.eun_to_contract(1, 2, 3) == (1, -3, 2)
    assert frames.world2d_to_webots(1, 2, 0.5) == (1, 0.5, -2)
    assert frames.webots_to_world2d(1, 0.5, -2) == (1, 2, 0.5)
    assert frames.yaw_from_inertial_eun([0.0, 0.0, 0.0]) == pytest.approx(0.0)
    assert frames.yaw_from_inertial_eun([0.0, math.pi / 2, 0.0]) == pytest.approx(math.pi / 2)
    assert frames.yaw_from_inertial_eun([0.0, -math.pi / 2, 0.0]) == pytest.approx(-math.pi / 2)
    pose = frames.pose_from_webots_sensors([1.0, 9.0, -2.0], [0.0, math.pi / 2, 0.0])
    assert pose == pytest.approx((1.0, 2.0, math.pi / 2))
    assert frames.drive_omega(1.0, 0.05) == pytest.approx(-20.0)
    assert frames.clamp_steering(2.0, 0.5) == 0.5
    assert frames.camera_ground_point(1.0, 2.0, math.pi / 2, 0.2, 0.0) == pytest.approx((1.0, 2.2))


def test_frames_probe_and_scene_parser(tmp_path, sample_world, sample_vehicle):
    out_bin = tmp_path / "frames_probe"
    subprocess.run([
        "g++", "-std=c++17", "-O2", "-Wall", "-Wextra",
        "-I", str(ROOT / "controllers" / "common"),
        str(ROOT / "tests" / "cpp" / "frames_probe.cpp"), "-o", str(out_bin),
    ], check=True)
    scene = worldgen.build_scene_text(sample_world, sample_vehicle, "/dev/shm/fogsim/x/state.bin")
    scene_path = tmp_path / "scene.txt"
    scene_path.write_text(scene)
    res = subprocess.run([str(out_bin), str(scene_path)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert "frames/models/scene OK" in res.stdout
    assert "calib=3" in res.stdout
    assert "seed=12345" in res.stdout


def _axis_angle_matrix(axis_angle):
    x, y, z, a = axis_angle
    n = math.sqrt(x * x + y * y + z * z)
    x, y, z = x / n, y / n, z / n
    c, s, t = math.cos(a), math.sin(a), 1 - math.cos(a)
    # Columns are the images of local +X, +Y, +Z.
    return (
        ((t * x * x + c, t * x * y - s * z, t * x * z + s * y),
         (t * x * y + s * z, t * y * y + c, t * y * z - s * x),
         (t * x * z - s * y, t * y * z + s * x, t * z * z + c))
    )


def _apply(m, v):
    return tuple(sum(m[i][j] * v[j] for j in range(3)) for i in range(3))


def test_camera_mount_axes_in_eun_world():
    # pitch 0: camera +X forward -> world +X, +Y image left -> world -Z,
    # +Z image up -> world +Y (physical up).
    m0 = _axis_angle_matrix(frames.camera_mount_axis_angle(0.0))
    assert _apply(m0, (1, 0, 0)) == pytest.approx((1, 0, 0), abs=1e-9)
    assert _apply(m0, (0, 1, 0)) == pytest.approx((0, 0, -1), abs=1e-9)
    assert _apply(m0, (0, 0, 1)) == pytest.approx((0, 1, 0), abs=1e-9)
    # pitch up 30deg tilts optical axis toward world +Y, keeping image left.
    p = math.radians(30)
    mp = _axis_angle_matrix(frames.camera_mount_axis_angle(p))
    assert _apply(mp, (1, 0, 0)) == pytest.approx((math.cos(p), math.sin(p), 0), abs=1e-9)
    assert _apply(mp, (0, 1, 0)) == pytest.approx((0, 0, -1), abs=1e-9)
    assert _apply(mp, (0, 0, 1)) == pytest.approx((-math.sin(p), math.cos(p), 0), abs=1e-9)


def test_look_at_matches_camera_axes():
    eye = frames.freecam_eye_webots(3.0, 2.0, 0.0, 6.0, math.radians(45), math.radians(35))
    target = frames.world2d_to_webots(3.0, 2.0, 0.0)
    axis_angle = frames.look_at_axis_angle(eye, target)
    assert len(axis_angle) == 4
    assert sum(x * x for x in axis_angle[:3]) == pytest.approx(1.0)
    assert 0 <= axis_angle[3] <= math.pi
    m = _axis_angle_matrix(axis_angle)
    f = _apply(m, (1, 0, 0))
    l = _apply(m, (0, 1, 0))
    u = _apply(m, (0, 0, 1))
    want_f = tuple((target[i] - eye[i]) for i in range(3))
    n = math.sqrt(sum(c * c for c in want_f))
    want_f = tuple(c / n for c in want_f)
    assert f == pytest.approx(want_f, abs=1e-9)
    # image left is horizontal (perpendicular to world up) and image up has +Y.
    assert l[1] == pytest.approx(0.0, abs=1e-9)
    assert u[1] > 0
    # right-handed camera basis
    cross = (f[1] * l[2] - f[2] * l[1],
             f[2] * l[0] - f[0] * l[2],
             f[0] * l[1] - f[1] * l[0])
    assert cross == pytest.approx(u, abs=1e-9)


def test_camera_projection_center_and_offsets():
    intr = frames.CameraIntrinsics(640, 480, math.radians(60))
    pose = (0.0, 0.0, 0.0)
    mount = (0.0, 0.0, 0.0, 0.0)
    assert frames.project_camera_point((5.0, 0.0, 0.0), pose, mount, intr) == pytest.approx((320.0, 240.0))
    u, v, depth = frames.project_camera_point_ex((5.0, 0.5, 0.0), pose, mount, intr)
    assert depth == pytest.approx(5.0)
    f = intr.focal_px
    assert u == pytest.approx(320.0 - (0.5 / 5.0) * f)
    assert v == pytest.approx(240.0)
    # Turning left by 90deg: point on 2D +y is straight ahead
    u2, v2 = frames.project_camera_point((0.0, 5.0, 0.0), (0, 0, math.pi / 2), mount, intr)
    assert (u2, v2) == pytest.approx((320.0, 240.0))
    # Behind the camera -> NaN
    ub, vb = frames.project_camera_point((-1.0, 0.0, 0.0), pose, mount, intr)
    assert math.isnan(ub) and math.isnan(vb)
    # Camera pitched up: a point at camera height appears below image center.
    u3, v3 = frames.project_camera_point((5.0, 0.0, 0.0), pose, (0, 0, 0, 30), intr)
    assert v3 > 240.0
