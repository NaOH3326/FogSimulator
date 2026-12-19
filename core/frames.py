"""Python mirror of coordinate/projection math (see controllers/common/frames.hpp).

Business code must use these helpers; P0 numeric calibration locks signs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence, Tuple

PI = math.pi


def wrap_pi(a: float) -> float:
    while a > PI:
        a -= 2 * PI
    while a < -PI:
        a += 2 * PI
    return a


def webots_local_to_contract(x: float, y: float, z: float) -> Tuple[float, float, float]:
    """Webots local/GPS-local -> contract FLU: (x, -z, y)."""
    return (x, -z, y)


def eun_to_contract(x: float, y: float, z: float) -> Tuple[float, float, float]:
    """R2025a EUN sensor reading -> contract FLU (P0 calibrated): (x, -z, y)."""
    return (x, -z, y)


def world2d_to_webots(x: float, y: float, z: float = 0.0) -> Tuple[float, float, float]:
    return (x, z, -y)


def webots_to_world2d(x: float, y: float, z: float) -> Tuple[float, float, float]:
    return (x, -z, y)


def yaw_from_inertial_eun(inertial_rpy: Sequence[float]) -> float:
    """R2025a EUN InertialUnit yaw is rpy[1] (about +Y/up, left positive)."""
    return wrap_pi(float(inertial_rpy[1]))


def pose_from_webots_sensors(gps_xyz: Sequence[float],
                             inertial_rpy: Sequence[float]) -> Tuple[float, float, float]:
    return (float(gps_xyz[0]), float(-gps_xyz[2]),
            yaw_from_inertial_eun(inertial_rpy))


def drive_omega(v_mps: float, wheel_radius_m: float) -> float:
    return -v_mps / wheel_radius_m


def clamp_steering(wheel_rad: float, limit_rad: float) -> float:
    return max(-limit_rad, min(limit_rad, wheel_rad))


@dataclass(frozen=True)
class CameraIntrinsics:
    width: int
    height: int
    hfov_rad: float

    @property
    def vfov_rad(self) -> float:
        return 2 * math.atan(math.tan(self.hfov_rad * 0.5) * self.height / self.width)

    @property
    def focal_px(self) -> float:
        return (self.width * 0.5) / math.tan(self.hfov_rad * 0.5)


def camera_ground_point(car_x: float, car_y: float, car_yaw: float,
                        mount_x: float, mount_y: float) -> Tuple[float, float]:
    c, s = math.cos(car_yaw), math.sin(car_yaw)
    return (car_x + c * mount_x - s * mount_y,
            car_y + s * mount_x + c * mount_y)


def project_camera_point(point_xyz: Tuple[float, float, float],
                         car_pose: Tuple[float, float, float],
                         mount: Tuple[float, float, float, float],
                         intrinsics: CameraIntrinsics) -> Tuple[float, float]:
    """Project a world point (2D world x,y + height z) to camera pixel (u,v).

    `mount` is (x_m, y_m, z_m, pitch_deg) in contract frame; camera yaw equals
    car yaw, pitch up positive. Returns (u, v) in pixels; caller checks bounds
    and depth positivity via returned depth in `project_camera_point_ex`.
    """
    u, v, depth = project_camera_point_ex(point_xyz, car_pose, mount, intrinsics)
    if depth <= 0:
        return (float("nan"), float("nan"))
    return (u, v)


def project_camera_point_ex(point_xyz: Tuple[float, float, float],
                            car_pose: Tuple[float, float, float],
                            mount: Tuple[float, float, float, float],
                            intrinsics: CameraIntrinsics) -> Tuple[float, float, float]:
    car_x, car_y, yaw = car_pose
    mx, my, mz, pitch_deg = mount
    cx, cy = camera_ground_point(car_x, car_y, yaw, mx, my)
    cz = mz
    dx = point_xyz[0] - cx
    dy = point_xyz[1] - cy
    dz = point_xyz[2] - cz
    c, s = math.cos(yaw), math.sin(yaw)
    # Car-level components: forward (+x), left (+y), up (+z).
    fwd = c * dx + s * dy
    left = -s * dx + c * dy
    up = dz
    p = math.radians(pitch_deg)
    cp, sp = math.cos(p), math.sin(p)
    # Camera local: +X forward, +Y left, +Z up.
    cam_x = fwd * cp + up * sp
    cam_y = left
    cam_z = -fwd * sp + up * cp
    if cam_x <= 1e-9:
        return (0.0, 0.0, cam_x)
    f = intrinsics.focal_px
    u = intrinsics.width * 0.5 - (cam_y / cam_x) * f
    v = intrinsics.height * 0.5 - (cam_z / cam_x) * f
    return (u, v, cam_x)


def matrix_to_axis_angle(m) -> Tuple[float, float, float, float]:
    """Convert a 3x3 rotation matrix (rows) to Webots axis-angle (x,y,z,angle)."""
    tr = m[0][0] + m[1][1] + m[2][2]
    angle = math.acos(max(-1.0, min(1.0, (tr - 1.0) * 0.5)))
    if angle < 1e-9:
        return (0.0, 1.0, 0.0, 0.0)
    s = 2.0 * math.sin(angle)
    axis = ((m[2][1] - m[1][2]) / s,
            (m[0][2] - m[2][0]) / s,
            (m[1][0] - m[0][1]) / s)
    n = math.sqrt(sum(c * c for c in axis))
    if n < 1e-12:
        return (1.0, 0.0, 0.0, 0.0)
    return (axis[0] / n, axis[1] / n, axis[2] / n, angle)


def camera_mount_axis_angle(pitch_rad: float) -> Tuple[float, float, float, float]:
    """Node rotation for a car-mounted Camera in an EUN (Y-up) Webots world.

    Webots Camera device axes: local +X = optical forward, +Y = image left,
    +Z = image up. In our EUN world the car frame is +X forward, +Y up and
    +Z = 2D right, so at pitch=0 the node needs Rx(-90deg) to map local
    +Y -> world -Z (left) and local +Z -> world +Y (up). Positive pitch tilts
    the optical axis upward toward world +Y.
    """
    p = float(pitch_rad)
    c, s = math.cos(p), math.sin(p)
    # Columns: forward, left, up expressed in car/world axes.
    m = (
        (c, 0.0, -s),
        (s, 0.0, c),
        (0.0, -1.0, 0.0),
    )
    return matrix_to_axis_angle(m)


def look_at_axis_angle(eye: Tuple[float, float, float],
                       target: Tuple[float, float, float]) -> Tuple[float, float, float, float]:
    """Match freecam C++ look_at_rotation (Webots Camera looks along +X).

    Camera local axes are +X optical forward, +Y image left, +Z image up, so
    the rotation matrix columns are [forward, left, up] with
    left = normalize(world_up x forward), up = forward x left.
    """
    def sub(a, b):
        return (a[0] - b[0], a[1] - b[1], a[2] - b[2])

    def dot(a, b):
        return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    def norm(a):
        return math.sqrt(dot(a, a))

    def unit(a):
        n = norm(a)
        return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (1.0, 0.0, 0.0)

    f = unit(sub(target, eye))
    up = (0.0, 1.0, 0.0)
    left = cross(up, f)
    if norm(left) < 1e-6:
        alt = (1.0, 0.0, 0.0)
        left = cross(alt, f)
        if norm(left) < 1e-6:
            left = (0.0, 0.0, 1.0)
    left = unit(left)
    up_cam = unit(cross(f, left))
    left = cross(up_cam, f)
    m = (
        (f[0], left[0], up_cam[0]),
        (f[1], left[1], up_cam[1]),
        (f[2], left[2], up_cam[2]),
    )
    return matrix_to_axis_angle(m)


def freecam_eye_webots(target_x: float, target_y: float, target_z: float,
                       distance: float, azimuth: float, elevation: float) -> Tuple[float, float, float]:
    el = max(math.radians(5), min(math.radians(85), elevation))
    dist = max(0.3, min(50.0, distance))
    ce = math.cos(el)
    ox = ce * math.cos(azimuth) * dist
    oy = ce * math.sin(azimuth) * dist
    oz = math.sin(el) * dist
    tx, ty, tz = world2d_to_webots(target_x, target_y, target_z)
    ex, ey, ez = world2d_to_webots(ox, oy, oz)
    return (tx + ex, ty + ey, tz + ez)
