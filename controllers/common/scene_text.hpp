// Minimal flat "scene.txt" parser shared by C++ controllers.
// Format is emitted by worker/worldgen.py and must stay in sync with it.
#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace fogsim {

struct MotionPath {
  std::string def_name;
  std::string id;
  std::string mode = "patrol";
  double speed_mps = 0.8;
  std::vector<std::pair<double, double>> waypoints;
};

struct PedestrianRef {
  std::string def_name;
  std::string id;
  double radius = 0.2;
};

struct SceneConfig {
  std::string state_path;
  double start_x = 0.5, start_y = 2.0, start_yaw = 0.0;
  double width_m = 6.0, height_m = 4.0;

  std::vector<std::pair<double, double>> servo_calib;  // (servo_deg, wheel_rad)
  double servo_tau = 0.0;
  double servo_max_rate_deg_s = 300.0;
  double servo_deadband_deg = 0.0;
  double servo_latency_s = 0.0;
  double servo_refresh_hz = 50.0;
  double servo_load_rate_drop = 0.0;

  double motor_tau = 0.08;
  double motor_max_accel_mps2 = 3.0;
  double motor_max_speed_mps = 3.0;
  double wheel_radius_m = 0.032;
  double wheel_width_m = 0.027;
  double steering_limit_rad = 0.6;
  double wheelbase_m = 0.132;
  double track_width_m = 0.153;

  int camera_w = 1280;
  int camera_h = 720;
  double camera_fov_deg = 120.0;
  int camera_sample_steps = 3;
  double camera_mount_x = 0.085;
  double camera_mount_y = 0.0;
  double camera_mount_z = 0.20;
  double camera_mount_pitch_deg = -5.0;

  int freecam_w = 1280;
  int freecam_h = 720;
  int freecam_sample_steps = 3;

  double accel_noise_sigma = 0.02;
  double gyro_noise_sigma = 0.005;
  std::array<double, 6> imu_bias{{0, 0, 0, 0, 0, 0}};
  uint64_t imu_seed = 12345;

  // envconfig IMU disturbances (applied on top of vehicle baseline; ideal=0).
  double env_accel_noise_extra = 0.0;
  double env_gyro_noise_extra = 0.0;
  double env_imu_dropout_prob = 0.0;
  uint64_t env_seed = 0;
  std::array<double, 6> env_scale_error{{1, 1, 1, 1, 1, 1}};
  std::array<double, 6> env_bias_walk{{0, 0, 0, 0, 0, 0}};

  // Dynamic pedestrians and their optional waypoint motion paths (freecam).
  std::vector<PedestrianRef> pedestrians;
  std::vector<MotionPath> motions;
};

inline std::string scene_path_from_args(int argc, char** argv) {
  if (argc > 1 && argv[1] && argv[1][0]) {
    std::string dir(argv[1]);
    while (dir.size() > 1 && dir.back() == '/') dir.pop_back();
    return dir + "/scene.txt";
  }
  const char* env = std::getenv("FOGSIM_SCENE");
  if (env && env[0]) return std::string(env);
  return "scene.txt";
}

inline std::string trim_line(const std::string& s) {
  size_t a = 0, b = s.size();
  while (a < b && (s[a] == ' ' || s[a] == '\t' || s[a] == '\r' || s[a] == '\n')) ++a;
  while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t' || s[b - 1] == '\r' || s[b - 1] == '\n')) --b;
  return s.substr(a, b - a);
}

inline std::vector<std::string> split_ws(const std::string& s) {
  std::vector<std::string> out;
  std::istringstream is(s);
  std::string tok;
  while (is >> tok) out.push_back(tok);
  return out;
}

inline double tok_d(const std::vector<std::string>& toks, size_t i) {
  if (i >= toks.size()) throw std::runtime_error("scene.txt: missing number");
  return std::stod(toks[i]);
}
inline int tok_i(const std::vector<std::string>& toks, size_t i) {
  if (i >= toks.size()) throw std::runtime_error("scene.txt: missing int");
  return std::stoi(toks[i]);
}
inline uint64_t tok_u64(const std::vector<std::string>& toks, size_t i) {
  if (i >= toks.size()) throw std::runtime_error("scene.txt: missing uint");
  return std::stoull(toks[i]);
}

inline void parse_kv_doubles(const std::vector<std::string>& toks, size_t start,
                             const std::string& key, double& out) {
  for (size_t i = start; i + 1 < toks.size(); i += 2) {
    if (toks[i] == key) {
      out = std::stod(toks[i + 1]);
      return;
    }
  }
}

inline SceneConfig parse_scene(const std::string& path) {
  std::ifstream in(path);
  if (!in) throw std::runtime_error("cannot open scene.txt: " + path);
  SceneConfig cfg;
  bool seen_state = false;
  std::string raw;
  while (std::getline(in, raw)) {
    size_t hash = raw.find('#');
    if (hash != std::string::npos) raw.resize(hash);
    std::string line = trim_line(raw);
    if (line.empty()) continue;
    std::string normalized = line;
    for (char& c : normalized) {
      if (c == '|') c = ' ';
    }
    auto t = split_ws(normalized);
    if (t.empty()) continue;
    const std::string& key = t[0];
    if (key == "state_path") {
      if (t.size() < 2) throw std::runtime_error("scene.txt: bad state_path");
      cfg.state_path = t[1];
      seen_state = true;
    } else if (key == "start") {
      cfg.start_x = tok_d(t, 1);
      cfg.start_y = tok_d(t, 2);
      cfg.start_yaw = tok_d(t, 3);
    } else if (key == "size") {
      cfg.width_m = tok_d(t, 1);
      cfg.height_m = tok_d(t, 2);
    } else if (key == "servo_calib") {
      int n = tok_i(t, 1);
      cfg.servo_calib.clear();
      for (int i = 0; i < n; ++i) {
        cfg.servo_calib.emplace_back(tok_d(t, 2 + 2 * i), tok_d(t, 3 + 2 * i));
      }
    } else if (key == "servo") {
      parse_kv_doubles(t, 1, "tau", cfg.servo_tau);
      parse_kv_doubles(t, 1, "max_rate", cfg.servo_max_rate_deg_s);
      parse_kv_doubles(t, 1, "deadband", cfg.servo_deadband_deg);
      parse_kv_doubles(t, 1, "latency", cfg.servo_latency_s);
      parse_kv_doubles(t, 1, "refresh", cfg.servo_refresh_hz);
      parse_kv_doubles(t, 1, "load", cfg.servo_load_rate_drop);
    } else if (key == "motor") {
      parse_kv_doubles(t, 1, "tau", cfg.motor_tau);
      parse_kv_doubles(t, 1, "max_accel", cfg.motor_max_accel_mps2);
      parse_kv_doubles(t, 1, "max_speed", cfg.motor_max_speed_mps);
      parse_kv_doubles(t, 1, "wheel_radius", cfg.wheel_radius_m);
      parse_kv_doubles(t, 1, "wheel_width", cfg.wheel_width_m);
      parse_kv_doubles(t, 1, "steering_limit", cfg.steering_limit_rad);
      parse_kv_doubles(t, 1, "wheelbase", cfg.wheelbase_m);
      parse_kv_doubles(t, 1, "track", cfg.track_width_m);
    } else if (key == "camera") {
      cfg.camera_w = tok_i(t, 1);
      cfg.camera_h = tok_i(t, 2);
      cfg.camera_fov_deg = tok_d(t, 3);
      cfg.camera_sample_steps = tok_i(t, 4);
    } else if (key == "camera_mount") {
      cfg.camera_mount_x = tok_d(t, 1);
      cfg.camera_mount_y = tok_d(t, 2);
      cfg.camera_mount_z = tok_d(t, 3);
      cfg.camera_mount_pitch_deg = tok_d(t, 4);
    } else if (key == "freecam") {
      cfg.freecam_w = tok_i(t, 1);
      cfg.freecam_h = tok_i(t, 2);
      cfg.freecam_sample_steps = tok_i(t, 3);
    } else if (key == "imu_noise") {
      cfg.accel_noise_sigma = tok_d(t, 1);
      cfg.gyro_noise_sigma = tok_d(t, 2);
      for (size_t i = 0; i < 6; ++i) cfg.imu_bias[i] = tok_d(t, 3 + i);
    } else if (key == "imu_seed") {
      cfg.imu_seed = tok_u64(t, 1);
    } else if (key == "env_imu") {
      size_t i = 1;
      while (i < t.size()) {
        const std::string& k = t[i];
        if (k == "extra_accel" && i + 1 < t.size()) {
          cfg.env_accel_noise_extra = tok_d(t, i + 1); i += 2;
        } else if (k == "extra_gyro" && i + 1 < t.size()) {
          cfg.env_gyro_noise_extra = tok_d(t, i + 1); i += 2;
        } else if (k == "dropout" && i + 1 < t.size()) {
          cfg.env_imu_dropout_prob = tok_d(t, i + 1); i += 2;
        } else if (k == "seed" && i + 1 < t.size()) {
          cfg.env_seed = tok_u64(t, i + 1); i += 2;
        } else if (k == "scale" && i + 6 < t.size()) {
          for (int j = 0; j < 6; ++j) cfg.env_scale_error[j] = tok_d(t, i + 1 + j);
          i += 7;
        } else if (k == "walk" && i + 6 < t.size()) {
          for (int j = 0; j < 6; ++j) cfg.env_bias_walk[j] = tok_d(t, i + 1 + j);
          i += 7;
        } else {
          break;
        }
      }
    } else if (key == "pedestrian") {
      PedestrianRef pr;
      if (t.size() >= 3) {
        pr.def_name = t[1];
        pr.id = t[2];
        if (t.size() >= 4) pr.radius = tok_d(t, 3) * 0.5;
        cfg.pedestrians.push_back(pr);
      }
    } else if (key == "motion") {
      // motion <def> <id> <mode> <speed> <n> x0 y0 x1 y1 ...
      if (t.size() >= 6) {
        MotionPath mp;
        mp.def_name = t[1];
        mp.id = t[2];
        mp.mode = t[3];
        mp.speed_mps = tok_d(t, 4);
        int n = tok_i(t, 5);
        if (n >= 2 && t.size() >= static_cast<size_t>(6 + 2 * n)) {
          for (int i = 0; i < n; ++i) {
            mp.waypoints.emplace_back(tok_d(t, 6 + 2 * i), tok_d(t, 7 + 2 * i));
          }
          cfg.motions.push_back(std::move(mp));
        }
      }
    }
    // fogpoly / obstacle lines are consumed by worker postproc, ignored here.
  }
  if (!seen_state) throw std::runtime_error("scene.txt: missing state_path");
  return cfg;
}

}  // namespace fogsim
