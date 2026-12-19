// Coordinate-frame conversions shared by the controllers.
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

// Webots local / GPS -> contract FLU (x forward, y left, z up).
inline Vec3 webots_local_to_contract(const Vec3& w) {
  return Vec3{w.x, -w.z, w.y};
}

inline Vec3 contract_to_webots_local(const Vec3& c) {
  return Vec3{c.x, c.z, -c.y};
}

// EUN sensors report in the Webots local frame: (x, -z, y) -> contract FLU.
inline Vec3 eun_to_contract(const Vec3& e) {
  return Vec3{e.x, -e.z, e.y};
}

// 2D world (x right, y up) <-> Webots world (x, 0, -y).
inline Vec3 world2d_to_webots(double x, double y, double z = 0.0) {
  return Vec3{x, z, -y};
}

inline Vec3 webots_to_world2d(const Vec3& w) {
  return Vec3{w.x, -w.z, w.y};
}

inline double contract_yaw_to_webots_rotation(double yaw) { return yaw; }

// InertialUnit yaw is rpy[1] about +Y/up.
inline double yaw_from_inertial_eun(const double inertial_rpy[3]) {
  return wrap_pi(inertial_rpy[1]);
}

// GPS local gives 2D x = X_gps, 2D y = -Z_gps.
inline Pose2D pose_from_webots_sensors(const double gps_xyz[3],
                                       const double inertial_rpy[3]) {
  Pose2D p;
  p.x = gps_xyz[0];
  p.y = -gps_xyz[2];
  p.yaw = yaw_from_inertial_eun(inertial_rpy);
  return p;
}

// steering: wheel_rad > 0 = left turn (about +Y);
// drive: omega_z = -v / r.
inline double clamp_steering(double wheel_rad, double limit_rad) {
  return std::clamp(wheel_rad, -limit_rad, limit_rad);
}
inline double drive_omega(double v_mps, double wheel_radius_m) {
  return -v_mps / wheel_radius_m;
}

inline Vec3 camera_mount_to_webots(double x_m, double y_m, double z_m) {
  return Vec3{x_m, z_m, -y_m};
}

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
