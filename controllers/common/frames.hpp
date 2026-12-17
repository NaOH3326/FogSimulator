// Coordinate-frame conversions. All business code must go through these
// helpers; P0 calibration locks the sign/axis expectations with numeric tests.
#pragma once

#include <algorithm>
#include <cmath>

namespace fogsim {
namespace frames {

constexpr double kPi = 3.14159265358979323846;

struct Vec3 {
  double x = 0.0, y = 0.0, z = 0.0;
};

struct Pose2D {
  double x = 0.0;    // 2D world x (meters)
  double y = 0.0;    // 2D world y (meters, +y = left when facing +x)
  double yaw = 0.0;  // radians, CCW/left positive, 0 = facing +x
};

inline double wrap_pi(double a) {
  while (a > kPi) a -= 2.0 * kPi;
  while (a < -kPi) a += 2.0 * kPi;
  return a;
}

// Webots internal geometry / GPS local -> contract FLU (x forward, y left, z up).
// With car heading +X and Y up, right-handed Webots local Z points to the
// car's right, hence (x, y, z)_contract = (x, -z, y)_webots.
inline Vec3 webots_local_to_contract(const Vec3& w) {
  return Vec3{w.x, -w.z, w.y};
}

// Inverse of webots_local_to_contract(): contract -> Webots local.
inline Vec3 contract_to_webots_local(const Vec3& c) {
  return Vec3{c.x, c.z, -c.y};
}

// Sensors under WorldInfo.coordinateSystem="EUN" (R2025a, P0-calibrated):
// Accelerometer/Gyro report components in the Webots local frame (x forward,
// y up, z right), identical to the local geometric frame. Contract FLU is
// (x forward, y left, z up), hence the same (x, -z, y) mapping. Calibrated with
// static gravity (0,+9.81,0), forward acceleration (+X), left turn gyro (+Y).
inline Vec3 eun_to_contract(const Vec3& e) {
  return Vec3{e.x, -e.z, e.y};
}

// 2D world (x right, y up, z up) <-> Webots world (x, 0, -y) with Y up.
inline Vec3 world2d_to_webots(double x, double y, double z = 0.0) {
  return Vec3{x, z, -y};
}

inline Vec3 webots_to_world2d(const Vec3& w) {
  return Vec3{w.x, -w.z, w.y};
}

// Webots rotation (axis (0,1,0), angle yaw) maps +X toward -Z, i.e. 2D +y
// (left) for positive yaw. So contract yaw maps directly to rotation about +Y.
inline double contract_yaw_to_webots_rotation(double yaw) { return yaw; }

// InertialUnit under EUN (R2025a, P0-calibrated): heading +X gives
// rpy=(0,0,0); turning left gives rpy[1] > 0 (rotation about +Y/up). Note the
// yaw is the second component (rpy[1]), not rpy[2].
inline double yaw_from_inertial_eun(const double inertial_rpy[3]) {
  return wrap_pi(inertial_rpy[1]);
}

// Pose from GPS(WorldInfo.gpsCoordinateSystem="local") + InertialUnit(EUN).
// GPS local returns Webots cartesian coordinates: 2D x = X_gps, 2D y = -Z_gps.
inline Pose2D pose_from_webots_sensors(const double gps_xyz[3],
                                       const double inertial_rpy[3]) {
  Pose2D p;
  p.x = gps_xyz[0];
  p.y = -gps_xyz[2];
  p.yaw = yaw_from_inertial_eun(inertial_rpy);
  return p;
}

// Actuator sign conventions (P0 verified):
//  - steering: wheel_rad > 0 = left turn, rotation about Webots +Y.
//  - drive: wheel axle along +Z; forward (+v) requires negative angular
//    velocity about +Z: omega_z = -v / r.
inline double clamp_steering(double wheel_rad, double limit_rad) {
  return std::clamp(wheel_rad, -limit_rad, limit_rad);
}
inline double drive_omega(double v_mps, double wheel_radius_m) {
  return -v_mps / wheel_radius_m;
}

// Camera mount (contract FLU, origin = ground point under car center):
// x forward, y left, z up. Returns Webots local translation relative to CAR.
inline Vec3 camera_mount_to_webots(double x_m, double y_m, double z_m) {
  return Vec3{x_m, z_m, -y_m};
}

// Camera ground point used by fog check: rotate mount xy by yaw and add car
// 2D pose (z is mount height, unused for footprint).
inline Pose2D camera_ground_point(const Pose2D& car, double mount_x_m,
                                  double mount_y_m) {
  const double c = std::cos(car.yaw), s = std::sin(car.yaw);
  Pose2D p;
  p.x = car.x + c * mount_x_m - s * mount_y_m;
  p.y = car.y + s * mount_x_m + c * mount_y_m;
  p.yaw = car.yaw;
  return p;
}

}  // namespace frames
}  // namespace fogsim
