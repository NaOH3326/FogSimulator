// car_bridge: passive Webots Robot controller (zero network I/O).
// Samples sensors -> state.bin; reads input slot + reset_epoch -> actuator
// models -> motor joints. Never writes input slots.
#include <webots/accelerometer.h>
#include <webots/camera.h>
#include <webots/gps.h>
#include <webots/gyro.h>
#include <webots/inertial_unit.h>
#include <webots/motor.h>
#include <webots/robot.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <random>
#include <string>
#include <vector>

#include "../common/frames.hpp"
#include "../common/models.hpp"
#include "../common/scene_text.hpp"
#include "../common/state_buffer.h"

namespace {

volatile std::sig_atomic_t g_stop = 0;
void on_signal(int) { g_stop = 1; }

std::string scene_path_from_args(int argc, char** argv) {
  if (argc > 1 && argv[1] && argv[1][0]) {
    std::string dir(argv[1]);
    while (dir.size() > 1 && dir.back() == '/') dir.pop_back();
    return dir + "/scene.txt";
  }
  const char* env = std::getenv("FOGSIM_SCENE");
  if (env && env[0]) return std::string(env);
  return "scene.txt";
}

bool sane_input(float v) { return std::isfinite(v); }

}  // namespace

int main(int argc, char** argv) {
  std::signal(SIGTERM, on_signal);
  std::signal(SIGINT, on_signal);

  fogsim::SceneConfig scene;
  try {
    scene = fogsim::parse_scene(scene_path_from_args(argc, argv));
  } catch (const std::exception& e) {
    std::fprintf(stderr, "[car_bridge] scene parse error: %s\n", e.what());
    return 1;
  }

  fogsim::StateBuffer buf;
  try {
    buf = fogsim::StateBuffer::open(scene.state_path);
  } catch (const std::exception& e) {
    std::fprintf(stderr, "[car_bridge] state buffer open error: %s\n", e.what());
    return 1;
  }

  wb_robot_init();
  const int dt_ms = static_cast<int>(wb_robot_get_basic_time_step());
  if (dt_ms <= 0) {
    std::fprintf(stderr, "[car_bridge] invalid basic time step\n");
    wb_robot_cleanup();
    return 1;
  }
  const double dt = dt_ms / 1000.0;

  WbDeviceTag cam = wb_robot_get_device("cam");
  WbDeviceTag gyro = wb_robot_get_device("gyro");
  WbDeviceTag accel = wb_robot_get_device("accel");
  WbDeviceTag imu_t = wb_robot_get_device("imu_t");
  WbDeviceTag gps = wb_robot_get_device("gps");
  WbDeviceTag steer_l = wb_robot_get_device("steer_l");
  WbDeviceTag steer_r = wb_robot_get_device("steer_r");
  WbDeviceTag wheel_fl = wb_robot_get_device("wheel_fl");
  WbDeviceTag wheel_fr = wb_robot_get_device("wheel_fr");
  WbDeviceTag wheel_rl = wb_robot_get_device("wheel_rl");
  WbDeviceTag wheel_rr = wb_robot_get_device("wheel_rr");

  if (!cam || !gyro || !accel || !imu_t || !gps || !steer_l || !steer_r ||
      !wheel_fl || !wheel_fr || !wheel_rl || !wheel_rr) {
    std::fprintf(stderr, "[car_bridge] missing Webots device tag\n");
    wb_robot_cleanup();
    return 1;
  }

  const int sample_steps = std::max(1, scene.camera_sample_steps);
  wb_camera_enable(cam, sample_steps * dt_ms);
  wb_gyro_enable(gyro, dt_ms);
  wb_accelerometer_enable(accel, dt_ms);
  wb_gps_enable(gps, dt_ms);
  wb_inertial_unit_enable(imu_t, dt_ms);

  fogsim::ServoModel servo;
  for (auto& p : scene.servo_calib) {
    servo.calib.pts.push_back(fogsim::CalibrationPoint{p.first, p.second});
  }
  servo.tau_s = scene.servo_tau;
  servo.max_rate_deg_s = scene.servo_max_rate_deg_s;
  servo.deadband_deg = scene.servo_deadband_deg;
  servo.steering_limit_rad = scene.steering_limit_rad;
  servo.load_rate_drop = scene.servo_load_rate_drop;
  const double servo_period_s = 1.0 / std::max(1.0, scene.servo_refresh_hz);
  const int servo_period_steps = std::max(
      1, static_cast<int>(std::lround(servo_period_s / dt)));
  int servo_step_ctr = 0;
  double servo_cmd_deg = 0.0;
  double steer_rad = 0.0;

  fogsim::MotorModel motor;
  motor.tau_s = scene.motor_tau;
  motor.max_accel_mps2 = scene.motor_max_accel_mps2;
  motor.max_speed_mps = scene.motor_max_speed_mps;
  motor.wheel_radius_m = scene.wheel_radius_m;

  // Fixed seed; reset does NOT reseed (DESIGN §6.4).
  std::mt19937 rng(static_cast<uint32_t>(scene.imu_seed));
  std::normal_distribution<double> gauss(0.0, 1.0);
  // envconfig IMU disturbances use an independent generator / drift state.
  std::mt19937 env_rng(static_cast<uint32_t>(scene.env_seed));
  std::normal_distribution<double> env_gauss(0.0, 1.0);
  std::uniform_real_distribution<double> env_uniform(0.0, 1.0);
  std::array<double, 6> env_walk_bias{{0, 0, 0, 0, 0, 0}};

  const size_t raw_bytes = static_cast<size_t>(scene.camera_w) *
                           static_cast<size_t>(scene.camera_h) * 4;
  std::vector<uint8_t> raw(raw_bytes, 0);

  uint64_t epoch = buf.reset_epoch();
  double baseline = wb_robot_get_time();
  uint64_t frame_seq = 0;
  uint64_t step_ctr = 0;
  int sample_ctr = 0;

  wb_motor_set_position(steer_l, 0.0);
  wb_motor_set_position(steer_r, 0.0);
  // Velocity-controlled wheel motors: position target INFINITY switches mode.
  const double kInf = std::numeric_limits<double>::infinity();
  wb_motor_set_position(wheel_fl, kInf);
  wb_motor_set_position(wheel_fr, kInf);
  wb_motor_set_position(wheel_rl, kInf);
  wb_motor_set_position(wheel_rr, kInf);
  wb_motor_set_velocity(wheel_fl, 0.0);
  wb_motor_set_velocity(wheel_fr, 0.0);
  wb_motor_set_velocity(wheel_rl, 0.0);
  wb_motor_set_velocity(wheel_rr, 0.0);
  buf.set_car_ready(true);

  while (!g_stop) {
    if (wb_robot_step(dt_ms) == -1) break;
    const double sim_t = wb_robot_get_time();

    // reset_epoch is the only cross-process reset command.
    const uint64_t new_epoch = buf.reset_epoch();
    if (new_epoch != epoch) {
      epoch = new_epoch;
      baseline = sim_t;
      frame_seq = 0;
      step_ctr = 0;
      sample_ctr = 0;
      servo.reset();
      motor.reset();
      servo_step_ctr = 0;
      servo_cmd_deg = 0.0;
      steer_rad = 0.0;
      env_walk_bias.fill(0.0);
      env_rng.seed(static_cast<uint32_t>(scene.env_seed));
      buf.invalidate_frame(fogsim::StateBuffer::kRaw, epoch);
      buf.invalidate_imu(epoch);
      wb_motor_set_position(steer_l, 0.0);
      wb_motor_set_position(steer_r, 0.0);
      wb_motor_set_velocity(wheel_fl, 0.0);
      wb_motor_set_velocity(wheel_fr, 0.0);
      wb_motor_set_velocity(wheel_rl, 0.0);
      wb_motor_set_velocity(wheel_rr, 0.0);
    }

    fogsim::InputState in;
    try {
      in = buf.read_input();
    } catch (const std::exception&) {
      in = fogsim::InputState{};
    }
    if (!sane_input(in.servo_deg)) in.servo_deg = 0.0f;
    if (!sane_input(in.left_mps)) in.left_mps = 0.0f;
    if (!sane_input(in.right_mps)) in.right_mps = 0.0f;

    // Digital servo: latch the new set-point at its refresh rate (50 Hz by
    // default) and move linearly at max_rate between updates.  Steering load
    // (tyre scrub growing with steer angle and ground speed) reduces the
    // available slew rate, so a loaded servo lags more than the no-load spec.
    {
      const double lim = std::max(0.05, scene.steering_limit_rad);
      const double target_rad = std::fabs(
          servo.calib.to_wheel_rad(servo.calib.clamp_deg(in.servo_deg)));
      const double steer_norm = std::min(
          1.0, std::max(std::fabs(steer_rad), target_rad) / lim);
      const double speed_norm = std::min(
          1.0, 0.5 * (std::fabs(motor.left_mps) + std::fabs(motor.right_mps)) / 2.0);
      servo.load = std::clamp(steer_norm * (0.45 + 0.55 * speed_norm), 0.0, 1.0);
    }
    if (servo_step_ctr == 0) {
      servo_cmd_deg = in.servo_deg;
      steer_rad = servo.step(servo_cmd_deg, servo_period_steps * dt);
    }
    servo_step_ctr = (servo_step_ctr + 1) % servo_period_steps;
    const fogsim::AckermannAngles steer =
        fogsim::ackermann_angles(steer_rad, scene.wheelbase_m,
                                 scene.track_width_m, scene.steering_limit_rad);
    motor.step(in.left_mps, in.right_mps, dt);
    const double omega_l = fogsim::frames::drive_omega(motor.left_mps, scene.wheel_radius_m);
    const double omega_r = fogsim::frames::drive_omega(motor.right_mps, scene.wheel_radius_m);
    // Ackermann front wheels follow a wider radius than the rear axle: their
    // rolling speed is rear speed / cos(steer_angle).  Matching this avoids
    // tyre scrub/binding when grip is high.
    const double cos_l = std::cos(steer.left);
    const double cos_r = std::cos(steer.right);
    const double front_l = std::abs(cos_l) > 0.2 ? motor.left_mps / cos_l : motor.left_mps;
    const double front_r = std::abs(cos_r) > 0.2 ? motor.right_mps / cos_r : motor.right_mps;
    const double omega_fl = fogsim::frames::drive_omega(front_l, scene.wheel_radius_m);
    const double omega_fr = fogsim::frames::drive_omega(front_r, scene.wheel_radius_m);

    wb_motor_set_position(steer_l, steer.left);
    wb_motor_set_position(steer_r, steer.right);
    wb_motor_set_velocity(wheel_fl, omega_fl);
    wb_motor_set_velocity(wheel_rl, omega_l);
    wb_motor_set_velocity(wheel_fr, omega_fr);
    wb_motor_set_velocity(wheel_rr, omega_r);

    const uint64_t rel_ns =
        static_cast<uint64_t>(std::max(0.0, (sim_t - baseline)) * 1e9 + 0.5);

    const double* dbg_gps = wb_gps_get_values(gps);
    const double* dbg_rpy = wb_inertial_unit_get_roll_pitch_yaw(imu_t);
    const double* dbg_gyro = wb_gyro_get_values(gyro);
    const double* dbg_acc = wb_accelerometer_get_values(accel);
    if (std::getenv("FOGSIM_DEBUG_SENSORS") && (step_ctr % 50 == 0) &&
        dbg_gps && dbg_rpy && dbg_gyro && dbg_acc) {
      std::fprintf(stderr,
                   "[car_bridge] dbg t=%.3f gps=(%.3f,%.3f,%.3f) "
                   "rpy=(%.3f,%.3f,%.3f) acc=(%.3f,%.3f,%.3f) gyro=(%.3f,%.3f,%.3f) "
                   "in=(%.2f,%.2f,%.2f) v=(%.3f,%.3f) steer=%.3f (L=%.3f R=%.3f)\n",
                   sim_t - baseline, dbg_gps[0], dbg_gps[1], dbg_gps[2],
                   dbg_rpy[0], dbg_rpy[1], dbg_rpy[2], dbg_acc[0], dbg_acc[1],
                   dbg_acc[2], dbg_gyro[0], dbg_gyro[1], dbg_gyro[2],
                   in.servo_deg, in.left_mps, in.right_mps,
                   motor.left_mps, motor.right_mps, steer_rad,
                   steer.left, steer.right);
      std::fprintf(stderr,
                   "[car_bridge] dbg motor wfl vel=%.3f target=%.2f maxvel=%.2f "
                   "maxtorque=%.2f torque=%.2f type=%d\n",
                   wb_motor_get_velocity(wheel_fl), in.left_mps,
                   wb_motor_get_max_velocity(wheel_fl), wb_motor_get_max_torque(wheel_fl),
                   wb_motor_get_available_torque(wheel_fl),
                   static_cast<int>(wb_motor_get_type(wheel_fl)));
    }

    // Camera frame (BGRA copied immediately; valid only until next step).
    if (sample_ctr == 0) {
      const unsigned char* img = wb_camera_get_image(cam);
      const double* gps_v = wb_gps_get_values(gps);
      const double* rpy = wb_inertial_unit_get_roll_pitch_yaw(imu_t);
      if (img && gps_v && rpy) {
        std::memcpy(raw.data(), img, raw_bytes);
        const fogsim::frames::Pose2D pose =
            fogsim::frames::pose_from_webots_sensors(gps_v, rpy);
        buf.write_raw(epoch, frame_seq, rel_ns, 1,
                      static_cast<float>(pose.x), static_cast<float>(pose.y),
                      static_cast<float>(pose.yaw), raw.data(), raw.size());
        ++frame_seq;
      }
    }
    sample_ctr = (sample_ctr + 1) % sample_steps;

    // IMU: convert raw sensor values to contract frame FIRST, then add
    // Gaussian noise and contract-frame bias (DESIGN §5.3/§6.4).
    const double* gv = wb_gyro_get_values(gyro);
    const double* av = wb_accelerometer_get_values(accel);
    if (gv && av) {
      fogsim::frames::Vec3 a_raw = fogsim::frames::eun_to_contract(
          fogsim::frames::Vec3{av[0], av[1], av[2]});
      fogsim::frames::Vec3 g_raw = fogsim::frames::eun_to_contract(
          fogsim::frames::Vec3{gv[0], gv[1], gv[2]});
      // Vehicle baseline noise + bias (contract frame).
      double a_base[3] = {
          a_raw.x + scene.accel_noise_sigma * gauss(rng) + scene.imu_bias[0],
          a_raw.y + scene.accel_noise_sigma * gauss(rng) + scene.imu_bias[1],
          a_raw.z + scene.accel_noise_sigma * gauss(rng) + scene.imu_bias[2]};
      double g_base[3] = {
          g_raw.x + scene.gyro_noise_sigma * gauss(rng) + scene.imu_bias[3],
          g_raw.y + scene.gyro_noise_sigma * gauss(rng) + scene.imu_bias[4],
          g_raw.z + scene.gyro_noise_sigma * gauss(rng) + scene.imu_bias[5]};
      // envconfig layer: bias random walk, scale error, extra white noise,
      // optional sample dropout (skip publishing this sample).
      const double sqrt_dt = std::sqrt(dt);
      for (int i = 0; i < 6; ++i) {
        if (scene.env_bias_walk[i] > 0.0) {
          env_walk_bias[i] += scene.env_bias_walk[i] * env_gauss(env_rng) * sqrt_dt;
        }
      }
      const bool env_drop = scene.env_imu_dropout_prob > 0.0 &&
                            env_uniform(env_rng) < scene.env_imu_dropout_prob;
      if (!env_drop) {
        float accel_out[3];
        float gyro_out[3];
        for (int i = 0; i < 3; ++i) {
          const double noise = (scene.env_accel_noise_extra > 0.0)
                                   ? scene.env_accel_noise_extra * env_gauss(env_rng)
                                   : 0.0;
          accel_out[i] = static_cast<float>(
              a_base[i] * scene.env_scale_error[i] + env_walk_bias[i] + noise);
          const double gnoise = (scene.env_gyro_noise_extra > 0.0)
                                    ? scene.env_gyro_noise_extra * env_gauss(env_rng)
                                    : 0.0;
          gyro_out[i] = static_cast<float>(
              g_base[i] * scene.env_scale_error[3 + i] + env_walk_bias[3 + i] + gnoise);
        }
        buf.write_imu(epoch, 1, accel_out, gyro_out, rel_ns);
      }
    }

    ++step_ctr;
    buf.set_sim_counters(step_ctr, rel_ns);
  }

  buf.set_car_ready(false);
  wb_robot_cleanup();
  return 0;
}
