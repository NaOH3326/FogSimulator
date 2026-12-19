// FogSim shared state buffer ABI; Python mirror is core/state.py.
#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <stdexcept>
#include <string>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace fogsim {

constexpr char kMagic[8] = {'F', 'O', 'G', 'S', 'B', 'U', 'F', '2'};
constexpr uint32_t kVersion = 2;
constexpr uint64_t kHeaderSize = 512;
constexpr uint64_t kControlOff = 512;
constexpr uint64_t kControlSize = 256;
constexpr uint64_t kInputOff = 768;
constexpr uint64_t kInputSize = 64;
constexpr uint64_t kCamOff = 832;
constexpr uint64_t kCamSize = 128;
constexpr uint64_t kImuOff = 960;
constexpr uint64_t kImuSize = 128;
constexpr uint64_t kCamCfgOff = 1088;
constexpr uint64_t kCamCfgSize = 128;
constexpr uint64_t kSlotCtrlSize = 64;
constexpr uint64_t kMetaSize = 64;
constexpr uint64_t kFirstSlotOff = 1280;
constexpr uint64_t kAlign = 256;
constexpr uint64_t kFbCapacity = 2u * 1024u * 1024u;
constexpr uint64_t kUserCapacity = 512u * 1024u;

constexpr size_t H_MAGIC = 0;
constexpr size_t H_VERSION = 8;
constexpr size_t H_HEADER_SIZE = 12;
constexpr size_t H_TOTAL_SIZE = 16;
constexpr size_t H_RAW_W = 24;
constexpr size_t H_RAW_H = 28;
constexpr size_t H_PROC_W = 32;
constexpr size_t H_PROC_H = 36;
constexpr size_t H_FREE_W = 40;
constexpr size_t H_FREE_H = 44;
constexpr size_t H_CONTROL_OFF = 56;
constexpr size_t H_INPUT_OFF = 64;
constexpr size_t H_CAM_OFF = 72;
constexpr size_t H_IMU_OFF = 80;
constexpr size_t H_RAW_SLOT_OFF = 88;
constexpr size_t H_RAW_META0 = 96;
constexpr size_t H_RAW_META1 = 104;
constexpr size_t H_RAW_PIX0 = 112;
constexpr size_t H_RAW_PIX1 = 120;
constexpr size_t H_PROC_SLOT_OFF = 128;
constexpr size_t H_PROC_META0 = 136;
constexpr size_t H_PROC_META1 = 144;
constexpr size_t H_PROC_PIX0 = 152;
constexpr size_t H_PROC_PIX1 = 160;
constexpr size_t H_FREE_SLOT_OFF = 168;
constexpr size_t H_FREE_META0 = 176;
constexpr size_t H_FREE_META1 = 184;
constexpr size_t H_FREE_PIX0 = 192;
constexpr size_t H_FREE_PIX1 = 200;
constexpr size_t H_CAMCFG_OFF = 208;
constexpr size_t H_FB_SLOT_OFF = 216;
constexpr size_t H_FB_META0 = 224;
constexpr size_t H_FB_META1 = 232;
constexpr size_t H_FB_PIX0 = 240;
constexpr size_t H_FB_PIX1 = 248;
constexpr size_t H_USER_SLOT_OFF = 256;
constexpr size_t H_USER_META0 = 264;
constexpr size_t H_USER_META1 = 272;
constexpr size_t H_USER_PIX0 = 280;
constexpr size_t H_USER_PIX1 = 288;

constexpr size_t C_RESET_EPOCH = 0;
constexpr size_t C_SIM_STEP_CTR = 8;
constexpr size_t C_SIM_TIME_NS = 16;
constexpr size_t C_HEARTBEAT_NS = 24;
constexpr size_t C_STOP_FLAG = 32;
constexpr size_t C_DESIRED_PAUSED = 40;
constexpr size_t C_SIM_STATE = 41;
constexpr size_t C_CAR_READY = 42;
constexpr size_t C_FREECAM_READY = 43;
constexpr size_t C_WORKER_READY = 44;

constexpr size_t I_SEQ = 0;
constexpr size_t I_SERVO = 8;
constexpr size_t I_LEFT = 12;
constexpr size_t I_RIGHT = 16;
constexpr size_t K_SEQ = 0;
constexpr size_t K_TX = 8;
constexpr size_t K_TY = 16;
constexpr size_t K_TZ = 24;
constexpr size_t K_DIST = 32;
constexpr size_t K_AZ = 40;
constexpr size_t K_EL = 48;
constexpr size_t M_VERSION = 0;
constexpr size_t M_EPOCH = 8;
constexpr size_t M_VALID = 16;
constexpr size_t M_AX = 24;
constexpr size_t M_AY = 28;
constexpr size_t M_AZ = 32;
constexpr size_t M_GX = 36;
constexpr size_t M_GY = 40;
constexpr size_t M_GZ = 44;
constexpr size_t M_TS = 48;
constexpr size_t S_ACTIVE = 0;
constexpr size_t S_VERSION = 8;

constexpr size_t E_EPOCH = 0;
constexpr size_t E_SEQ = 8;
constexpr size_t E_CAPTURE_NS = 16;
constexpr size_t E_WIDTH = 24;
constexpr size_t E_HEIGHT = 28;
constexpr size_t E_FORMAT = 32;
constexpr size_t E_VALID = 36;
constexpr size_t E_POSE_X = 40;
constexpr size_t E_POSE_Y = 44;
constexpr size_t E_POSE_YAW = 48;
constexpr size_t E_BYTES = 52;
constexpr size_t E_MODE = 56;
constexpr size_t E_QUALITY = 57;
constexpr size_t E_RESERVED = 56;

constexpr size_t Q_REQ_VER = 0;
constexpr size_t Q_REQ_SEQ = 8;
constexpr size_t Q_REQ_W = 16;
constexpr size_t Q_REQ_H = 18;
constexpr size_t Q_REQ_MODE = 20;
constexpr size_t Q_REQ_QUALITY = 21;
constexpr size_t Q_REQ_FPS = 22;
constexpr size_t Q_APP_VER = 24;
constexpr size_t Q_APP_SEQ = 32;
constexpr size_t Q_APP_W = 40;
constexpr size_t Q_APP_H = 42;
constexpr size_t Q_APP_MODE = 44;
constexpr size_t Q_APP_QUALITY = 45;
constexpr size_t Q_APP_FPS = 46;

constexpr uint32_t kSimRunning = 0;
constexpr uint32_t kSimPaused = 1;
constexpr uint32_t kFmtRgb888 = 0;
constexpr uint32_t kFmtJpeg = 1;

inline uint64_t align_up(uint64_t x, uint64_t a = kAlign) { return (x + a - 1) / a * a; }

struct Layout {
  uint32_t raw_w = 1280, raw_h = 720;
  uint32_t proc_w = 1280, proc_h = 720;
  uint32_t free_w = 1280, free_h = 720;
  uint64_t total_size = 0;
  uint64_t raw_slot_off = 0;
  uint64_t raw_meta_off[2] = {0, 0};
  uint64_t raw_pixels_off[2] = {0, 0};
  uint64_t proc_slot_off = 0;
  uint64_t proc_meta_off[2] = {0, 0};
  uint64_t proc_pixels_off[2] = {0, 0};
  uint64_t free_slot_off = 0;
  uint64_t free_meta_off[2] = {0, 0};
  uint64_t free_pixels_off[2] = {0, 0};
  uint64_t fb_slot_off = 0;
  uint64_t fb_meta_off[2] = {0, 0};
  uint64_t fb_pixels_off[2] = {0, 0};
  uint64_t user_slot_off = 0;
  uint64_t user_meta_off[2] = {0, 0};
  uint64_t user_pixels_off[2] = {0, 0};
};

inline Layout compute_layout(uint32_t raw_w, uint32_t raw_h, uint32_t proc_w,
                             uint32_t proc_h, uint32_t free_w = 1280, uint32_t free_h = 720) {
  if (!raw_w || !raw_h || !proc_w || !proc_h || !free_w || !free_h)
    throw std::runtime_error("frame dimensions must be positive");
  Layout L;
  L.raw_w = raw_w; L.raw_h = raw_h; L.proc_w = proc_w; L.proc_h = proc_h;
  L.free_w = free_w; L.free_h = free_h;
  uint64_t off = kFirstSlotOff;
  L.raw_slot_off = off; off += kSlotCtrlSize;
  uint64_t raw_bytes = uint64_t(raw_w) * raw_h * 4;
  for (int i = 0; i < 2; ++i) {
    L.raw_meta_off[i] = off; off += kMetaSize; off = align_up(off);
    L.raw_pixels_off[i] = off; off += raw_bytes;
  }
  L.proc_slot_off = off; off += kSlotCtrlSize;
  uint64_t proc_bytes = uint64_t(proc_w) * proc_h * 3;
  for (int i = 0; i < 2; ++i) {
    L.proc_meta_off[i] = off; off += kMetaSize; off = align_up(off);
    L.proc_pixels_off[i] = off; off += proc_bytes;
  }
  L.free_slot_off = off; off += kSlotCtrlSize;
  uint64_t free_bytes = uint64_t(free_w) * free_h * 3;
  for (int i = 0; i < 2; ++i) {
    L.free_meta_off[i] = off; off += kMetaSize; off = align_up(off);
    L.free_pixels_off[i] = off; off += free_bytes;
  }
  L.fb_slot_off = off; off += kSlotCtrlSize;
  for (int i = 0; i < 2; ++i) {
    L.fb_meta_off[i] = off; off += kMetaSize; off = align_up(off);
    L.fb_pixels_off[i] = off; off += kFbCapacity;
  }
  L.user_slot_off = off; off += kSlotCtrlSize;
  for (int i = 0; i < 2; ++i) {
    L.user_meta_off[i] = off; off += kMetaSize; off = align_up(off);
    L.user_pixels_off[i] = off; off += kUserCapacity;
  }
  L.total_size = align_up(off);
  return L;
}

#pragma pack(push, 1)
struct FrameMeta {
  uint64_t epoch;
  uint64_t seq;
  uint64_t capture_ns;
  uint32_t width;
  uint32_t height;
  uint32_t format;
  uint32_t valid;
  float pose_x;
  float pose_y;
  float pose_yaw;
  uint32_t bytes;
  uint8_t mode;
  uint8_t quality;
  uint8_t reserved[6];
};
#pragma pack(pop)

static_assert(sizeof(FrameMeta) == 64, "FrameMeta must be 64 bytes");
static_assert(offsetof(FrameMeta, epoch) == E_EPOCH, "meta offset");
static_assert(offsetof(FrameMeta, seq) == E_SEQ, "meta offset");
static_assert(offsetof(FrameMeta, capture_ns) == E_CAPTURE_NS, "meta offset");
static_assert(offsetof(FrameMeta, width) == E_WIDTH, "meta offset");
static_assert(offsetof(FrameMeta, height) == E_HEIGHT, "meta offset");
static_assert(offsetof(FrameMeta, format) == E_FORMAT, "meta offset");
static_assert(offsetof(FrameMeta, valid) == E_VALID, "meta offset");
static_assert(offsetof(FrameMeta, pose_x) == E_POSE_X, "meta offset");
static_assert(offsetof(FrameMeta, pose_y) == E_POSE_Y, "meta offset");
static_assert(offsetof(FrameMeta, pose_yaw) == E_POSE_YAW, "meta offset");
static_assert(offsetof(FrameMeta, bytes) == E_BYTES, "meta offset");
static_assert(offsetof(FrameMeta, mode) == E_MODE, "meta offset");
static_assert(offsetof(FrameMeta, quality) == E_QUALITY, "meta offset");

struct Frame {
  FrameMeta meta;
  std::vector<uint8_t> pixels;
};

struct InputState {
  uint64_t seq = 0;
  float servo_deg = 0.0f;
  float left_mps = 0.0f;
  float right_mps = 0.0f;
};

struct CamState {
  uint64_t seq = 0;
  double target_x = 0.0, target_y = 0.0, target_z = 0.0;
  double distance = 5.0, azimuth = 0.7853981633974483, elevation = 0.6108652381980153;
};

struct ImuSample {
  uint64_t epoch = 0;
  uint32_t valid = 0;
  float ax = 0, ay = 0, az = 0;
  float gx = 0, gy = 0, gz = 0;
  uint64_t ts_ns = 0;
};

template <typename T>
inline T load_acq(const void* p) {
  return __atomic_load_n(reinterpret_cast<const T*>(p), __ATOMIC_ACQUIRE);
}
template <typename T>
inline void store_rel(void* p, T v) {
  __atomic_store_n(reinterpret_cast<T*>(p), v, __ATOMIC_RELEASE);
}

class StateBuffer {
 public:
  enum SlotKind { kRaw = 0, kProcessed = 1, kFree = 2, kFb = 3, kUser = 4 };

  struct CamConfig {
    uint64_t req_seq = 0;
    uint16_t width = 0;
    uint16_t height = 0;
    uint8_t mode = 0;
    uint8_t quality = 80;
    uint16_t fps = 0;
    uint64_t applied_seq = 0;
    uint16_t applied_width = 0;
    uint16_t applied_height = 0;
    uint8_t applied_mode = 0;
    uint8_t applied_quality = 80;
    uint16_t applied_fps = 0;
  };

  StateBuffer() = default;
  StateBuffer(const StateBuffer&) = delete;
  StateBuffer& operator=(const StateBuffer&) = delete;
  StateBuffer(StateBuffer&& o) noexcept { move_from(o); }
  StateBuffer& operator=(StateBuffer&& o) noexcept {
    if (this != &o) { close(); move_from(o); }
    return *this;
  }
  ~StateBuffer() { close(); }

  static StateBuffer open(const std::string& path);
  static StateBuffer create(const std::string& path, uint32_t raw_w = 1280,
                            uint32_t raw_h = 720, uint32_t proc_w = 0,
                            uint32_t proc_h = 0, uint32_t free_w = 1280,
                            uint32_t free_h = 720);

  const Layout& layout() const { return layout_; }
  bool valid() const { return base_ != nullptr; }

  uint64_t reset_epoch() const { return load_u64(kControlOff + C_RESET_EPOCH); }
  void set_reset_epoch(uint64_t v) { store_u64(kControlOff + C_RESET_EPOCH, v); }
  uint64_t bump_reset_epoch() {
    uint64_t v = reset_epoch() + 1;
    store_u64(kControlOff + C_RESET_EPOCH, v);
    return v;
  }
  uint8_t desired_paused() const { return load_u8(kControlOff + C_DESIRED_PAUSED); }
  void set_desired_paused(uint8_t v) { store_u8(kControlOff + C_DESIRED_PAUSED, v); }
  uint8_t sim_state() const { return load_u8(kControlOff + C_SIM_STATE); }
  void set_sim_state(uint8_t v) { store_u8(kControlOff + C_SIM_STATE, v); }
  void set_car_ready(bool v) { store_u8(kControlOff + C_CAR_READY, v ? 1 : 0); }
  void set_freecam_ready(bool v) { store_u8(kControlOff + C_FREECAM_READY, v ? 1 : 0); }
  void set_worker_ready(bool v) { store_u8(kControlOff + C_WORKER_READY, v ? 1 : 0); }
  bool car_ready() const { return load_u8(kControlOff + C_CAR_READY) != 0; }
  bool freecam_ready() const { return load_u8(kControlOff + C_FREECAM_READY) != 0; }
  bool worker_ready() const { return load_u8(kControlOff + C_WORKER_READY) != 0; }
  uint64_t heartbeat() const { return load_u64(kControlOff + C_HEARTBEAT_NS); }
  void set_heartbeat(uint64_t v) { store_u64(kControlOff + C_HEARTBEAT_NS, v); }
  uint64_t stop_flag() const { return load_u64(kControlOff + C_STOP_FLAG); }
  void set_stop_flag(uint64_t v) { store_u64(kControlOff + C_STOP_FLAG, v); }
  void set_sim_counters(uint64_t step_ctr, uint64_t time_ns) {
    store_u64(kControlOff + C_SIM_STEP_CTR, step_ctr);
    store_u64(kControlOff + C_SIM_TIME_NS, time_ns);
  }
  uint64_t sim_step_ctr() const { return load_u64(kControlOff + C_SIM_STEP_CTR); }
  uint64_t sim_time_ns() const { return load_u64(kControlOff + C_SIM_TIME_NS); }

  InputState read_input(int max_retries = 200) const;
  void write_input(float servo_deg, float left_mps, float right_mps) const;
  CamState read_cam(int max_retries = 200) const;
  void write_cam(const CamState& state) const;
  CamConfig read_cam_config() const;
  uint64_t write_cam_config_request(uint16_t width, uint16_t height,
                                    uint8_t mode, uint8_t quality,
                                    uint16_t fps = 0) const;
  void write_cam_config_applied(uint64_t seq, uint16_t width, uint16_t height,
                                uint8_t mode, uint8_t quality,
                                uint16_t fps = 0) const;
  ImuSample read_imu(int max_retries = 200) const;
  void write_imu(uint64_t epoch, uint32_t valid, const float accel[3],
                 const float gyro[3], uint64_t ts_ns) const;
  void invalidate_imu(uint64_t epoch) const;

  Frame read_frame(SlotKind kind, int max_retries = 200) const;
  void write_frame(SlotKind kind, uint64_t epoch, uint64_t seq, uint64_t capture_ns,
                   uint32_t valid, float pose_x = 0.0f, float pose_y = 0.0f,
                   float pose_yaw = 0.0f, const uint8_t* pixels = nullptr,
                   size_t len = 0) const;
  void invalidate_frame(SlotKind kind, uint64_t epoch, uint64_t seq = 0) const;
  uint64_t slot_version(SlotKind kind) const;
  uint32_t slot_active(SlotKind kind) const;

  Frame read_raw(int r = 200) const { return read_frame(kRaw, r); }
  Frame read_processed(int r = 200) const { return read_frame(kProcessed, r); }
  Frame read_free(int r = 200) const { return read_frame(kFree, r); }
  void write_raw(uint64_t epoch, uint64_t seq, uint64_t capture_ns, uint32_t valid,
                 float px, float py, float pyaw, const uint8_t* pixels, size_t len) const {
    write_frame(kRaw, epoch, seq, capture_ns, valid, px, py, pyaw, pixels, len);
  }
  void write_free(uint64_t epoch, uint64_t seq, uint64_t ts_ns, uint32_t valid,
                  const uint8_t* pixels, size_t len) const {
    write_frame(kFree, epoch, seq, ts_ns, valid, 0, 0, 0, pixels, len);
  }
  void write_processed(uint64_t epoch, uint64_t seq, uint64_t capture_ns,
                       uint32_t valid, const uint8_t* pixels, size_t len) const {
    write_frame(kProcessed, epoch, seq, capture_ns, valid, 0, 0, 0, pixels, len);
  }
  Frame read_fb(int r = 200) const { return read_frame(kFb, r); }
  Frame read_user(int r = 200) const { return read_frame(kUser, r); }
  void write_fb_jpeg(uint64_t epoch, uint64_t seq, uint64_t capture_ns,
                     uint32_t valid, uint32_t width, uint32_t height,
                     uint8_t mode, uint8_t quality, const uint8_t* pixels,
                     size_t len) const;
  void write_user_jpeg(uint64_t epoch, uint64_t seq, uint64_t capture_ns,
                       uint32_t valid, uint32_t width, uint32_t height,
                       uint8_t mode, uint8_t quality, const uint8_t* pixels,
                       size_t len) const;
  void write_jpeg_frame(SlotKind kind, uint64_t epoch, uint64_t seq,
                        uint64_t capture_ns, uint32_t valid, uint32_t width,
                        uint32_t height, uint8_t mode, uint8_t quality,
                        const uint8_t* pixels, size_t len) const;

  void close();

 private:
  struct SlotDesc {
    uint64_t ctrl_off = 0;
    uint64_t meta_off[2] = {0, 0};
    uint64_t pix_off[2] = {0, 0};
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t bpp = 0;
    bool jpeg = false;
    size_t capacity = 0;
  };

  void move_from(StateBuffer& o) noexcept {
    fd_ = o.fd_; base_ = o.base_; size_ = o.size_; layout_ = o.layout_;
    for (int i = 0; i < 5; ++i) slots_[i] = o.slots_[i];
    o.fd_ = -1; o.base_ = nullptr; o.size_ = 0;
  }
  void init_slots();
  void write_header();
  const SlotDesc& desc(SlotKind k) const { return slots_[static_cast<int>(k)]; }

  uint8_t* ptr(size_t off) const { return static_cast<uint8_t*>(base_) + off; }
  uint8_t load_u8(size_t off) const { return load_acq<uint8_t>(ptr(off)); }
  uint16_t load_u16(size_t off) const { return load_acq<uint16_t>(ptr(off)); }
  uint32_t load_u32(size_t off) const { return load_acq<uint32_t>(ptr(off)); }
  uint64_t load_u64(size_t off) const { return load_acq<uint64_t>(ptr(off)); }
  float load_f32(size_t off) const {
    uint32_t v = load_u32(off);
    float f;
    std::memcpy(&f, &v, sizeof(f));
    return f;
  }
  double load_f64(size_t off) const {
    uint64_t v = load_u64(off);
    double d;
    std::memcpy(&d, &v, sizeof(d));
    return d;
  }
  void store_u8(size_t off, uint8_t v) const { store_rel<uint8_t>(ptr(off), v); }
  void store_u16(size_t off, uint16_t v) const { store_rel<uint16_t>(ptr(off), v); }
  void store_u32(size_t off, uint32_t v) const { store_rel<uint32_t>(ptr(off), v); }
  void store_u64(size_t off, uint64_t v) const { store_rel<uint64_t>(ptr(off), v); }
  void store_f32(size_t off, float f) const {
    uint32_t v;
    std::memcpy(&v, &f, sizeof(v));
    store_u32(off, v);
  }
  void store_f64(size_t off, double d) const {
    uint64_t v;
    std::memcpy(&v, &d, sizeof(v));
    store_u64(off, v);
  }

  int fd_ = -1;
  void* base_ = nullptr;
  size_t size_ = 0;
  Layout layout_{};
  SlotDesc slots_[5]{};

};

inline void put_u32(uint8_t* p, size_t off, uint32_t v) { std::memcpy(p + off, &v, 4); }
inline void put_u64(uint8_t* p, size_t off, uint64_t v) { std::memcpy(p + off, &v, 8); }
inline uint32_t get_u32(const uint8_t* p, size_t off) {
  uint32_t v; std::memcpy(&v, p + off, 4); return v;
}
inline uint64_t get_u64(const uint8_t* p, size_t off) {
  uint64_t v; std::memcpy(&v, p + off, 8); return v;
}

inline void StateBuffer::init_slots() {
  SlotDesc raw;
  raw.ctrl_off = layout_.raw_slot_off;
  for (int i = 0; i < 2; ++i) {
    raw.meta_off[i] = layout_.raw_meta_off[i];
    raw.pix_off[i] = layout_.raw_pixels_off[i];
  }
  raw.width = layout_.raw_w; raw.height = layout_.raw_h; raw.bpp = 4;
  raw.jpeg = false;
  raw.capacity = size_t(layout_.raw_w) * layout_.raw_h * 4;
  slots_[kRaw] = raw;
  SlotDesc proc = raw;
  proc.ctrl_off = layout_.proc_slot_off;
  for (int i = 0; i < 2; ++i) {
    proc.meta_off[i] = layout_.proc_meta_off[i];
    proc.pix_off[i] = layout_.proc_pixels_off[i];
  }
  proc.width = layout_.proc_w; proc.height = layout_.proc_h; proc.bpp = 3;
  proc.capacity = size_t(layout_.proc_w) * layout_.proc_h * 3;
  slots_[kProcessed] = proc;
  SlotDesc fr = proc;
  fr.ctrl_off = layout_.free_slot_off;
  for (int i = 0; i < 2; ++i) {
    fr.meta_off[i] = layout_.free_meta_off[i];
    fr.pix_off[i] = layout_.free_pixels_off[i];
  }
  fr.width = layout_.free_w; fr.height = layout_.free_h; fr.bpp = 3;
  fr.capacity = size_t(layout_.free_w) * layout_.free_h * 3;
  slots_[kFree] = fr;
  SlotDesc fb = fr;
  fb.ctrl_off = layout_.fb_slot_off;
  for (int i = 0; i < 2; ++i) {
    fb.meta_off[i] = layout_.fb_meta_off[i];
    fb.pix_off[i] = layout_.fb_pixels_off[i];
  }
  fb.width = layout_.raw_w; fb.height = layout_.raw_h; fb.bpp = 1;
  fb.jpeg = true; fb.capacity = size_t(kFbCapacity);
  slots_[kFb] = fb;
  SlotDesc user = fb;
  user.ctrl_off = layout_.user_slot_off;
  for (int i = 0; i < 2; ++i) {
    user.meta_off[i] = layout_.user_meta_off[i];
    user.pix_off[i] = layout_.user_pixels_off[i];
  }
  user.width = layout_.raw_w; user.height = layout_.raw_h;
  user.capacity = size_t(kUserCapacity);
  slots_[kUser] = user;
}

inline void StateBuffer::write_header() {
  uint8_t* h = ptr(0);
  std::memset(h, 0, kHeaderSize);
  std::memcpy(h + H_MAGIC, kMagic, 8);
  put_u32(h, H_VERSION, kVersion);
  put_u32(h, H_HEADER_SIZE, uint32_t(kHeaderSize));
  put_u64(h, H_TOTAL_SIZE, layout_.total_size);
  put_u32(h, H_RAW_W, layout_.raw_w);
  put_u32(h, H_RAW_H, layout_.raw_h);
  put_u32(h, H_PROC_W, layout_.proc_w);
  put_u32(h, H_PROC_H, layout_.proc_h);
  put_u32(h, H_FREE_W, layout_.free_w);
  put_u32(h, H_FREE_H, layout_.free_h);
  put_u64(h, H_CONTROL_OFF, kControlOff);
  put_u64(h, H_INPUT_OFF, kInputOff);
  put_u64(h, H_CAM_OFF, kCamOff);
  put_u64(h, H_IMU_OFF, kImuOff);
  put_u64(h, H_CAMCFG_OFF, kCamCfgOff);
  put_u64(h, H_RAW_SLOT_OFF, layout_.raw_slot_off);
  put_u64(h, H_RAW_META0, layout_.raw_meta_off[0]);
  put_u64(h, H_RAW_META1, layout_.raw_meta_off[1]);
  put_u64(h, H_RAW_PIX0, layout_.raw_pixels_off[0]);
  put_u64(h, H_RAW_PIX1, layout_.raw_pixels_off[1]);
  put_u64(h, H_PROC_SLOT_OFF, layout_.proc_slot_off);
  put_u64(h, H_PROC_META0, layout_.proc_meta_off[0]);
  put_u64(h, H_PROC_META1, layout_.proc_meta_off[1]);
  put_u64(h, H_PROC_PIX0, layout_.proc_pixels_off[0]);
  put_u64(h, H_PROC_PIX1, layout_.proc_pixels_off[1]);
  put_u64(h, H_FREE_SLOT_OFF, layout_.free_slot_off);
  put_u64(h, H_FREE_META0, layout_.free_meta_off[0]);
  put_u64(h, H_FREE_META1, layout_.free_meta_off[1]);
  put_u64(h, H_FREE_PIX0, layout_.free_pixels_off[0]);
  put_u64(h, H_FREE_PIX1, layout_.free_pixels_off[1]);
  put_u64(h, H_FB_SLOT_OFF, layout_.fb_slot_off);
  put_u64(h, H_FB_META0, layout_.fb_meta_off[0]);
  put_u64(h, H_FB_META1, layout_.fb_meta_off[1]);
  put_u64(h, H_FB_PIX0, layout_.fb_pixels_off[0]);
  put_u64(h, H_FB_PIX1, layout_.fb_pixels_off[1]);
  put_u64(h, H_USER_SLOT_OFF, layout_.user_slot_off);
  put_u64(h, H_USER_META0, layout_.user_meta_off[0]);
  put_u64(h, H_USER_META1, layout_.user_meta_off[1]);
  put_u64(h, H_USER_PIX0, layout_.user_pixels_off[0]);
  put_u64(h, H_USER_PIX1, layout_.user_pixels_off[1]);
}

inline StateBuffer StateBuffer::open(const std::string& path) {
  int fd = ::open(path.c_str(), O_RDWR);
  if (fd < 0) throw std::runtime_error("cannot open state buffer: " + path);
  struct stat st{};
  if (fstat(fd, &st) != 0 || st.st_size < static_cast<off_t>(kHeaderSize)) {
    ::close(fd);
    throw std::runtime_error("state buffer too small");
  }
  uint8_t head[kHeaderSize];
  ssize_t n = pread(fd, head, kHeaderSize, 0);
  if (n != static_cast<ssize_t>(kHeaderSize) || std::memcmp(head, kMagic, 8) != 0) {
    ::close(fd);
    throw std::runtime_error("bad state buffer magic");
  }
  if (get_u32(head, H_VERSION) != kVersion ||
      get_u32(head, H_HEADER_SIZE) != kHeaderSize) {
    ::close(fd);
    throw std::runtime_error("unsupported state buffer version/header");
  }
  uint32_t rw = get_u32(head, H_RAW_W), rh = get_u32(head, H_RAW_H);
  uint32_t pw = get_u32(head, H_PROC_W), ph = get_u32(head, H_PROC_H);
  uint32_t fw = get_u32(head, H_FREE_W), fh = get_u32(head, H_FREE_H);
  Layout L;
  try {
    L = compute_layout(rw, rh, pw, ph, fw, fh);
  } catch (const std::exception& e) {
    ::close(fd);
    throw std::runtime_error(std::string("bad layout: ") + e.what());
  }
  if (get_u64(head, H_TOTAL_SIZE) != L.total_size ||
      static_cast<uint64_t>(st.st_size) != L.total_size) {
    ::close(fd);
    throw std::runtime_error("state buffer size mismatch");
  }
  auto chk = [&](size_t off, uint64_t val) {
    if (get_u64(head, off) != val) {
      ::close(fd);
      throw std::runtime_error("state buffer offset table mismatch");
    }
  };
  chk(H_CONTROL_OFF, kControlOff); chk(H_INPUT_OFF, kInputOff);
  chk(H_CAM_OFF, kCamOff); chk(H_IMU_OFF, kImuOff); chk(H_CAMCFG_OFF, kCamCfgOff);
  chk(H_RAW_SLOT_OFF, L.raw_slot_off);
  chk(H_RAW_META0, L.raw_meta_off[0]); chk(H_RAW_META1, L.raw_meta_off[1]);
  chk(H_RAW_PIX0, L.raw_pixels_off[0]); chk(H_RAW_PIX1, L.raw_pixels_off[1]);
  chk(H_PROC_SLOT_OFF, L.proc_slot_off);
  chk(H_PROC_META0, L.proc_meta_off[0]); chk(H_PROC_META1, L.proc_meta_off[1]);
  chk(H_PROC_PIX0, L.proc_pixels_off[0]); chk(H_PROC_PIX1, L.proc_pixels_off[1]);
  chk(H_FREE_SLOT_OFF, L.free_slot_off);
  chk(H_FREE_META0, L.free_meta_off[0]); chk(H_FREE_META1, L.free_meta_off[1]);
  chk(H_FREE_PIX0, L.free_pixels_off[0]); chk(H_FREE_PIX1, L.free_pixels_off[1]);
  chk(H_FB_SLOT_OFF, L.fb_slot_off);
  chk(H_FB_META0, L.fb_meta_off[0]); chk(H_FB_META1, L.fb_meta_off[1]);
  chk(H_FB_PIX0, L.fb_pixels_off[0]); chk(H_FB_PIX1, L.fb_pixels_off[1]);
  chk(H_USER_SLOT_OFF, L.user_slot_off);
  chk(H_USER_META0, L.user_meta_off[0]); chk(H_USER_META1, L.user_meta_off[1]);
  chk(H_USER_PIX0, L.user_pixels_off[0]); chk(H_USER_PIX1, L.user_pixels_off[1]);
  void* base = mmap(nullptr, L.total_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
  if (base == MAP_FAILED) {
    ::close(fd);
    throw std::runtime_error("mmap failed");
  }
  StateBuffer b;
  b.fd_ = fd; b.base_ = base; b.size_ = L.total_size; b.layout_ = L;
  b.init_slots();
  return b;
}

inline StateBuffer StateBuffer::create(const std::string& path, uint32_t raw_w,
                                       uint32_t raw_h, uint32_t proc_w,
                                       uint32_t proc_h, uint32_t free_w,
                                       uint32_t free_h) {
  if (!proc_w) proc_w = raw_w;
  if (!proc_h) proc_h = raw_h;
  Layout L = compute_layout(raw_w, raw_h, proc_w, proc_h, free_w, free_h);
  int fd = ::open(path.c_str(), O_RDWR | O_CREAT | O_TRUNC, 0644);
  if (fd < 0) throw std::runtime_error("cannot create state buffer: " + path);
  if (ftruncate(fd, static_cast<off_t>(L.total_size)) != 0) {
    ::close(fd);
    throw std::runtime_error("ftruncate failed");
  }
  void* base = mmap(nullptr, L.total_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
  if (base == MAP_FAILED) {
    ::close(fd);
    throw std::runtime_error("mmap failed");
  }
  StateBuffer b;
  b.fd_ = fd; b.base_ = base; b.size_ = L.total_size; b.layout_ = L;
  b.init_slots();
  b.write_header();
  b.set_sim_state(kSimRunning);
  b.set_desired_paused(0);
  b.set_reset_epoch(0);
  b.set_car_ready(false); b.set_freecam_ready(false); b.set_worker_ready(false);
  b.set_heartbeat(0); b.set_stop_flag(0); b.set_sim_counters(0, 0);
  b.write_input(0.0f, 0.0f, 0.0f);
  CamState cs;
  b.write_cam(cs);
  b.invalidate_frame(kRaw, 0);
  b.invalidate_frame(kProcessed, 0);
  b.invalidate_frame(kFree, 0);
  b.invalidate_frame(kFb, 0);
  b.invalidate_frame(kUser, 0);
  uint16_t dn_w = static_cast<uint16_t>(raw_w - (raw_w & 1u));
  uint16_t dn_h = static_cast<uint16_t>(raw_h - (raw_h & 1u));
  if (dn_w == 0) dn_w = 2;
  if (dn_h == 0) dn_h = 2;
  if (raw_w > 640) {
    dn_w = 640;
    dn_h = static_cast<uint16_t>((uint32_t(raw_h) * 640u + raw_w / 2u) / raw_w);
    dn_h = static_cast<uint16_t>(dn_h - (dn_h & 1u));
    if (dn_h == 0) dn_h = 2;
  }
  b.write_cam_config_request(dn_w, dn_h, 0, 80, 0);
  b.write_cam_config_applied(0, dn_w, dn_h, 0, 80, 0);
  float zero[3] = {0, 0, 0};
  b.write_imu(0, 0, zero, zero, 0);
  return b;
}

inline void StateBuffer::close() {
  if (base_) { munmap(base_, size_); base_ = nullptr; }
  if (fd_ >= 0) { ::close(fd_); fd_ = -1; }
  size_ = 0;
}

inline InputState StateBuffer::read_input(int max_retries) const {
  for (int i = 0; i < max_retries; ++i) {
    uint64_t s1 = load_u64(kInputOff + I_SEQ);
    if (s1 & 1) continue;
    InputState st;
    st.servo_deg = load_f32(kInputOff + I_SERVO);
    st.left_mps = load_f32(kInputOff + I_LEFT);
    st.right_mps = load_f32(kInputOff + I_RIGHT);
    uint64_t s2 = load_u64(kInputOff + I_SEQ);
    if (s1 == s2 && !(s2 & 1)) {
      st.seq = s1;
      return st;
    }
  }
  throw std::runtime_error("input slot kept changing");
}

inline void StateBuffer::write_input(float servo_deg, float left_mps, float right_mps) const {
  uint64_t s = load_u64(kInputOff + I_SEQ);
  if (s & 1) s += 1;
  store_u64(kInputOff + I_SEQ, s + 1);
  store_f32(kInputOff + I_SERVO, servo_deg);
  store_f32(kInputOff + I_LEFT, left_mps);
  store_f32(kInputOff + I_RIGHT, right_mps);
  store_u64(kInputOff + I_SEQ, s + 2);
}

inline uint64_t StateBuffer::write_cam_config_request(uint16_t width, uint16_t height,
                                                      uint8_t mode, uint8_t quality,
                                                      uint16_t fps) const {
  uint64_t seq = load_u64(kCamCfgOff + Q_REQ_SEQ) + 1;
  uint64_t v = load_u64(kCamCfgOff + Q_REQ_VER);
  if (v & 1) v += 1;
  store_u64(kCamCfgOff + Q_REQ_VER, v + 1);
  store_u64(kCamCfgOff + Q_REQ_SEQ, seq);
  store_u16(kCamCfgOff + Q_REQ_W, width);
  store_u16(kCamCfgOff + Q_REQ_H, height);
  store_u8(kCamCfgOff + Q_REQ_MODE, mode);
  store_u8(kCamCfgOff + Q_REQ_QUALITY, quality);
  store_u16(kCamCfgOff + Q_REQ_FPS, fps);
  store_u64(kCamCfgOff + Q_REQ_VER, v + 2);
  return seq;
}

inline void StateBuffer::write_cam_config_applied(uint64_t seq, uint16_t width,
                                                  uint16_t height, uint8_t mode,
                                                  uint8_t quality, uint16_t fps) const {
  uint64_t v = load_u64(kCamCfgOff + Q_APP_VER);
  if (v & 1) v += 1;
  store_u64(kCamCfgOff + Q_APP_VER, v + 1);
  store_u64(kCamCfgOff + Q_APP_SEQ, seq);
  store_u16(kCamCfgOff + Q_APP_W, width);
  store_u16(kCamCfgOff + Q_APP_H, height);
  store_u8(kCamCfgOff + Q_APP_MODE, mode);
  store_u8(kCamCfgOff + Q_APP_QUALITY, quality);
  store_u16(kCamCfgOff + Q_APP_FPS, fps);
  store_u64(kCamCfgOff + Q_APP_VER, v + 2);
}

inline StateBuffer::CamConfig StateBuffer::read_cam_config() const {
  CamConfig cfg;
  for (int i = 0; i < 200; ++i) {
    uint64_t v1 = load_u64(kCamCfgOff + Q_REQ_VER);
    if (v1 & 1) continue;
    cfg.req_seq = load_u64(kCamCfgOff + Q_REQ_SEQ);
    cfg.width = load_u16(kCamCfgOff + Q_REQ_W);
    cfg.height = load_u16(kCamCfgOff + Q_REQ_H);
    cfg.mode = load_u8(kCamCfgOff + Q_REQ_MODE);
    cfg.quality = load_u8(kCamCfgOff + Q_REQ_QUALITY);
    cfg.fps = load_u16(kCamCfgOff + Q_REQ_FPS);
    uint64_t v2 = load_u64(kCamCfgOff + Q_REQ_VER);
    if (v1 == v2 && !(v2 & 1)) break;
  }
  for (int i = 0; i < 200; ++i) {
    uint64_t v1 = load_u64(kCamCfgOff + Q_APP_VER);
    if (v1 & 1) continue;
    cfg.applied_seq = load_u64(kCamCfgOff + Q_APP_SEQ);
    cfg.applied_width = load_u16(kCamCfgOff + Q_APP_W);
    cfg.applied_height = load_u16(kCamCfgOff + Q_APP_H);
    cfg.applied_mode = load_u8(kCamCfgOff + Q_APP_MODE);
    cfg.applied_quality = load_u8(kCamCfgOff + Q_APP_QUALITY);
    cfg.applied_fps = load_u16(kCamCfgOff + Q_APP_FPS);
    uint64_t v2 = load_u64(kCamCfgOff + Q_APP_VER);
    if (v1 == v2 && !(v2 & 1)) break;
  }
  return cfg;
}

inline CamState StateBuffer::read_cam(int max_retries) const {
  for (int i = 0; i < max_retries; ++i) {
    uint64_t s1 = load_u64(kCamOff + K_SEQ);
    if (s1 & 1) continue;
    CamState st;
    st.target_x = load_f64(kCamOff + K_TX);
    st.target_y = load_f64(kCamOff + K_TY);
    st.target_z = load_f64(kCamOff + K_TZ);
    st.distance = load_f64(kCamOff + K_DIST);
    st.azimuth = load_f64(kCamOff + K_AZ);
    st.elevation = load_f64(kCamOff + K_EL);
    uint64_t s2 = load_u64(kCamOff + K_SEQ);
    if (s1 == s2 && !(s2 & 1)) {
      st.seq = s1;
      return st;
    }
  }
  throw std::runtime_error("camera state kept changing");
}

inline void StateBuffer::write_cam(const CamState& st) const {
  uint64_t s = load_u64(kCamOff + K_SEQ);
  if (s & 1) s += 1;
  store_u64(kCamOff + K_SEQ, s + 1);
  store_f64(kCamOff + K_TX, st.target_x);
  store_f64(kCamOff + K_TY, st.target_y);
  store_f64(kCamOff + K_TZ, st.target_z);
  store_f64(kCamOff + K_DIST, st.distance);
  store_f64(kCamOff + K_AZ, st.azimuth);
  store_f64(kCamOff + K_EL, st.elevation);
  store_u64(kCamOff + K_SEQ, s + 2);
}

inline ImuSample StateBuffer::read_imu(int max_retries) const {
  for (int i = 0; i < max_retries; ++i) {
    uint64_t v1 = load_u64(kImuOff + M_VERSION);
    if (v1 & 1) continue;
    ImuSample s;
    s.epoch = load_u64(kImuOff + M_EPOCH);
    s.valid = load_u32(kImuOff + M_VALID);
    s.ax = load_f32(kImuOff + M_AX);
    s.ay = load_f32(kImuOff + M_AY);
    s.az = load_f32(kImuOff + M_AZ);
    s.gx = load_f32(kImuOff + M_GX);
    s.gy = load_f32(kImuOff + M_GY);
    s.gz = load_f32(kImuOff + M_GZ);
    s.ts_ns = load_u64(kImuOff + M_TS);
    uint64_t v2 = load_u64(kImuOff + M_VERSION);
    if (v1 == v2 && !(v2 & 1)) return s;
  }
  throw std::runtime_error("imu slot kept changing");
}

inline void StateBuffer::write_imu(uint64_t epoch, uint32_t valid, const float accel[3],
                                   const float gyro[3], uint64_t ts_ns) const {
  uint64_t v = load_u64(kImuOff + M_VERSION);
  if (v & 1) v += 1;
  store_u64(kImuOff + M_VERSION, v + 1);
  store_u64(kImuOff + M_EPOCH, epoch);
  store_u32(kImuOff + M_VALID, valid);
  store_f32(kImuOff + M_AX, accel[0]);
  store_f32(kImuOff + M_AY, accel[1]);
  store_f32(kImuOff + M_AZ, accel[2]);
  store_f32(kImuOff + M_GX, gyro[0]);
  store_f32(kImuOff + M_GY, gyro[1]);
  store_f32(kImuOff + M_GZ, gyro[2]);
  store_u64(kImuOff + M_TS, ts_ns);
  store_u64(kImuOff + M_VERSION, v + 2);
}

inline void StateBuffer::invalidate_imu(uint64_t epoch) const {
  float zero[3] = {0.0f, 0.0f, 0.0f};
  write_imu(epoch, 0, zero, zero, 0);
}

inline Frame StateBuffer::read_frame(SlotKind kind, int max_retries) const {
  const SlotDesc& d = desc(kind);
  for (int attempt = 0; attempt < max_retries; ++attempt) {
    uint64_t v1 = load_u64(d.ctrl_off + S_VERSION);
    if (v1 & 1) continue;
    uint32_t idx = load_u32(d.ctrl_off + S_ACTIVE) & 1u;
    FrameMeta m{};
    std::memcpy(&m, ptr(d.meta_off[idx]), sizeof(FrameMeta));
    if (m.bytes > d.capacity) continue;
    Frame f;
    f.meta = m;
    if (m.bytes) {
      const uint8_t* start = ptr(d.pix_off[idx]);
      f.pixels.assign(start, start + m.bytes);
    }
    uint64_t v2 = load_u64(d.ctrl_off + S_VERSION);
    if (v1 == v2 && !(v2 & 1)) return f;
  }
  throw std::runtime_error("frame slot kept changing while reading");
}

inline void StateBuffer::write_frame(SlotKind kind, uint64_t epoch, uint64_t seq,
                                     uint64_t capture_ns, uint32_t valid,
                                     float pose_x, float pose_y, float pose_yaw,
                                     const uint8_t* pixels, size_t len) const {
  const SlotDesc& d = desc(kind);
  if (len > d.capacity) throw std::runtime_error("frame pixels exceed slot capacity");
  if (len && !pixels) throw std::runtime_error("null pixel pointer");
  if (valid) {
    if (d.jpeg) {
      if (len == 0) throw std::runtime_error("valid JPEG frame must carry payload");
    } else if (len != d.capacity) {
      throw std::runtime_error("valid frame must carry full payload");
    }
  }
  FrameMeta m{};
  m.epoch = epoch;
  m.seq = seq;
  m.capture_ns = capture_ns;
  m.width = d.width;
  m.height = d.height;
  m.format = d.jpeg ? kFmtJpeg : kFmtRgb888;
  m.valid = valid;
  m.pose_x = pose_x;
  m.pose_y = pose_y;
  m.pose_yaw = pose_yaw;
  m.bytes = static_cast<uint32_t>(len);
  uint64_t v = load_u64(d.ctrl_off + S_VERSION);
  if (v & 1) v += 1;
  store_u64(d.ctrl_off + S_VERSION, v + 1);
  uint32_t active = load_u32(d.ctrl_off + S_ACTIVE) & 1u;
  uint32_t idx = 1u - active;
  std::memcpy(ptr(d.meta_off[idx]), &m, sizeof(FrameMeta));
  if (len) std::memcpy(ptr(d.pix_off[idx]), pixels, len);
  store_u32(d.ctrl_off + S_ACTIVE, idx);
  store_u64(d.ctrl_off + S_VERSION, v + 2);
}

inline void StateBuffer::write_jpeg_frame(SlotKind kind, uint64_t epoch,
                                          uint64_t seq, uint64_t capture_ns,
                                          uint32_t valid, uint32_t width,
                                          uint32_t height, uint8_t mode,
                                          uint8_t quality, const uint8_t* pixels,
                                          size_t len) const {
  const SlotDesc& d = desc(kind);
  if (!d.jpeg) throw std::runtime_error("not a JPEG slot");
  if (width > d.width || height > d.height)
    throw std::runtime_error("frame dimensions exceed JPEG slot maximum");
  if (len > d.capacity) throw std::runtime_error("frame pixels exceed slot capacity");
  if (len && !pixels) throw std::runtime_error("null pixel pointer");
  if (valid && (len == 0 || width == 0 || height == 0))
    throw std::runtime_error("valid JPEG frame must carry payload");
  FrameMeta m{};
  m.epoch = epoch;
  m.seq = seq;
  m.capture_ns = capture_ns;
  m.width = width;
  m.height = height;
  m.format = kFmtJpeg;
  m.valid = valid;
  m.bytes = static_cast<uint32_t>(len);
  m.mode = mode;
  m.quality = quality;
  uint64_t v = load_u64(d.ctrl_off + S_VERSION);
  if (v & 1) v += 1;
  store_u64(d.ctrl_off + S_VERSION, v + 1);
  uint32_t active = load_u32(d.ctrl_off + S_ACTIVE) & 1u;
  uint32_t idx = 1u - active;
  std::memcpy(ptr(d.meta_off[idx]), &m, sizeof(FrameMeta));
  if (len) std::memcpy(ptr(d.pix_off[idx]), pixels, len);
  store_u32(d.ctrl_off + S_ACTIVE, idx);
  store_u64(d.ctrl_off + S_VERSION, v + 2);
}

inline void StateBuffer::write_fb_jpeg(uint64_t epoch, uint64_t seq,
                                       uint64_t capture_ns, uint32_t valid,
                                       uint32_t width, uint32_t height,
                                       uint8_t mode, uint8_t quality,
                                       const uint8_t* pixels, size_t len) const {
  write_jpeg_frame(kFb, epoch, seq, capture_ns, valid, width, height, mode,
                   quality, pixels, len);
}

inline void StateBuffer::write_user_jpeg(uint64_t epoch, uint64_t seq,
                                         uint64_t capture_ns, uint32_t valid,
                                         uint32_t width, uint32_t height,
                                         uint8_t mode, uint8_t quality,
                                         const uint8_t* pixels, size_t len) const {
  write_jpeg_frame(kUser, epoch, seq, capture_ns, valid, width, height, mode,
                   quality, pixels, len);
}

inline void StateBuffer::invalidate_frame(SlotKind kind, uint64_t epoch, uint64_t seq) const {
  write_frame(kind, epoch, seq, 0, 0, 0.0f, 0.0f, 0.0f, nullptr, 0);
}

inline uint64_t StateBuffer::slot_version(SlotKind kind) const {
  return load_u64(desc(kind).ctrl_off + S_VERSION);
}

inline uint32_t StateBuffer::slot_active(SlotKind kind) const {
  return load_u32(desc(kind).ctrl_off + S_ACTIVE) & 1u;
}

}  // namespace fogsim
