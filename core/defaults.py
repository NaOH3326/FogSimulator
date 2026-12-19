"""Shared default parameters for worlds, vehicles and generated forms."""

from __future__ import annotations

DEFAULT_VEHICLE_GEOM = {
    "wheelbase_m": 0.132, "track_width_m": 0.153, "wheel_radius_m": 0.032,
    "wheel_width_m": 0.027, "wheel_mass_kg": 0.03,
}
DEFAULT_PHYSICS = {
    "mass_kg": 0.65, "body_size_m": [0.160, 0.120, 0.060], "ground_clearance_m": 0.020,
    "tire_friction": 10.0, "steering_limit_rad": 0.60, "self_collision": False,
}
DEFAULT_SERVO = {
    "tau_s": 0.0, "max_rate_deg_s": 300.0, "deadband_deg": 0.0,
    "latency_s": 0.0, "load_rate_drop": 0.35,
}
DEFAULT_MOTOR = {"tau_s": 0.08, "max_accel_mps2": 3.0, "max_speed_mps": 3.0}
DEFAULT_CAMERA = {
    "width": 1280, "height": 720, "fov_deg": 120.0, "fps": 50,
    "mount": {"x_m": 0.085, "y_m": 0.0, "z_m": 0.20, "pitch_deg": -5.0},
}
DEFAULT_IMU = {"accel_noise_sigma": 0.02, "gyro_noise_sigma": 0.005, "bias": [0] * 6}
DEFAULT_SERVO_CALIBRATION = [[-45.0, -0.45], [0.0, 0.0], [45.0, 0.45]]
