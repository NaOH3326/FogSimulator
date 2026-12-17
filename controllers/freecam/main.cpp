// freecam: Supervisor controller for free camera + pause/resume/reset pose.
// Zero network I/O. Sole writer of sim_state. Applies absolute camera desired
// state from state.bin; follows desired_paused level; applies reset_epoch.
#include <webots/camera.h>
#include <webots/robot.h>
#include <webots/supervisor.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <unistd.h>
#include <vector>

#include "../common/frames.hpp"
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

using fogsim::frames::Vec3;
Vec3 sub(const Vec3& a, const Vec3& b) { return Vec3{a.x - b.x, a.y - b.y, a.z - b.z}; }
Vec3 add(const Vec3& a, const Vec3& b) { return Vec3{a.x + b.x, a.y + b.y, a.z + b.z}; }
Vec3 mul(const Vec3& a, double s) { return Vec3{a.x * s, a.y * s, a.z * s}; }
double dot(const Vec3& a, const Vec3& b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
Vec3 cross(const Vec3& a, const Vec3& b) {
  return Vec3{a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
double norm(const Vec3& a) { return std::sqrt(dot(a, a)); }
Vec3 normalized(const Vec3& a) {
  double n = norm(a);
  if (n < 1e-12) return Vec3{1.0, 0.0, 0.0};
  return mul(a, 1.0 / n);
}

// Webots Camera looks along its local +X axis; local +Y is image left and
// local +Z is image up. Build an axis-angle rotation (x, y, z, angle) whose
// columns are [forward, left, up] in the EUN (Y-up) world.
std::array<double, 4> look_at_rotation(const Vec3& eye, const Vec3& target) {
  Vec3 f = normalized(sub(target, eye));
  Vec3 up{0.0, 1.0, 0.0};
  Vec3 left = cross(up, f);
  if (norm(left) < 1e-6) {
    Vec3 alt{1.0, 0.0, 0.0};
    left = cross(alt, f);
    if (norm(left) < 1e-6) left = Vec3{0.0, 0.0, 1.0};
  }
  left = normalized(left);
  Vec3 up_cam = normalized(cross(f, left));
  left = cross(up_cam, f);
  // Rotation matrix columns are [f, left, up_cam].
  const double R00 = f.x, R01 = left.x, R02 = up_cam.x;
  const double R10 = f.y, R11 = left.y, R12 = up_cam.y;
  const double R20 = f.z, R21 = left.z, R22 = up_cam.z;
  double tr = R00 + R11 + R22;
  double c = std::clamp((tr - 1.0) * 0.5, -1.0, 1.0);
  double angle = std::acos(c);
  if (angle < 1e-8) return {0.0, 1.0, 0.0, 0.0};
  double s = 2.0 * std::sin(angle);
  Vec3 axis{(R21 - R12) / s, (R02 - R20) / s, (R10 - R01) / s};
  axis = normalized(axis);
  return {axis.x, axis.y, axis.z, angle};
}

}  // namespace

int main(int argc, char** argv) {
  std::signal(SIGTERM, on_signal);
  std::signal(SIGINT, on_signal);

  fogsim::SceneConfig scene;
  try {
    scene = fogsim::parse_scene(scene_path_from_args(argc, argv));
  } catch (const std::exception& e) {
    std::fprintf(stderr, "[freecam] scene parse error: %s\n", e.what());
    return 1;
  }

  wb_robot_init();
  const int dt_ms = static_cast<int>(wb_robot_get_basic_time_step());
  if (dt_ms <= 0) {
    std::fprintf(stderr, "[freecam] invalid basic time step\n");
    wb_robot_cleanup();
    return 1;
  }

  WbDeviceTag viewcam = wb_robot_get_device("viewcam");
  WbNodeRef self = wb_supervisor_node_get_self();
  WbNodeRef car = wb_supervisor_node_get_from_def("CAR");
  if (!viewcam || !self || !car) {
    std::fprintf(stderr, "[freecam] missing camera/self/CAR node\n");
    wb_robot_cleanup();
    return 1;
  }
  WbFieldRef self_trans = wb_supervisor_node_get_field(self, "translation");
  WbFieldRef self_rot = wb_supervisor_node_get_field(self, "rotation");
  WbFieldRef car_trans = wb_supervisor_node_get_field(car, "translation");
  WbFieldRef car_rot = wb_supervisor_node_get_field(car, "rotation");
  if (!self_trans || !self_rot || !car_trans || !car_rot) {
    std::fprintf(stderr, "[freecam] missing translation/rotation field\n");
    wb_robot_cleanup();
    return 1;
  }

  fogsim::StateBuffer buf;
  try {
    buf = fogsim::StateBuffer::open(scene.state_path);
  } catch (const std::exception& e) {
    std::fprintf(stderr, "[freecam] state buffer open error: %s\n", e.what());
    wb_robot_cleanup();
    return 1;
  }

  const int sample_steps = std::max(1, scene.freecam_sample_steps);
  wb_camera_enable(viewcam, sample_steps * dt_ms);

  const char* mode_env = std::getenv("WEBOTS_MODE");
  const bool fast_mode = mode_env && std::string(mode_env) == "fast";
  const WbSimulationMode resume_mode =
      fast_mode ? WB_SUPERVISOR_SIMULATION_MODE_FAST
                : WB_SUPERVISOR_SIMULATION_MODE_REAL_TIME;

  uint64_t last_epoch = buf.reset_epoch();
  uint64_t free_seq = 0;
  int sample_ctr = 0;
  bool cam_applied = false;
  uint64_t cam_seq = 0;

  const size_t rgb_bytes = static_cast<size_t>(scene.freecam_w) *
                           static_cast<size_t>(scene.freecam_h) * 3;
  std::vector<uint8_t> rgb(rgb_bytes, 0);

  auto reset_car = [&]() {
    const double t[3] = {scene.start_x, 0.0, -scene.start_y};
    const double r[4] = {0.0, 1.0, 0.0, scene.start_yaw};
    wb_supervisor_field_set_sf_vec3f(car_trans, t);
    wb_supervisor_field_set_sf_rotation(car_rot, r);
    wb_supervisor_node_reset_physics(car);
  };

  auto apply_cam = [&]() {
    fogsim::CamState st;
    try {
      st = buf.read_cam();
    } catch (const std::exception&) {
      return;
    }
    if (cam_applied && st.seq == cam_seq) return;
    cam_seq = st.seq;
    cam_applied = true;
    const double el = std::clamp(st.elevation, 5.0 * fogsim::frames::kPi / 180.0,
                                 85.0 * fogsim::frames::kPi / 180.0);
    const double dist = std::clamp(st.distance, 0.3, 50.0);
    const Vec3 target_w =
        fogsim::frames::world2d_to_webots(st.target_x, st.target_y, st.target_z);
    const double ce = std::cos(el);
    const double ox = ce * std::cos(st.azimuth) * dist;
    const double oy = ce * std::sin(st.azimuth) * dist;
    const double oz = std::sin(el) * dist;
    const Vec3 eye_w = add(target_w, fogsim::frames::world2d_to_webots(ox, oy, oz));
    const double eye[3] = {eye_w.x, eye_w.y, eye_w.z};
    const auto rot = look_at_rotation(eye_w, target_w);
    wb_supervisor_field_set_sf_vec3f(self_trans, eye);
    wb_supervisor_field_set_sf_rotation(self_rot, rot.data());
  };

  auto handle_epoch = [&]() {
    const uint64_t e = buf.reset_epoch();
    if (e != last_epoch) {
      last_epoch = e;
      reset_car();
      buf.invalidate_frame(fogsim::StateBuffer::kFree, last_epoch);
      free_seq = 0;
      sample_ctr = 0;
    }
  };

  auto capture_free = [&]() {
    const unsigned char* img = wb_camera_get_image(viewcam);
    if (!img) return;
    const size_t px = static_cast<size_t>(scene.freecam_w) * scene.freecam_h;
    for (size_t i = 0; i < px; ++i) {
      rgb[i * 3 + 0] = img[i * 4 + 2];
      rgb[i * 3 + 1] = img[i * 4 + 1];
      rgb[i * 3 + 2] = img[i * 4 + 0];
    }
    const uint64_t ts_ns =
        static_cast<uint64_t>(std::max(0.0, wb_robot_get_time()) * 1e9 + 0.5);
    buf.write_free(last_epoch, free_seq, ts_ns, 1, rgb.data(), rgb.size());
    ++free_seq;
  };

  reset_car();
  apply_cam();
  buf.set_freecam_ready(true);
  buf.set_sim_state(fogsim::kSimRunning);

  bool in_pause = false;
  int dbg_steps = 0;
  while (!g_stop) {
    if (wb_robot_step(dt_ms) == -1) break;
    handle_epoch();
    apply_cam();
    if (std::getenv("FOGSIM_DEBUG_NODES") && (dbg_steps % 100 == 0)) {
      const char* defs[] = {"CAR", "knuckle_wheel_fl", "knuckle_wheel_fr",
                            "wheel_fl_solid", "wheel_fr_solid", "wheel_rl_solid",
                            "wheel_rr_solid"};
      for (const char* def : defs) {
        WbNodeRef n = wb_supervisor_node_get_from_def(def);
        if (!n) continue;
        const double* p = wb_supervisor_node_get_position(n);
        if (p)
          std::fprintf(stderr, "[freecam] node %s pos=%.4f,%.4f,%.4f\n",
                       def, p[0], p[1], p[2]);
        const double* vel = wb_supervisor_node_get_velocity(n);
        if (vel)
          std::fprintf(stderr,
                       "[freecam] vel %s lin=%.3f,%.3f,%.3f ang=%.3f,%.3f,%.3f\n",
                       def, vel[0], vel[1], vel[2], vel[3], vel[4], vel[5]);
      }
    }
    ++dbg_steps;

    if (!in_pause && buf.desired_paused()) {
      wb_supervisor_simulation_set_mode(WB_SUPERVISOR_SIMULATION_MODE_PAUSE);
      buf.set_sim_state(fogsim::kSimPaused);
      in_pause = true;
      // Pause poll loop: wb_robot_step(0) keeps Supervisor communication alive.
      while (!g_stop) {
        handle_epoch();
        apply_cam();
        if (!buf.desired_paused()) {
          wb_supervisor_simulation_set_mode(resume_mode);
          buf.set_sim_state(fogsim::kSimRunning);
          in_pause = false;
          break;
        }
        const int rc = wb_robot_step(0);
        if (rc == -1) {
          g_stop = 1;
          break;
        }
        usleep(10000);
      }
      continue;
    }

    if (!in_pause) {
      if (sample_ctr == 0) capture_free();
      sample_ctr = (sample_ctr + 1) % sample_steps;
    }
  }

  buf.set_freecam_ready(false);
  wb_robot_cleanup();
  return 0;
}
