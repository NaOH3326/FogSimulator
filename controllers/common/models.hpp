// Open-loop "API characteristic" actuator models (DESIGN §6.2/§6.3).
// No PID / speed feedback loop: users close the loop in their algorithm.
#pragma once

#include <algorithm>
#include <cmath>
#include <vector>

namespace fogsim {

struct CalibrationPoint {
  double servo_deg = 0.0;
  double wheel_rad = 0.0;
};

struct AckermannAngles {
  double left = 0.0;
  double right = 0.0;
};

// Bicycle-model centre angle -> physical left/right front wheel angles.
// Positive centre angle is a left turn; the left wheel is the inner wheel
// and therefore turns more than the right (outer) wheel.
inline AckermannAngles ackermann_angles(double center_rad, double wheelbase_m,
                                        double track_width_m, double limit_rad) {
  center_rad = std::clamp(center_rad, -limit_rad, limit_rad);
  if (wheelbase_m <= 1e-9 || track_width_m <= 0.0 ||
      std::fabs(center_rad) < 1e-9) {
    return AckermannAngles{center_rad, center_rad};
  }
  const double turn_radius = wheelbase_m / std::tan(center_rad);
  auto wheel = [&](double y_left) {
    return std::clamp(std::atan(wheelbase_m / (turn_radius - y_left)),
                      -limit_rad, limit_rad);
  };
  return AckermannAngles{wheel(0.5 * track_width_m), wheel(-0.5 * track_width_m)};
}

class ServoCalibration {
 public:
  std::vector<CalibrationPoint> pts;

  double clamp_deg(double deg) const {
    if (pts.empty()) return deg;
    return std::clamp(deg, pts.front().servo_deg, pts.back().servo_deg);
  }

  double to_wheel_rad(double servo_deg) const {
    if (pts.empty()) return 0.0;
    if (servo_deg <= pts.front().servo_deg) return pts.front().wheel_rad;
    if (servo_deg >= pts.back().servo_deg) return pts.back().wheel_rad;
    for (size_t i = 1; i < pts.size(); ++i) {
      if (servo_deg <= pts[i].servo_deg) {
        const auto& a = pts[i - 1];
        const auto& b = pts[i];
        double span = b.servo_deg - a.servo_deg;
        if (span <= 0.0) return b.wheel_rad;
        double t = (servo_deg - a.servo_deg) / span;
        return a.wheel_rad + t * (b.wheel_rad - a.wheel_rad);
      }
    }
    return pts.back().wheel_rad;
  }
};

class ServoModel {
 public:
  ServoCalibration calib;
  double tau_s = 0.0;
  double max_rate_deg_s = 300.0;
  double deadband_deg = 0.0;
  double steering_limit_rad = 0.5;
  // Fractional no-load speed lost at full mechanical load.  Real servos slow
  // down and vary with steering resistance; 0 keeps the old constant-rate model.
  double load_rate_drop = 0.0;
  double load = 0.0;  // normalized external load [0, 1], updated by controller
  double current_deg = 0.0;

  void reset() {
    current_deg = 0.0;
    load = 0.0;
  }

  double effective_rate_deg_s() const {
    const double l = std::clamp(load, 0.0, 1.0);
    return std::max(1.0, max_rate_deg_s * (1.0 - std::clamp(load_rate_drop, 0.0, 0.9) * l));
  }

  // Returns steering joint target in radians (positive = left).
  double step(double target_deg, double dt) {
    if (!std::isfinite(target_deg)) return calib.to_wheel_rad(current_deg);
    target_deg = calib.clamp_deg(target_deg);
    if (dt <= 0.0) dt = 0.0;
    double desired = target_deg;
    if (std::fabs(desired - current_deg) <= deadband_deg) {
      desired = current_deg;
    }
    double delta;
    if (tau_s <= 1e-9) {
      delta = desired - current_deg;
    } else {
      delta = (desired - current_deg) * (1.0 - std::exp(-dt / tau_s));
    }
    double max_delta = effective_rate_deg_s() * dt;
    delta = std::clamp(delta, -max_delta, max_delta);
    current_deg += delta;
    double wheel_rad = calib.to_wheel_rad(current_deg);
    return std::clamp(wheel_rad, -steering_limit_rad, steering_limit_rad);
  }
};

class MotorModel {
 public:
  double tau_s = 0.15;
  double max_accel_mps2 = 2.0;
  double max_speed_mps = 3.0;
  double wheel_radius_m = 0.05;
  double left_mps = 0.0;
  double right_mps = 0.0;

  void reset() { left_mps = 0.0; right_mps = 0.0; }

  double step_channel(double current, double target, double dt) const {
    if (!std::isfinite(target)) return current;
    target = std::clamp(target, -max_speed_mps, max_speed_mps);
    double delta;
    if (tau_s <= 1e-9) {
      delta = target - current;
    } else {
      delta = (target - current) * (1.0 - std::exp(-dt / tau_s));
    }
    double max_delta = max_accel_mps2 * dt;
    delta = std::clamp(delta, -max_delta, max_delta);
    return std::clamp(current + delta, -max_speed_mps, max_speed_mps);
  }

  void step(double target_left_mps, double target_right_mps, double dt) {
    left_mps = step_channel(left_mps, target_left_mps, dt);
    right_mps = step_channel(right_mps, target_right_mps, dt);
  }
};

}  // namespace fogsim
