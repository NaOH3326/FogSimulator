"""World generation: world.json + vehicle.json + track.png -> worlds/world.wbt + scene.txt.

Pure template builder so tests can inspect output without Webots.
"""

from __future__ import annotations

import json
import math
import shutil
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import frames
from .envconfig import ideal_envconfig, resolve_envconfig

DEFAULT_VEHICLE_GEOM = {
    "wheelbase_m": 0.40, "track_width_m": 0.26, "wheel_radius_m": 0.05,
    "wheel_width_m": 0.03, "wheel_mass_kg": 0.05,
}
DEFAULT_PHYSICS = {
    "mass_kg": 1.5, "body_size_m": [0.36, 0.22, 0.10], "ground_clearance_m": 0.03,
    "tire_friction": 1.0, "steering_limit_rad": 0.50, "self_collision": False,
}
DEFAULT_SERVO = {"tau_s": 0.08, "max_rate_deg_s": 300.0, "deadband_deg": 1.0, "latency_s": 0.0}
DEFAULT_MOTOR = {"tau_s": 0.15, "max_accel_mps2": 2.0, "max_speed_mps": 3.0}
DEFAULT_CAMERA = {
    "width": 1280, "height": 720, "fov_deg": 60.0, "fps": 30,
    "mount": {"x_m": 0.12, "y_m": 0.0, "z_m": 0.16, "pitch_deg": 0.0},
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


def _appearance(rgb, roughness: float = 0.8) -> str:
    return (f"PBRAppearance {{ baseColor {_num(rgb[0])} {_num(rgb[1])} {_num(rgb[2])} "
            f"roughness {_num(roughness)} metalness 0 }}")


def _box_shape(size_xyz, translation, rgb) -> str:
    return (f"Transform {{ translation {_num(translation[0])} {_num(translation[1])} "
            f"{_num(translation[2])} children [ Shape {{ appearance {_appearance(rgb)} "
            f"geometry Box {{ size {_num(size_xyz[0])} {_num(size_xyz[1])} {_num(size_xyz[2])} }} }} ] }}")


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
        f"deadband {_num(servo['deadband_deg'])} latency {_num(servo['latency_s'])}",
        f"motor tau {_num(motor['tau_s'])} max_accel {_num(motor['max_accel_mps2'])} "
        f"max_speed {_num(motor['max_speed_mps'])} "
        f"wheel_radius {_num(v.get('wheel_radius_m', 0.05))} "
        f"wheel_width {_num(v.get('wheel_width_m', 0.03))} "
        f"steering_limit {_num(phys['steering_limit_rad'])}",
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
    for ob in world.get("obstacles", []):
        if ob.get("type") == "barrel":
            lines.append(f"obstacle barrel {_num(ob['x'])} {_num(ob['y'])} "
                         f"{_num(ob['diameter_m'])} {_num(ob['height_m'])}")
        elif ob.get("type") == "box":
            sx, sy, sz = ob["size_m"]
            lines.append(f"obstacle box {_num(ob['x'])} {_num(ob['y'])} "
                         f"{_num(sx)} {_num(sy)} {_num(sz)} {_num(ob.get('yaw_rad', 0.0))}")
    lines.append("osd " + ("1" if osd.get("enabled") else "0") + " " +
                 _num(osd["range_m"]) + " " + str(int(osd["scan_angles"])) + " " +
                 " ".join(str(int(c)) for c in osd["color_rgb"]))
    return "\n".join(lines) + "\n"


# === WORLdGEN_PART2 ===

def _wheel_solid(name: str, wheel_radius: float, wheel_width: float, wheel_mass: float,
                 translation: str = "0 0 0") -> str:
    # Webots Cylinder's axis is local Z, which is already the wheel axle.
    return f"""DEF {name} Solid {{
  translation {translation}
  name "{name}"
  contactMaterial "tire"
  physics Physics {{ density -1 mass {_num(wheel_mass)} }}
  children [
    Shape {{
      appearance {_appearance((0.12, 0.12, 0.13), 0.9)}
      geometry Cylinder {{ height {_num(wheel_width)} radius {_num(wheel_radius)} }}
    }}
    Shape {{
      appearance {_appearance((0.85, 0.78, 0.25), 0.5)}
      geometry Box {{ size {_num(wheel_radius * 1.65)} {_num(wheel_radius * 0.22)} {_num(wheel_width * 1.06)} }}
    }}
  ]
  boundingObject Cylinder {{ height {_num(wheel_width)} radius {_num(wheel_radius)} }}
}}"""


def _motor(name: str, max_vel: float, position: bool) -> str:
    pid = " controlPID 100 0 0" if position else ""
    # Low torque: the car is a coarse ~1.7 kg rigid body, high torque flips it.
    return (f'RotationalMotor {{ name "{name}" maxVelocity {_num(max_vel)} '
            f'maxTorque 0.5{pid} }}')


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
      device [ {_motor(motor_name, wheel_max_vel, False)} ]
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
      device [ {_motor(steer_name, max_rate_rad * 1.5, True)} ]
      device2 [ {_motor(motor_name, wheel_max_vel, False)} ]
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
    {_box_shape((bl, bh, bw), (0, body_y, 0), (0.22, 0.30, 0.42))}
    {_box_shape((0.05, 0.035, 0.035), (cam_tx, cam_ty, cam_tz), (0.08, 0.08, 0.08))}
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
    fog = env["fog"]
    sky = " ".join(_num(float(x)) for x in light["sky_color"])
    dir_col = " ".join(_num(float(x)) for x in light["directional_color"])
    fog_block = ""
    if fog.get("enabled"):
        fc = " ".join(_num(float(c) / 255.0) for c in fog["color_rgb"])
        fog_block = (
            "Fog {\n"
            f"  color {fc}\n"
            f"  fogType \"{fog['fog_type']}\"\n"
            f"  visibilityRange {_num(fog['visibility_m'])}\n"
            "}\n"
        )
    track = world.get("track", {})
    W = float(track.get("width_m", 6.0))
    H = float(track.get("height_m", 4.0))
    phys = {**DEFAULT_PHYSICS, **vehicle.get("vehicle", {}).get("physics", {})}
    friction = float(phys["tire_friction"])
    target = (W / 2.0, H / 2.0, 0.0)
    hfov = math.radians(60.0)
    vfov = 2 * math.atan(math.tan(hfov / 2) * FREECAM_H / FREECAM_W)
    dist = max((W / 2) / math.tan(hfov / 2), (H / 2) / math.tan(vfov / 2)) * 1.15
    az, el = math.radians(45.0), math.radians(35.0)
    eye_w = frames.freecam_eye_webots(target[0], target[1], target[2], dist, az, el)
    target_w = frames.world2d_to_webots(*target)
    rot = frames.look_at_axis_angle(eye_w, target_w)

    obstacles = []
    for ob in world.get("obstacles", []):
        x, y = float(ob["x"]), float(ob["y"])
        if ob.get("type") == "barrel":
            d, h = float(ob["diameter_m"]), float(ob["height_m"])
            obstacles.append(f"""Solid {{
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
            obstacles.append(f"""Solid {{
  translation {_num(x)} {_num(sz / 2)} {_num(-y)}
  rotation 0 1 0 {_num(yaw)}
  name "obstacle_{ob.get('id', 'box')}"
  children [
    Shape {{ appearance {_appearance((0.45, 0.45, 0.5))} geometry Box {{ size {_num(sx)} {_num(sz)} {_num(sy)} }} }}
  ]
  boundingObject Box {{ size {_num(sx)} {_num(sz)} {_num(sy)} }}
}}""")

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
Background {{
  skyColor [ {sky} ]
}}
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
Solid {{
  translation {_num(W / 2)} -0.05 {_num(-H / 2)}
  name "ground_collision"
  boundingObject Box {{ size {_num(W)} 0.1 {_num(H)} }}
}}
{mid}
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


