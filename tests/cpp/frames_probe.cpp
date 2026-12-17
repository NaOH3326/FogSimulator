#include "frames.hpp"
#include "models.hpp"
#include "scene_text.hpp"

#include <cassert>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <string>

using namespace fogsim;

static bool near(double a, double b, double eps = 1e-9) { return std::fabs(a - b) <= eps; }

int main(int argc, char** argv) {
  // Frames
  auto v = frames::webots_local_to_contract({1, 2, 3});
  assert(near(v.x, 1) && near(v.y, -3) && near(v.z, 2));
  auto inv = frames::contract_to_webots_local({1, -3, 2});
  assert(near(inv.x, 1) && near(inv.y, 2) && near(inv.z, 3));
  auto e = frames::eun_to_contract({1, 2, 3});
  assert(near(e.x, 1) && near(e.y, -3) && near(e.z, 2));
  auto w2 = frames::world2d_to_webots(1, 2, 0.5);
  assert(near(w2.x, 1) && near(w2.y, 0.5) && near(w2.z, -2));
  double rpy[3] = {0.0, 0.0, 0.0};
  assert(near(frames::yaw_from_inertial_eun(rpy), 0.0));
  rpy[1] = frames::kPi / 2;  // left/north turn => contract yaw +pi/2
  assert(near(frames::yaw_from_inertial_eun(rpy), frames::kPi / 2));
  double gps[3] = {1.0, 9.0, -2.0};
  auto pose = frames::pose_from_webots_sensors(gps, rpy);
  assert(near(pose.x, 1) && near(pose.y, 2) && near(pose.yaw, frames::kPi / 2));
  rpy[1] = 0.0;  // heading +X => yaw 0
  pose = frames::pose_from_webots_sensors(gps, rpy);
  assert(near(pose.yaw, 0.0));
  assert(near(frames::drive_omega(1.0, 0.05), -20.0));
  assert(near(frames::clamp_steering(2.0, 0.5), 0.5));
  auto cam_pt = frames::camera_ground_point({1.0, 2.0, frames::kPi / 2}, 0.2, 0.0);
  assert(near(cam_pt.x, 1.0) && near(cam_pt.y, 2.2));

  // Servo model
  ServoModel servo;
  servo.calib.pts = {{-45.0, -0.5}, {0.0, 0.0}, {45.0, 0.5}};
  servo.tau_s = 0.0;
  servo.deadband_deg = 1.0;
  servo.max_rate_deg_s = 10000.0;
  servo.steering_limit_rad = 0.5;
  assert(near(servo.step(45.0, 0.01), 0.5));
  assert(near(servo.step(44.2, 0.01), 0.5));  // inside deadband -> hold
  // rate limit: 100 deg/s * 0.01 = 1 deg -> from 45 toward 0 gives 44 deg
  ServoModel s2;
  s2.calib.pts = {{-45.0, -0.5}, {0.0, 0.0}, {45.0, 0.5}};
  s2.tau_s = 0.0; s2.deadband_deg = 0.0; s2.max_rate_deg_s = 100.0;
  s2.current_deg = 45.0;
  double r1 = s2.step(0.0, 0.01);  // cur 45 -> 44 deg -> 44/90 rad
  assert(near(r1, 44.0 / 90.0, 1e-9));
  // steering limit clamp
  ServoModel s3 = s2;
  s3.steering_limit_rad = 0.1;
  assert(near(s3.step(45.0, 1.0), 0.1));
  // Calibration sign flip (decreasing table) works
  ServoCalibration flip; flip.pts = {{-45, 0.5}, {0, 0}, {45, -0.5}};
  assert(near(flip.to_wheel_rad(45), -0.5));

  // Ackermann front-wheel steering: inner wheel turns more than outer.
  auto ack_l = ackermann_angles(0.30, 0.40, 0.26, 0.50);
  assert(ack_l.left > 0.30 && ack_l.right < 0.30);
  assert(ack_l.left > ack_l.right && ack_l.right > 0.0);
  double ack_check = std::atan(0.40 / (0.40 / std::tan(0.30) - 0.13));
  assert(near(ack_l.left, ack_check, 1e-9));
  auto ack_r = ackermann_angles(-0.30, 0.40, 0.26, 0.50);
  assert(ack_r.left < 0.0 && ack_r.right < 0.0);
  assert(std::fabs(ack_r.right) > std::fabs(ack_r.left));
  auto ack_zero = ackermann_angles(0.0, 0.40, 0.26, 0.50);
  assert(near(ack_zero.left, 0.0) && near(ack_zero.right, 0.0));
  auto ack_clamped = ackermann_angles(0.50, 0.40, 0.26, 0.50);
  assert(ack_clamped.left <= 0.50 + 1e-12 && ack_clamped.right < 0.50);

  // Motor model
  MotorModel motor;
  motor.tau_s = 0.0; motor.max_accel_mps2 = 100.0; motor.max_speed_mps = 3.0;
  motor.step(10.0, -10.0, 0.1);
  assert(near(motor.left_mps, 3.0) && near(motor.right_mps, -3.0));
  MotorModel m2;
  m2.tau_s = 0.0; m2.max_accel_mps2 = 1.0; m2.max_speed_mps = 3.0;
  m2.step(3.0, 0.0, 0.1);
  assert(near(m2.left_mps, 0.1));
  m2.step(3.0, 0.0, 0.1);
  assert(near(m2.left_mps, 0.2));
  // tau first-order step
  MotorModel m3;
  m3.tau_s = 0.15; m3.max_accel_mps2 = 100.0; m3.max_speed_mps = 3.0;
  m3.step(1.0, 0.0, 0.01);
  assert(near(m3.left_mps, 1.0 - std::exp(-0.01 / 0.15), 1e-9));

  // Scene parser (optional path)
  if (argc >= 2) {
    SceneConfig sc = parse_scene(argv[1]);
    assert(!sc.state_path.empty());
    assert(sc.servo_calib.size() >= 2);
    assert(sc.camera_sample_steps >= 1);
    assert(sc.wheelbase_m > 0.0 && sc.track_width_m > 0.0);
    std::printf("scene state=%s start=%.3f,%.3f,%.3f calib=%zu seed=%llu\n",
                sc.state_path.c_str(), sc.start_x, sc.start_y, sc.start_yaw,
                sc.servo_calib.size(), (unsigned long long)sc.imu_seed);
    std::printf("env=%.3f,%.3f,%.3f,%llu\n", sc.env_accel_noise_extra,
                sc.env_gyro_noise_extra, sc.env_imu_dropout_prob,
                (unsigned long long)sc.env_seed);
    std::printf("env_scale=%.3f,%.3f,%.3f,%.3f,%.3f,%.3f\n",
                sc.env_scale_error[0], sc.env_scale_error[1], sc.env_scale_error[2],
                sc.env_scale_error[3], sc.env_scale_error[4], sc.env_scale_error[5]);
    std::printf("env_walk=%.3f,%.3f,%.3f,%.3f,%.3f,%.3f\n",
                sc.env_bias_walk[0], sc.env_bias_walk[1], sc.env_bias_walk[2],
                sc.env_bias_walk[3], sc.env_bias_walk[4], sc.env_bias_walk[5]);
  }
  std::printf("frames/models/scene OK\n");
  return 0;
}
