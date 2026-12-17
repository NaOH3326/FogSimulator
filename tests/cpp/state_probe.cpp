#include "state_buffer.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

using namespace fogsim;

static void print_layout(const Layout& L) {
  std::printf("total_size=%llu\n", (unsigned long long)L.total_size);
  std::printf("raw_slot_off=%llu\n", (unsigned long long)L.raw_slot_off);
  std::printf("raw_meta0=%llu\n", (unsigned long long)L.raw_meta_off[0]);
  std::printf("raw_meta1=%llu\n", (unsigned long long)L.raw_meta_off[1]);
  std::printf("raw_pix0=%llu\n", (unsigned long long)L.raw_pixels_off[0]);
  std::printf("raw_pix1=%llu\n", (unsigned long long)L.raw_pixels_off[1]);
  std::printf("proc_slot_off=%llu\n", (unsigned long long)L.proc_slot_off);
  std::printf("proc_meta0=%llu\n", (unsigned long long)L.proc_meta_off[0]);
  std::printf("proc_meta1=%llu\n", (unsigned long long)L.proc_meta_off[1]);
  std::printf("proc_pix0=%llu\n", (unsigned long long)L.proc_pixels_off[0]);
  std::printf("proc_pix1=%llu\n", (unsigned long long)L.proc_pixels_off[1]);
  std::printf("free_slot_off=%llu\n", (unsigned long long)L.free_slot_off);
  std::printf("free_meta0=%llu\n", (unsigned long long)L.free_meta_off[0]);
  std::printf("free_meta1=%llu\n", (unsigned long long)L.free_meta_off[1]);
  std::printf("free_pix0=%llu\n", (unsigned long long)L.free_pixels_off[0]);
  std::printf("free_pix1=%llu\n", (unsigned long long)L.free_pixels_off[1]);
  std::printf("fb_slot_off=%llu\n", (unsigned long long)L.fb_slot_off);
  std::printf("fb_meta0=%llu\n", (unsigned long long)L.fb_meta_off[0]);
  std::printf("fb_meta1=%llu\n", (unsigned long long)L.fb_meta_off[1]);
  std::printf("fb_pix0=%llu\n", (unsigned long long)L.fb_pixels_off[0]);
  std::printf("fb_pix1=%llu\n", (unsigned long long)L.fb_pixels_off[1]);
  std::printf("user_slot_off=%llu\n", (unsigned long long)L.user_slot_off);
  std::printf("user_meta0=%llu\n", (unsigned long long)L.user_meta_off[0]);
  std::printf("user_meta1=%llu\n", (unsigned long long)L.user_meta_off[1]);
  std::printf("user_pix0=%llu\n", (unsigned long long)L.user_pixels_off[0]);
  std::printf("user_pix1=%llu\n", (unsigned long long)L.user_pixels_off[1]);
}

int main(int argc, char** argv) {
  if (argc < 2) return 2;
  std::string cmd = argv[1];
  if (cmd == "layout" && argc >= 6) {
    uint32_t rw = std::atoi(argv[2]), rh = std::atoi(argv[3]);
    uint32_t fw = std::atoi(argv[4]), fh = std::atoi(argv[5]);
    print_layout(compute_layout(rw, rh, rw, rh, fw, fh));
    return 0;
  }
  if (cmd == "create" && argc >= 7) {
    std::string path = argv[2];
    uint32_t rw = std::atoi(argv[3]), rh = std::atoi(argv[4]);
    uint32_t fw = std::atoi(argv[5]), fh = std::atoi(argv[6]);
    try {
      StateBuffer b = StateBuffer::create(path, rw, rh, rw, rh, fw, fh);
      b.write_input(1.5f, 0.25f, -0.5f);
      CamState cs;
      cs.target_x = 1.0; cs.target_y = 2.0; cs.target_z = 0.0;
      cs.distance = 4.0; cs.azimuth = 0.5; cs.elevation = 0.6;
      b.write_cam(cs);
      float acc[3] = {0.0f, 0.0f, 9.81f};
      float gyr[3] = {0.0f, 0.0f, 0.1f};
      b.write_imu(0, 1, acc, gyr, 123456789ULL);
      std::vector<uint8_t> raw(size_t(rw) * rh * 4);
      for (size_t i = 0; i < raw.size(); ++i) raw[i] = uint8_t(i & 255);
      b.write_raw(2, 7, 42, 1, 1.0f, 2.0f, 0.5f, raw.data(), raw.size());
      b.write_processed(2, 0, 0, 0, nullptr, 0);
      std::vector<uint8_t> rgb(size_t(fw) * fh * 3, 9);
      b.write_free(2, 3, 99, 1, rgb.data(), rgb.size());
      b.set_sim_counters(5, 50000000ULL);
      b.set_heartbeat(1234567890123ULL);
      b.set_desired_paused(1);
      b.set_sim_state(1);
      b.set_worker_ready(true);
      std::printf("created path=%s total=%llu\n", path.c_str(),
                  (unsigned long long)b.layout().total_size);
    } catch (const std::exception& e) {
      std::fprintf(stderr, "create failed: %s\n", e.what());
      return 1;
    }
    return 0;
  }
  if (cmd == "inspect" && argc >= 3) {
    try {
      StateBuffer b = StateBuffer::open(argv[2]);
      auto in = b.read_input();
      auto cam = b.read_cam();
      auto imu = b.read_imu();
      auto raw = b.read_raw();
      auto fr = b.read_free();
      auto pr = b.read_processed();
      std::printf("input=%.3f,%.3f,%.3f\n", in.servo_deg, in.left_mps, in.right_mps);
      std::printf("cam=%.3f,%.3f,%.3f,%.3f,%.3f,%.3f\n", cam.target_x, cam.target_y,
                  cam.target_z, cam.distance, cam.azimuth, cam.elevation);
      std::printf("imu=%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%llu,%u\n", imu.ax, imu.ay, imu.az,
                  imu.gx, imu.gy, imu.gz, (unsigned long long)imu.ts_ns, imu.valid);
      std::printf("raw=%llu,%llu,%llu,%u,%.3f,%.3f,%.3f,%u,%u,%u\n",
                  (unsigned long long)raw.meta.epoch, (unsigned long long)raw.meta.seq,
                  (unsigned long long)raw.meta.capture_ns, raw.meta.valid,
                  raw.meta.pose_x, raw.meta.pose_y, raw.meta.pose_yaw,
                  raw.meta.width, raw.meta.height, raw.meta.bytes);
      std::printf("free=%llu,%llu,%u,%u\n", (unsigned long long)fr.meta.epoch,
                  (unsigned long long)fr.meta.seq, fr.meta.valid, fr.meta.bytes);
      std::printf("proc_valid=%u\n", pr.meta.valid);
      std::printf("ctrl=%d,%d,%llu,%llu,%llu\n", b.desired_paused(), b.sim_state(),
                  (unsigned long long)b.heartbeat(), (unsigned long long)b.sim_step_ctr(),
                  (unsigned long long)b.sim_time_ns());
    } catch (const std::exception& e) {
      std::fprintf(stderr, "inspect failed: %s\n", e.what());
      return 1;
    }
    return 0;
  }
  return 2;
}
