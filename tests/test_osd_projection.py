from __future__ import annotations

import math

import numpy as np
import pytest

from worker import frames
from worker.postproc import (
    bgra_to_rgb, camera_fogged, compute_osd_pixels, point_in_convex_polygon,
    process_raw_frame, raycast_obstacles,
)
from worker.state import Frame, FrameMeta


def test_convex_polygon_and_fog():
    poly = [[3.0, 1.0], [5.0, 1.0], [5.0, 3.0], [3.0, 3.0]]
    assert point_in_convex_polygon(poly, 4.0, 2.0)
    assert point_in_convex_polygon(poly, 3.0, 1.0)
    assert not point_in_convex_polygon(poly, 2.99, 2.0)
    assert point_in_convex_polygon(list(reversed(poly)), 4.0, 2.0)
    world = {"track": {"fog_polygons": [poly]}}
    mount = (0.0, 0.0, 0.16, 0.0)
    assert camera_fogged(world, (4.0, 2.0, 0.0), mount)
    assert not camera_fogged(world, (1.0, 2.0, 0.0), mount)
    mount2 = (0.6, 0.0, 0.16, 0.0)
    assert camera_fogged(world, (2.5, 2.0, 0.0), mount2)


def test_raycast_circle_box_range():
    world = {"obstacles": [
        {"type": "barrel", "x": 2.0, "y": 0.0, "diameter_m": 0.4, "height_m": 0.5},
        {"type": "box", "x": 3.0, "y": 0.0, "size_m": [0.4, 0.4, 0.5], "yaw_rad": 0.0},
    ]}
    assert raycast_obstacles(world, 0.0, 0.0, 0.0, 5.0) == pytest.approx((1.8, 0.0))
    assert raycast_obstacles(world, 0.0, 0.0, 0.0, 1.0) is None
    w2 = {"obstacles": [{"type": "box", "x": 3.0, "y": 0.0,
                         "size_m": [0.4, 0.4, 0.5], "yaw_rad": math.pi / 4}]}
    hit2 = raycast_obstacles(w2, 0.0, 0.0, 0.0, 5.0)
    assert hit2 is not None and hit2[0] == pytest.approx(3.0 - 0.4 * math.sqrt(2) / 2)


def test_osd_projection_center_and_draw_order():
    world = {
        "track": {"fog_polygons": []},
        "obstacles": [{"type": "barrel", "x": 2.0, "y": 0.0, "diameter_m": 0.2, "height_m": 0.5}],
    }
    vehicle = {
        "sensors": {"camera": {"width": 64, "height": 48, "fov_deg": 60.0,
                               "mount": {"x_m": 0.0, "y_m": 0.0, "z_m": 0.16, "pitch_deg": 0.0}}},
        "osd": {"enabled": True, "range_m": 5.0, "scan_angles": 1, "color_rgb": [255, 0, 0]},
    }
    assert compute_osd_pixels(world, vehicle, (0.0, 0.0, 0.0)) == [(32, 24)]
    rgb = bgra_to_rgb(bytes([10, 20, 30, 255]) * 12, 4, 3)
    assert rgb.shape == (3, 4, 3) and rgb[0, 0].tolist() == [30, 20, 10]
    world["track"]["fog_polygons"] = [[[-1, -1], [2, -1], [2, 2], [-1, 2]]]
    raw = Frame(FrameMeta(epoch=0, seq=1, capture_ns=5, width=64, height=48,
                          valid=1, pose_x=0.0, pose_y=0.0, pose_yaw=0.0),
                bytes([1, 2, 3, 255]) * (64 * 48))
    out = process_raw_frame(raw, world, vehicle)
    # Fog polygons are zero-visibility zones: whole camera frame pure white.
    assert out[24, 32].tolist() == [255, 255, 255]
    assert out[10, 10].tolist() == [255, 255, 255]
    # Outside every fog polygon the real camera image is untouched.
    raw_out = Frame(FrameMeta(epoch=0, seq=2, capture_ns=6, width=64, height=48,
                              valid=1, pose_x=4.0, pose_y=3.0, pose_yaw=0.0),
                    bytes([1, 2, 3, 255]) * (64 * 48))
    out2 = process_raw_frame(raw_out, world, vehicle)
    assert out2[24, 32].tolist() == [3, 2, 1]
    assert out2[10, 10].tolist() == [3, 2, 1]
