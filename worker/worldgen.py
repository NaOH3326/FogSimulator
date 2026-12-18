"""World generation: world.json + vehicle.json + track.png -> worlds/world.wbt + scene.txt.

Pure template builder so tests can inspect output without Webots.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import frames, qr, skybox
from .envconfig import ideal_envconfig, resolve_envconfig

DEFAULT_VEHICLE_GEOM = {
    "wheelbase_m": 0.132, "track_width_m": 0.153, "wheel_radius_m": 0.032,
    "wheel_width_m": 0.027, "wheel_mass_kg": 0.03,
}
DEFAULT_PHYSICS = {
    "mass_kg": 0.65, "body_size_m": [0.160, 0.120, 0.060], "ground_clearance_m": 0.020,
    "tire_friction": 10.0, "steering_limit_rad": 0.60, "self_collision": False,
}
DEFAULT_SERVO = {"tau_s": 0.0, "max_rate_deg_s": 300.0, "deadband_deg": 0.0,
                 "latency_s": 0.0, "load_rate_drop": 0.0}
SERVO_REFRESH_HZ = 50.0
STEER_TORQUE_NM = 20.0 * 9.80665 * 0.01  # 20 kgf*cm
DEFAULT_MOTOR = {"tau_s": 0.08, "max_accel_mps2": 3.0, "max_speed_mps": 3.0}
GROUND_MARGIN_M = 2.0  # visual/collision platform around the track texture
DEFAULT_CAMERA = {
    "width": 1280, "height": 720, "fov_deg": 120.0, "fps": 50,
    "mount": {"x_m": 0.085, "y_m": 0.0, "z_m": 0.20, "pitch_deg": -5.0},
}
DEFAULT_IMU = {"accel_noise_sigma": 0.02, "gyro_noise_sigma": 0.005, "bias": [0] * 6}
DEFAULT_OSD = {"enabled": False, "range_m": 1.5, "scan_angles": 60, "color_rgb": [255, 0, 0]}
FREECAM_W, FREECAM_H, FREECAM_SAMPLE_STEPS = 1280, 720, 3
IMU_SEED = 12345
BASIC_TIME_STEP_MS = 10


def camera_sample_steps(camera: Dict[str, Any]) -> int:
    fps = float(camera.get("fps", 30))
    return max(1, min(100, round(1000.0 / (fps * BASIC_TIME_STEP_MS))))


def _num(x: float) -> str:
    v = float(x)
    if v == 0.0:
        v = 0.0  # avoid "-0"
    return f"{v:.6g}"


def _appearance(rgb, roughness: float = 0.8, metalness: float = 0.0,
                emissive=None, transparency: Optional[float] = None) -> str:
    s = (f"PBRAppearance {{ baseColor {_num(rgb[0])} {_num(rgb[1])} {_num(rgb[2])} "
         f"roughness {_num(roughness)} metalness {_num(metalness)}")
    if emissive is not None:
        s += (f" emissiveColor {_num(emissive[0])} {_num(emissive[1])} "
              f"{_num(emissive[2])}")
    if transparency is not None:
        s += f" transparency {_num(transparency)}"
    return s + " }"


def _rotation_text(rotation) -> str:
    if not rotation:
        return ""
    return (f" rotation {_num(rotation[0])} {_num(rotation[1])} "
            f"{_num(rotation[2])} {_num(rotation[3])}")


def _box_shape(size_xyz, translation, rgb, rotation=None, roughness: float = 0.8,
               metalness: float = 0.0, emissive=None,
               transparency: Optional[float] = None) -> str:
    return (f"Transform {{ translation {_num(translation[0])} {_num(translation[1])} "
            f"{_num(translation[2])}{_rotation_text(rotation)} children [ Shape {{ "
            f"appearance {_appearance(rgb, roughness, metalness, emissive, transparency)} "
            f"geometry Box {{ size {_num(size_xyz[0])} {_num(size_xyz[1])} {_num(size_xyz[2])} }} }} ] }}")


def _cyl_shape(radius: float, height: float, translation, rgb,
               rotation=None, roughness: float = 0.6, metalness: float = 0.0,
               emissive=None, transparency: Optional[float] = None) -> str:
    return (f"Transform {{ translation {_num(translation[0])} {_num(translation[1])} "
            f"{_num(translation[2])}{_rotation_text(rotation)} children [ Shape {{ "
            f"appearance {_appearance(rgb, roughness, metalness, emissive, transparency)} "
            f"geometry Cylinder {{ height {_num(height)} radius {_num(radius)} }} }} ] }}")


def _sphere_shape(radius: float, translation, rgb, roughness: float = 0.7,
                  metalness: float = 0.0) -> str:
    return (f"Transform {{ translation {_num(translation[0])} {_num(translation[1])} "
            f"{_num(translation[2])} children [ Shape {{ "
            f"appearance {_appearance(rgb, roughness, metalness)} "
            f"geometry Sphere {{ radius {_num(radius)} }} }} ] }}")


def obstacle_def_names(world: Dict[str, Any]) -> List[str]:
    """Stable, unique Webots DEF names for every obstacle in ``world``."""
    used = set()
    names: List[str] = []
    for i, ob in enumerate(world.get("obstacles", []) or []):
        raw = str(ob.get("id") or f"{ob.get('type', 'obstacle')}_{i}")
        safe = re.sub(r"[^A-Za-z0-9_]", "_", raw).strip("_") or "obstacle"
        name = f"OBSTACLE_{safe}"
        k = 2
        while name in used:
            name = f"OBSTACLE_{safe}_{k}"
            k += 1
        used.add(name)
        names.append(name)
    return names


def _first_segment_yaw(motion: Dict[str, Any]) -> float:
    wps = motion.get("waypoints") or []
    if len(wps) >= 2:
        dx = float(wps[1][0]) - float(wps[0][0])
        dy = float(wps[1][1]) - float(wps[0][1])
        if abs(dx) > 1e-9 or abs(dy) > 1e-9:
            return math.atan2(dy, dx)
    return 0.0


def _calibration_points(vehicle: Dict[str, Any]) -> List[tuple]:
    raw = (vehicle.get("vehicle", {}).get("servo_calibration")
           or [[-45.0, -0.5], [0.0, 0.0], [45.0, 0.5]])
    return [(float(p[0]), float(p[1])) for p in raw]


def build_scene_text(world: Dict[str, Any], vehicle: Dict[str, Any],
                     state_path: str, imu_seed: int = IMU_SEED,
                     envconfig: Optional[Dict[str, Any]] = None) -> str:
    env = resolve_envconfig(envconfig)
    track = world.get("track", {})
    start = track.get("start", {"x": 0.5, "y": 2.0, "yaw_rad": 0.0})
    v = vehicle.get("vehicle", {})
    phys = {**DEFAULT_PHYSICS, **v.get("physics", {})}
    servo = {**DEFAULT_SERVO, **vehicle.get("actuators", {}).get("servo", {})}
    motor = {**DEFAULT_MOTOR, **vehicle.get("actuators", {}).get("motor", {})}
    cam = {**DEFAULT_CAMERA, **vehicle.get("sensors", {}).get("camera", {})}
    mount = {**DEFAULT_CAMERA["mount"], **cam.get("mount", {})}
    imu = {**DEFAULT_IMU, **vehicle.get("sensors", {}).get("imu", {})}
    osd = {**DEFAULT_OSD, **vehicle.get("osd", {})}
    calib = _calibration_points(vehicle)
    steps = camera_sample_steps(cam)
    lines = [
        f"state_path {state_path}",
        f"start {_num(start['x'])} {_num(start['y'])} {_num(start.get('yaw_rad', 0.0))}",
        f"size {_num(track.get('width_m', 6.0))} {_num(track.get('height_m', 4.0))}",
        "servo_calib " + str(len(calib)) + " " + " | ".join(
            f"{_num(a)} {_num(b)}" for a, b in calib),
        f"servo tau {_num(servo['tau_s'])} max_rate {_num(servo['max_rate_deg_s'])} "
        f"deadband {_num(servo['deadband_deg'])} latency {_num(servo['latency_s'])} "
        f"refresh {_num(SERVO_REFRESH_HZ)} load {_num(servo.get('load_rate_drop', 0.0))}",
        f"motor tau {_num(motor['tau_s'])} max_accel {_num(motor['max_accel_mps2'])} "
        f"max_speed {_num(motor['max_speed_mps'])} "
        f"wheel_radius {_num(v.get('wheel_radius_m', 0.05))} "
        f"wheel_width {_num(v.get('wheel_width_m', 0.03))} "
        f"steering_limit {_num(phys['steering_limit_rad'])} "
        f"wheelbase {_num(v.get('wheelbase_m', 0.40))} "
        f"track {_num(v.get('track_width_m', 0.26))}",
        f"camera {int(cam['width'])} {int(cam['height'])} {_num(cam['fov_deg'])} {steps}",
        f"camera_mount {_num(mount['x_m'])} {_num(mount['y_m'])} "
        f"{_num(mount['z_m'])} {_num(mount['pitch_deg'])}",
        f"freecam {FREECAM_W} {FREECAM_H} {FREECAM_SAMPLE_STEPS}",
        "imu_noise " + " ".join(
            [_num(imu["accel_noise_sigma"]), _num(imu["gyro_noise_sigma"])] +
            [_num(b) for b in imu.get("bias", [0] * 6)]),
        f"imu_seed {imu_seed}",
        "env_imu extra_accel " + _num(env["imu"]["extra_accel_noise"]) +
        " extra_gyro " + _num(env["imu"]["extra_gyro_noise"]) +
        " dropout " + _num(env["imu"]["dropout_prob"]) +
        f" seed {int(env.get('seed', 0) or 0)}" +
        " scale " + " ".join(_num(x) for x in env["imu"]["scale_error"]) +
        " walk " + " ".join(_num(x) for x in
                           (env["imu"]["bias_walk_accel"] + env["imu"]["bias_walk_gyro"])),
    ]
    for poly in track.get("fog_polygons", []):
        flat = " ".join(f"{_num(pt[0])} {_num(pt[1])}" for pt in poly)
        lines.append(f"fogpoly {len(poly)} {flat}")
    defs = obstacle_def_names(world)
    for defname, ob in zip(defs, world.get("obstacles", []) or []):
        if ob.get("type") == "barrel":
            lines.append(f"obstacle barrel {_num(ob['x'])} {_num(ob['y'])} "
                         f"{_num(ob['diameter_m'])} {_num(ob['height_m'])}")
        elif ob.get("type") == "box":
            sx, sy, sz = ob["size_m"]
            lines.append(f"obstacle box {_num(ob['x'])} {_num(ob['y'])} "
                         f"{_num(sx)} {_num(sy)} {_num(sz)} {_num(ob.get('yaw_rad', 0.0))}")
        elif ob.get("type") == "pedestrian":
            lines.append(f"obstacle pedestrian {_num(ob['x'])} {_num(ob['y'])} "
                         f"{_num(ob['diameter_m'])} {_num(ob['height_m'])}")
            lines.append(f"pedestrian {defname} {ob.get('id', 'pedestrian')} "
                         f"{_num(ob['diameter_m'])}")
            motion = ob.get("motion")
            if isinstance(motion, dict):
                wps = motion.get("waypoints") or []
                flat = " ".join(f"{_num(pt[0])} {_num(pt[1])}" for pt in wps)
                lines.append(
                    f"motion {defname} {ob.get('id', 'pedestrian')} "
                    f"{motion.get('mode', 'patrol')} {_num(motion.get('speed_mps', 0.8))} "
                    f"{len(wps)} {flat}")
    lines.append("osd " + ("1" if osd.get("enabled") else "0") + " " +
                 _num(osd["range_m"]) + " " + str(int(osd["scan_angles"])) + " " +
                 " ".join(str(int(c)) for c in osd["color_rgb"]))
    return "\n".join(lines) + "\n"


# === WORLdGEN_PART2 ===

def _wheel_solid(name: str, wheel_radius: float, wheel_width: float, wheel_mass: float,
                 translation: str = "0 0 0") -> str:
    # Webots Cylinder's axis is local Z, which is already the wheel axle.
    # Tech-style wheel: slick tire + metallic rim disc + neon hub + alloy spokes.
    wr, ww = wheel_radius, wheel_width
    spokes = []
    for k in range(5):
        angle = math.radians(36.0 * k)
        spokes.append(
            f"""    Transform {{
      rotation 0 0 1 {_num(angle)}
      children [ Shape {{
        appearance {_appearance((0.72, 0.80, 0.90), 0.25, 0.85)}
        geometry Box {{ size {_num(wr * 1.16)} {_num(wr * 0.10)} {_num(ww * 1.06)} }}
      }} ]
    }}"""
        )
    spokes_txt = "\n".join(spokes)
    return f"""DEF {name} Solid {{
  translation {translation}
  name "{name}"
  contactMaterial "tire"
  physics Physics {{ density -1 mass {_num(wheel_mass)} }}
  children [
    Shape {{
      appearance {_appearance((0.025, 0.03, 0.04), 0.92, 0.05)}
      geometry Cylinder {{ height {_num(ww)} radius {_num(wr)} }}
    }}
    Transform {{
      translation 0 0 0
      children [ Shape {{
        appearance {_appearance((0.24, 0.30, 0.38), 0.22, 0.85)}
        geometry Cylinder {{ height {_num(ww * 1.02)} radius {_num(wr * 0.62)} }}
      }} ]
    }}
    Transform {{
      translation 0 0 0
      children [ Shape {{
        appearance {_appearance((0.18, 0.85, 1.0), 0.3, 0.3, (0.08, 0.5, 0.7))}
        geometry Cylinder {{ height {_num(ww * 1.10)} radius {_num(wr * 0.20)} }}
      }} ]
    }}
{spokes_txt}
  ]
  boundingObject Cylinder {{ height {_num(ww)} radius {_num(wr)} }}
}}"""


def _motor(name: str, max_vel: float, position: bool,
           max_torque: float = 0.5) -> str:
    pid = " controlPID 100 0 0" if position else ""
    return (f'RotationalMotor {{ name "{name}" maxVelocity {_num(max_vel)} '
            f'maxTorque {_num(max_torque)}{pid} }}')


def _pedestrian_solid(defname: str, ob: Dict[str, Any]) -> str:
    """Dynamic humanoid obstacle: walking is driven by freecam Supervisor,
    collisions release the Physics body so it can be knocked away."""
    x, y = float(ob["x"]), float(ob["y"])
    d = float(ob["diameter_m"])
    h = float(ob["height_m"])
    r = d / 2.0
    mass = float(ob.get("mass_kg", 0.5))
    motion = ob.get("motion") if isinstance(ob.get("motion"), dict) else None
    yaw0 = _first_segment_yaw(motion) if motion else 0.0
    cy = h / 2.0 + 0.002  # tiny ground clearance so the flat base is stable

    def ly(y_abs: float) -> float:
        return y_abs - h / 2.0

    skin = (0.90, 0.72, 0.58)
    vest = (0.92, 0.64, 0.10)
    pants = (0.12, 0.15, 0.22)
    boots = (0.05, 0.055, 0.065)
    shapes: List[str] = [
        _cyl_shape(r * 0.62, h * 0.40, (0, ly(h * 0.56), 0), vest,
                   rotation=(1, 0, 0, -1.5708), roughness=0.55),
        _sphere_shape(r * 0.55, (0, ly(h - r * 0.55), 0), skin, roughness=0.75),
    ]
    for side in (-1.0, 1.0):
        shapes.append(_cyl_shape(
            r * 0.26, h * 0.36, (0, ly(h * 0.18), side * r * 0.34), pants,
            rotation=(1, 0, 0, -1.5708), roughness=0.7))
        shapes.append(_box_shape(
            (r * 0.55, h * 0.05, r * 0.50),
            (0, ly(h * 0.025), side * r * 0.34), boots, roughness=0.8))
        shapes.append(_cyl_shape(
            r * 0.18, h * 0.34, (0, ly(h * 0.58), side * r * 1.02), vest,
            rotation=(1, 0, 0, -1.5708), roughness=0.55))
    shapes_txt = "\n    ".join(shapes)
    cap_h = max(0.001, h)
    return f"""DEF {defname} Solid {{
  translation {_num(x)} {_num(cy)} {_num(-y)}
  rotation 0 1 0 {_num(yaw0)}
  name "obstacle_{ob.get('id', 'pedestrian')}"
  children [
    {shapes_txt}
  ]
  boundingObject Pose {{
    rotation 1 0 0 -1.5708
    children [ Cylinder {{ height {_num(cap_h)} radius {_num(r)} }} ]
  }}
  physics Physics {{ density -1 mass {_num(mass)} }}
}}"""


def _qr_solid(item: Dict[str, Any]) -> str:
    x, y = float(item["x"]), float(item["y"])
    size = float(item["size_m"])
    height = float(item["height_m"])
    yaw = float(item.get("yaw_rad", 0.0))
    path = str(Path(item["image_path"]).resolve())
    pole_h = height - size / 2.0
    pole = ""
    if pole_h > 0.02:
        pole = "\n    " + _cyl_shape(
            0.010, pole_h, (0, -(size / 2.0 + height) / 2.0, 0),
            (0.30, 0.32, 0.36), rotation=(1, 0, 0, -1.5708), roughness=0.5,
            metalness=0.5)
    return f"""Solid {{
  translation {_num(x)} {_num(height)} {_num(-y)}
  rotation 0 1 0 {_num(yaw)}
  name "qr_{item.get('id', 'qr')}"
  children [
    Shape {{
      appearance PBRAppearance {{
        baseColorMap ImageTexture {{ url "{path}" }}
        roughness 1
        metalness 0
      }}
      geometry Box {{ size {_num(size)} {_num(size)} 0.006 }}
    }}{pole}
  ]
}}"""


def _car_wbt(world: Dict[str, Any], vehicle: Dict[str, Any], sid_dir: str) -> str:
    track = world.get("track", {})
    start = track.get("start", {"x": 0.5, "y": 2.0, "yaw_rad": 0.0})
    v = vehicle.get("vehicle", {})
    geom = {**DEFAULT_VEHICLE_GEOM, **v}
    phys = {**DEFAULT_PHYSICS, **v.get("physics", {})}
    servo = {**DEFAULT_SERVO, **vehicle.get("actuators", {}).get("servo", {})}
    motor = {**DEFAULT_MOTOR, **vehicle.get("actuators", {}).get("motor", {})}
    cam = {**DEFAULT_CAMERA, **vehicle.get("sensors", {}).get("camera", {})}
    mount = {**DEFAULT_CAMERA["mount"], **cam.get("mount", {})}

    wb = float(geom["wheelbase_m"])
    tw = float(geom["track_width_m"])
    wr = float(geom["wheel_radius_m"])
    ww = float(geom["wheel_width_m"])
    wm = float(geom["wheel_mass_kg"])
    bl, bw, bh = [float(x) for x in phys["body_size_m"]]
    gc = float(phys["ground_clearance_m"])
    steer_limit = float(phys["steering_limit_rad"])
    max_rate_rad = math.radians(float(servo["max_rate_deg_s"]))
    wheel_max_vel = float(motor["max_speed_mps"]) / wr * 1.2
    drive_torque = max(0.06, min(0.5, float(phys["mass_kg"]) * 0.25))
    steer_torque = STEER_TORQUE_NM
    body_y = gc + bh / 2.0
    # contract y left -> Webots z = -y; wheel center height = wheel_radius.
    left_z, right_z = -tw / 2.0, tw / 2.0
    front_x, rear_x = wb / 2.0, -wb / 2.0

    def wheel_joint(motor_name: str, x: float, z: float, steer_name: str | None) -> str:
        anchor = f"{_num(x)} {_num(wr)} {_num(z)}"
        wheel = _wheel_solid(motor_name + "_solid", wr, ww, wm, anchor)
        if steer_name is None:
            return f"""    HingeJoint {{
      jointParameters HingeJointParameters {{ axis 0 0 1 anchor {anchor} }}
      device [ {_motor(motor_name, wheel_max_vel, False, drive_torque)} ]
      endPoint
{textwrap.indent(wheel, '      ').lstrip()}
    }}"""
        # Hinge2Joint: steering axis (Y) + rolling axis (Z) around intersect point.
        return f"""    Hinge2Joint {{
      jointParameters HingeJointParameters {{
        axis 0 1 0 anchor {anchor}
        minStop {_num(-steer_limit)} maxStop {_num(steer_limit)}
      }}
      jointParameters2 JointParameters {{ axis 0 0 1 }}
      device [ {_motor(steer_name, max_rate_rad * 1.5, True, steer_torque)} ]
      device2 [ {_motor(motor_name, wheel_max_vel, False, drive_torque)} ]
      endPoint
{textwrap.indent(wheel, '      ').lstrip()}
    }}"""

    cam_tx = float(mount["x_m"])
    cam_ty = float(mount["z_m"])
    cam_tz = -float(mount["y_m"])
    cam_pitch = math.radians(float(mount["pitch_deg"]))
    cam_rot = frames.camera_mount_axis_angle(cam_pitch)
    hfov = math.radians(float(cam["fov_deg"]))
    body_bounding = f"""Pose {{
    translation 0 {_num(body_y)} 0
    children [ Box {{ size {_num(bl)} {_num(bh)} {_num(bw)} }} ]
  }}"""

    # Futuristic robot-car shell: graphite chassis, metallic blue armor,
    # tinted canopy, roof LiDAR puck, LED light bars, rear wing and camera pod.
    body_top = gc + bh
    night = (0.035, 0.045, 0.065)
    carbon = (0.055, 0.065, 0.085)
    shell = (0.06, 0.18, 0.32)
    shell_hi = (0.09, 0.27, 0.46)
    glass = (0.04, 0.10, 0.18)
    neon = (0.16, 0.86, 1.0)
    neon_glow = (0.10, 0.62, 0.85)
    tail = (1.0, 0.16, 0.12)
    pod_x = cam_tx - 0.040
    mast_h = max(0.012, cam_ty - body_top - 0.020)
    body_shapes = [
        _box_shape((bl * 1.02, bh * 0.22, bw * 0.94),
                   (0, gc + bh * 0.11, 0), night, roughness=0.5, metalness=0.6),
        _box_shape((bl * 0.90, bh * 0.78, bw * 0.88),
                   (0, body_y, 0), shell, roughness=0.28, metalness=0.55),
        _box_shape((bl * 0.68, 0.012, bw * 0.76),
                   (-bl * 0.05, body_top - 0.003, 0), shell_hi,
                   roughness=0.32, metalness=0.6),
        _box_shape((bl * 0.20, 0.014, bw * 0.72),
                   (bl * 0.29, body_top - 0.020, 0), shell_hi,
                   rotation=(0, 0, 1, -0.16), roughness=0.3, metalness=0.55),
        _box_shape((bl * 0.18, 0.010, bw * 0.96),
                   (bl * 0.41, gc + 0.018, 0), carbon,
                   roughness=0.4, metalness=0.55),
        _box_shape((bl * 0.34, 0.050, bw * 0.60),
                   (-bl * 0.12, body_top + 0.010, 0), glass,
                   roughness=0.12, metalness=0.25, transparency=0.28),
        _box_shape((bl * 0.30, 0.005, 0.018),
                   (-bl * 0.12, body_top + 0.037, 0), carbon,
                   roughness=0.3, metalness=0.7),
        _box_shape((0.010, 0.014, bw * 0.62),
                   (-bl * 0.505, gc + bh * 0.46, 0), tail,
                   roughness=0.35, metalness=0.2, emissive=(0.85, 0.08, 0.05)),
        _box_shape((0.050, 0.010, bw * 0.94),
                   (-bl * 0.52, body_top + 0.030, 0), carbon,
                   roughness=0.35, metalness=0.7),
        _box_shape((0.008, 0.004, bw * 0.86),
                   (-bl * 0.52 - 0.026, body_top + 0.036, 0), neon,
                   roughness=0.3, metalness=0.2, emissive=neon_glow),
        _box_shape((0.020, mast_h, 0.020),
                   (pod_x + 0.005, body_top + mast_h * 0.5, cam_tz),
                   night, roughness=0.4, metalness=0.65),
        _box_shape((0.060, 0.040, 0.055),
                   (pod_x, cam_ty, cam_tz), carbon,
                   roughness=0.3, metalness=0.65),
        _box_shape((0.040, 0.006, 0.040),
                   (pod_x, cam_ty + 0.023, cam_tz), neon,
                   roughness=0.3, metalness=0.2, emissive=neon_glow),
        _box_shape((0.018, 0.012, 0.018),
                   (-bl * 0.22, body_top + 0.002, 0), night,
                   roughness=0.4, metalness=0.7),
        _cyl_shape(bw * 0.14, 0.022,
                   (-bl * 0.22, body_top + 0.016, 0), carbon,
                   rotation=(1, 0, 0, 1.5708), roughness=0.3, metalness=0.7),
        _cyl_shape(bw * 0.085, 0.026,
                   (-bl * 0.22, body_top + 0.016, 0), neon,
                   rotation=(1, 0, 0, 1.5708), roughness=0.25, metalness=0.3,
                   emissive=neon_glow),
    ]
    for side in (-1, 1):
        body_shapes.extend([
            _box_shape((bl * 0.58, bh * 0.34, bw * 0.10),
                       (-bl * 0.02, gc + bh * 0.38, side * bw * 0.46),
                       carbon, roughness=0.35, metalness=0.7),
            _box_shape((bl * 0.44, 0.010, 0.006),
                       (-bl * 0.02, gc + bh * 0.24, side * bw * 0.50),
                       neon, roughness=0.3, metalness=0.2, emissive=neon_glow),
            _box_shape((0.010, 0.014, bw * 0.22),
                       (bl * 0.495, gc + bh * 0.42, side * bw * 0.30),
                       neon, roughness=0.3, metalness=0.2, emissive=neon_glow),
            _box_shape((0.040, 0.050, 0.010),
                       (-bl * 0.52, body_top + 0.015, side * bw * 0.44),
                       carbon, roughness=0.35, metalness=0.7),
        ])
    body_text = "\n    ".join(body_shapes)
    return f"""DEF CAR Robot {{
  name "car"
  translation {_num(start['x'])} 0 {_num(-start['y'])}
  rotation 0 1 0 {_num(start.get('yaw_rad', 0.0))}
  controller "car_bridge"
  controllerArgs [ "{sid_dir}" ]
  selfCollision {'TRUE' if phys.get('self_collision') else 'FALSE'}
  boundingObject {body_bounding}
  physics Physics {{ density -1 mass {_num(phys['mass_kg'])} }}
  children [
    {body_text}
    Camera {{
      name "cam"
      translation {_num(cam_tx)} {_num(cam_ty)} {_num(cam_tz)}
      rotation {_num(cam_rot[0])} {_num(cam_rot[1])} {_num(cam_rot[2])} {_num(cam_rot[3])}
      width {int(cam['width'])}
      height {int(cam['height'])}
      fieldOfView {_num(hfov)}
      near 0.01
      far 60
    }}
    Gyro {{ name "gyro" }}
    Accelerometer {{ name "accel" }}
    InertialUnit {{ name "imu_t" }}
    GPS {{ name "gps" }}
{wheel_joint('wheel_fl', front_x, left_z, 'steer_l')}
{wheel_joint('wheel_fr', front_x, right_z, 'steer_r')}
{wheel_joint('wheel_rl', rear_x, left_z, None)}
{wheel_joint('wheel_rr', rear_x, right_z, None)}
  ]
}}"""


def build_world_wbt(world: Dict[str, Any], vehicle: Dict[str, Any],
                    track_image_path: str, sid_dir: str, state_path: str,
                    envconfig: Optional[Dict[str, Any]] = None) -> str:
    env = resolve_envconfig(envconfig)
    light = env["lighting"]
    sky = " ".join(_num(float(x)) for x in light["sky_color"])
    dir_col = " ".join(_num(float(x)) for x in light["directional_color"])
    # Fog is intentionally NOT a Webots global Fog node: that also fogs the
    # supervisor Free View. It is applied to the onboard camera in postproc.
    fog_block = ""
    track = world.get("track", {})
    W = float(track.get("width_m", 6.0))
    H = float(track.get("height_m", 4.0))
    phys = {**DEFAULT_PHYSICS, **vehicle.get("vehicle", {}).get("physics", {})}
    friction = float(phys["tire_friction"])
    margin = GROUND_MARGIN_M
    platform_w = W + 2.0 * margin
    platform_h = H + 2.0 * margin
    target = (W / 2.0, H / 2.0, 0.0)
    hfov = math.radians(60.0)
    vfov = 2 * math.atan(math.tan(hfov / 2) * FREECAM_H / FREECAM_W)
    dist = max((W / 2) / math.tan(hfov / 2), (H / 2) / math.tan(vfov / 2)) * 1.15
    plat_col = (0.941176, 0.941176, 0.941176)
    # Four coplanar strips around the textured track plane keep the off-track
    # surface continuous out to the platform edge (no sky/void next to lane).
    plat_strips = [
        (-margin / 2.0, -H / 2.0, margin, H + 2.0 * margin),       # west
        (W + margin / 2.0, -H / 2.0, margin, H + 2.0 * margin),    # east
        (W / 2.0, margin / 2.0, W, margin),                        # south
        (W / 2.0, -H - margin / 2.0, W, margin),                   # north
    ]
    platform_blocks = []
    for i, (tx, tz, sx, sz) in enumerate(plat_strips):
        platform_blocks.append(f"""Solid {{
  translation {_num(tx)} 0 {_num(tz)}
  rotation 1 0 0 -1.5708
  name "platform_border_{i}"
  children [
    Shape {{ appearance {_appearance(plat_col, 1.0, 0.0)} geometry Plane {{ size {_num(sx)} {_num(sz)} }} }}
  ]
}}""")
    platform_visual = "\n".join(platform_blocks)
    az, el = math.radians(45.0), math.radians(35.0)
    eye_w = frames.freecam_eye_webots(target[0], target[1], target[2], dist, az, el)
    target_w = frames.world2d_to_webots(*target)
    rot = frames.look_at_axis_angle(eye_w, target_w)

    obstacles = []
    defs = obstacle_def_names(world)
    for defname, ob in zip(defs, world.get("obstacles", []) or []):
        x, y = float(ob["x"]), float(ob["y"])
        if ob.get("type") == "barrel":
            d, h = float(ob["diameter_m"]), float(ob["height_m"])
            obstacles.append(f"""DEF {defname} Solid {{
  translation {_num(x)} {_num(h / 2)} {_num(-y)}
  rotation 1 0 0 -1.5708
  name "obstacle_{ob.get('id', 'barrel')}"
  children [
    Shape {{ appearance {_appearance((0.55, 0.32, 0.12))} geometry Cylinder {{ height {_num(h)} radius {_num(d / 2)} }} }}
  ]
  boundingObject Cylinder {{ height {_num(h)} radius {_num(d / 2)} }}
}}""")
        elif ob.get("type") == "box":
            sx, sy, sz = [float(v) for v in ob["size_m"]]
            yaw = float(ob.get("yaw_rad", 0.0))
            obstacles.append(f"""DEF {defname} Solid {{
  translation {_num(x)} {_num(sz / 2)} {_num(-y)}
  rotation 0 1 0 {_num(yaw)}
  name "obstacle_{ob.get('id', 'box')}"
  children [
    Shape {{ appearance {_appearance((0.45, 0.45, 0.5))} geometry Box {{ size {_num(sx)} {_num(sz)} {_num(sy)} }} }}
  ]
  boundingObject Box {{ size {_num(sx)} {_num(sz)} {_num(sy)} }}
}}""")
        elif ob.get("type") == "pedestrian":
            obstacles.append(_pedestrian_solid(defname, ob))

    qr_blocks = []
    if world.get("qr_codes"):
        qr_dir = Path(sid_dir) / "worlds" / "qr"
        for item in qr.generate_world_qr_images(world, qr_dir):
            qr_blocks.append(_qr_solid(item))
    qr_block = chr(10).join(qr_blocks)

    theme = str(world.get("background") or "default")
    if theme not in skybox.SKYBOX_THEMES:
        theme = "default"
    if theme == "default":
        background_block = f"""Background {{
  skyColor [ {sky} ]
}}"""
    else:
        faces = skybox.ensure_skybox(theme, Path(sid_dir) / "worlds" / "skybox")
        face_lines = "\n".join(
            f'  {face}Url [ "{Path(faces[face]).resolve()}" ]'
            for face in ("back", "bottom", "front", "left", "right", "top"))
        background_block = f"""Background {{
  skyColor [ {sky} ]
{face_lines}
}}"""

    tex_url = str(Path(track_image_path).resolve())
    mid = chr(10).join(obstacles)
    return f"""#VRML_SIM R2025a utf8

WorldInfo {{
  basicTimeStep {BASIC_TIME_STEP_MS}
  coordinateSystem "EUN"
  gpsCoordinateSystem "local"
  randomSeed 1
  contactProperties [
    ContactProperties {{
      material1 "tire"
      material2 "default"
      coulombFriction {_num(friction)}
      softCFM 0.001
    }}
  ]
}}
Viewpoint {{
  orientation 0 1 0 2.35619
  position {_num(W * 0.7)} {_num(max(W, H) * 0.8)} {_num(H * 0.8)}
}}
{background_block}
DirectionalLight {{
  direction -0.5 -1 -0.5
  intensity {_num(float(light['directional_intensity']))}
  color {dir_col}
}}
{fog_block}
Solid {{
  translation {_num(W / 2)} 0 {_num(-H / 2)}
  rotation 1 0 0 -1.5708
  name "ground"
  children [
    Shape {{
      appearance PBRAppearance {{
        baseColorMap ImageTexture {{ url "{tex_url}" }}
        roughness 1
        metalness 0
      }}
      geometry Plane {{ size {_num(W)} {_num(H)} }}
    }}
  ]
}}
{platform_visual}
Solid {{
  translation {_num(W / 2)} -0.05 {_num(-H / 2)}
  name "ground_collision"
  boundingObject Box {{ size {_num(platform_w)} 0.1 {_num(platform_h)} }}
}}
{mid}
{qr_block}
{_car_wbt(world, vehicle, sid_dir)}
DEF FREECAM Robot {{
  name "freecam_robot"
  supervisor TRUE
  controller "freecam"
  controllerArgs [ "{sid_dir}" ]
  translation {_num(eye_w[0])} {_num(eye_w[1])} {_num(eye_w[2])}
  rotation {_num(rot[0])} {_num(rot[1])} {_num(rot[2])} {_num(rot[3])}
  children [
    Camera {{
      name "viewcam"
      width {FREECAM_W}
      height {FREECAM_H}
      fieldOfView 1.0471975511965976
      near 0.05
      far 120
    }}
  ]
}}
"""


def copy_controllers(sid_dir: str, app_root: str | None = None) -> None:
    root = Path(app_root) if app_root else Path(__file__).resolve().parents[1]
    dst_root = Path(sid_dir) / "controllers"
    for name in ("car_bridge", "freecam"):
        src = root / "controllers" / name / name
        dst_dir = dst_root / name
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst = dst_dir / name
        if src.exists():
            if dst.exists() or dst.is_symlink():
                dst.unlink()
            shutil.copy2(src, dst)
            dst.chmod(0o755)


def load_session_envconfig(sid_dir: str) -> Dict[str, Any]:
    path = Path(sid_dir) / "envconfig.json"
    if not path.is_file():
        return ideal_envconfig()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return resolve_envconfig(data)
    except Exception:
        return ideal_envconfig()


def generate_worldgen(sid_dir: str, state_path: str, world: Dict[str, Any],
                      vehicle: Dict[str, Any], track_image_path: str | None = None,
                      app_root: str | None = None, imu_seed: int = IMU_SEED,
                      envconfig: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    sid = Path(sid_dir)
    worlds_dir = sid / "worlds"
    worlds_dir.mkdir(parents=True, exist_ok=True)
    if track_image_path is None:
        track_image_path = str(sid / "track.png")
    env = resolve_envconfig(envconfig)
    wbt = build_world_wbt(world, vehicle, track_image_path, str(sid.resolve()), state_path,
                          envconfig=env)
    scene = build_scene_text(world, vehicle, state_path, imu_seed=imu_seed,
                             envconfig=env)
    wbt_path = worlds_dir / "world.wbt"
    scene_path = sid / "scene.txt"
    wbt_path.write_text(wbt, encoding="utf-8")
    scene_path.write_text(scene, encoding="utf-8")
    copy_controllers(str(sid), app_root)
    return {"wbt_path": str(wbt_path), "scene_path": str(scene_path)}


def load_session_inputs(sid_dir: str):
    sid = Path(sid_dir)
    world = json.loads((sid / "world.json").read_text(encoding="utf-8"))
    vehicle = json.loads((sid / "vehicle.json").read_text(encoding="utf-8"))
    return world, vehicle


