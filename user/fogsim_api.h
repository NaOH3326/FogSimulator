/* FogSim device SDK: single-header C99, POSIX sockets, zero dependencies.
 *
 * Protocol v2 (TCP :31000):
 *   HELLO(proto=2) -> HELLO_OK
 *   GET_FB -> FB frame (24-byte header + JPEG only; real camera image)
 *   CAM_INIT(width,height,gray,quality) -> CAM_INIT_OK / ERROR BAD_CONFIG
 *   PUT_PROC(24-byte header + JPEG) -> no ACK (optional debug return image)
 *   SET_SERVO, SET_MOTORSPEED, GET_IMU -> IMU / ERROR
 */
#ifndef FOGSIM_API_H
#define FOGSIM_API_H

#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif

#include <errno.h>
#include <netdb.h>
#include <netinet/tcp.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/types.h>
#include <unistd.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
  FOGSIM_ERR_BAD_TOKEN = -1001,
  FOGSIM_ERR_BAD_VERSION = -1002,
  FOGSIM_ERR_NOT_READY = -1003,
  FOGSIM_ERR_BUSY = -1004,
  FOGSIM_ERR_NO_FRAME = -1005,
  FOGSIM_ERR_BAD_LEN = -1006,
  FOGSIM_ERR_BAD_STATE = -1007,
  FOGSIM_ERR_UNKNOWN_TYPE = -1008,
  FOGSIM_ERR_BAD_CONFIG = -1009,
  FOGSIM_ERR_BAD_IMAGE = -1010
};

enum {
  FOGSIM_TYPE_HELLO = 0x00,
  FOGSIM_TYPE_HELLO_OK = 0x00,
  FOGSIM_TYPE_SET_SERVO = 0x01,
  FOGSIM_TYPE_SET_MOTORSPEED = 0x02,
  FOGSIM_TYPE_GET_FB = 0x10,
  FOGSIM_TYPE_GET_IMU = 0x11,
  FOGSIM_TYPE_CAM_INIT = 0x12,
  FOGSIM_TYPE_PUT_PROC = 0x13,
  FOGSIM_TYPE_FB = 0x81,
  FOGSIM_TYPE_IMU = 0x82,
  FOGSIM_TYPE_ERROR = 0x8F,
  FOGSIM_TYPE_CAM_INIT_OK = 0x92
};

#define FOGSIM_PROTO_VERSION 2u
#define FOGSIM_FMT_RGB888 0u
#define FOGSIM_FMT_JPEG 1u
#define FOGSIM_MODE_COLOR 0u
#define FOGSIM_MODE_GRAY 1u

typedef struct fogsim_device {
  int fd;
  int broken;
  uint32_t next_proc_seq;
} fogsim_device;

typedef fogsim_device fogsim_client;

typedef struct {
  uint32_t seq;
  uint16_t width;
  uint16_t height;
  uint8_t format; /* 1 = JPEG */
  uint8_t mode;   /* 0 = color, 1 = grayscale */
  uint8_t quality;
  uint8_t rsv;
  uint64_t capture_ns;
  uint32_t bytes;
} fogsim_frame_meta;

typedef fogsim_frame_meta fogsim_fb_meta;

typedef struct {
  float ax, ay, az; /* m/s^2 (including gravity) */
  float gx, gy, gz; /* rad/s */
  uint64_t ts_ns;
} fogsim_imu;

typedef struct {
  uint16_t width;
  uint16_t height;
  uint8_t mode;
  uint8_t quality;
  uint16_t rsv;
} fogsim_cam_config;

static inline uint16_t fs_u16le(const uint8_t* p) {
  return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}
static inline uint32_t fs_u32le(const uint8_t* p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
         ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static inline uint64_t fs_u64le(const uint8_t* p) {
  return (uint64_t)fs_u32le(p) | ((uint64_t)fs_u32le(p + 4) << 32);
}
static inline void fs_put_u16le(uint8_t* p, uint16_t v) {
  p[0] = (uint8_t)(v & 0xff); p[1] = (uint8_t)((v >> 8) & 0xff);
}
static inline void fs_put_u32le(uint8_t* p, uint32_t v) {
  p[0] = (uint8_t)(v & 0xff); p[1] = (uint8_t)((v >> 8) & 0xff);
  p[2] = (uint8_t)((v >> 16) & 0xff); p[3] = (uint8_t)((v >> 24) & 0xff);
}
static inline void fs_put_u64le(uint8_t* p, uint64_t v) {
  fs_put_u32le(p, (uint32_t)(v & 0xffffffffu));
  fs_put_u32le(p + 4, (uint32_t)(v >> 32));
}
static inline float fs_f32le(const uint8_t* p) {
  uint32_t v = fs_u32le(p);
  float f;
  memcpy(&f, &v, sizeof(f));
  return f;
}
static inline void fs_put_f32le(uint8_t* p, float f) {
  uint32_t v;
  memcpy(&v, &f, sizeof(v));
  fs_put_u32le(p, v);
}

static inline int fs_send_all(int fd, const uint8_t* buf, size_t len) {
  size_t off = 0;
  while (off < len) {
    int flags = 0;
#ifdef MSG_NOSIGNAL
    flags |= MSG_NOSIGNAL;
#endif
    ssize_t n = send(fd, buf + off, len - off, flags);
    if (n < 0) {
      if (errno == EINTR) continue;
      if (errno == EAGAIN || errno == EWOULDBLOCK) return -ETIMEDOUT;
      return -errno;
    }
    off += (size_t)n;
  }
  return 0;
}

static inline int fs_recv_all(int fd, uint8_t* buf, size_t len) {
  size_t off = 0;
  while (off < len) {
    ssize_t n = recv(fd, buf + off, len - off, 0);
    if (n == 0) return -ECONNRESET;
    if (n < 0) {
      if (errno == EINTR) continue;
      if (errno == EAGAIN || errno == EWOULDBLOCK) return -ETIMEDOUT;
      return -errno;
    }
    off += (size_t)n;
  }
  return 0;
}


static inline int fs_send_frame(int fd, uint8_t type, const uint8_t* payload,
                                uint32_t len) {
  uint8_t header[8];
  header[0] = type; header[1] = 0; header[2] = 0; header[3] = 0;
  fs_put_u32le(header + 4, len);
  int rc = fs_send_all(fd, header, 8);
  if (rc != 0) return rc;
  if (len) return fs_send_all(fd, payload, len);
  return 0;
}

static inline int fs_read_frame_header(int fd, uint8_t* type, uint32_t* len) {
  uint8_t h[8];
  int rc = fs_recv_all(fd, h, 8);
  if (rc != 0) return rc;
  *type = h[0];
  *len = fs_u32le(h + 4);
  return 0;
}

static inline int fs_drain(int fd, uint32_t len) {
  uint8_t buf[512];
  while (len > 0) {
    uint32_t chunk = len > sizeof(buf) ? (uint32_t)sizeof(buf) : len;
    int rc = fs_recv_all(fd, buf, chunk);
    if (rc != 0) return rc;
    len -= chunk;
  }
  return 0;
}

static inline int fs_error_code(const char* text, size_t len) {
  const char* names[] = {"BAD_TOKEN", "BAD_VERSION", "NOT_READY", "BUSY",
                         "NO_FRAME", "BAD_LEN", "BAD_STATE", "UNKNOWN_TYPE",
                         "BAD_CONFIG", "BAD_IMAGE"};
  const int codes[] = {FOGSIM_ERR_BAD_TOKEN, FOGSIM_ERR_BAD_VERSION,
                       FOGSIM_ERR_NOT_READY, FOGSIM_ERR_BUSY,
                       FOGSIM_ERR_NO_FRAME, FOGSIM_ERR_BAD_LEN,
                       FOGSIM_ERR_BAD_STATE, FOGSIM_ERR_UNKNOWN_TYPE,
                       FOGSIM_ERR_BAD_CONFIG, FOGSIM_ERR_BAD_IMAGE};
  for (size_t i = 0; i < sizeof(codes) / sizeof(codes[0]); ++i) {
    size_t n = strlen(names[i]);
    if (len >= n && memcmp(text, names[i], n) == 0) return codes[i];
  }
  return -EPROTO;
}

static inline int fs_map_error_payload(const uint8_t* payload, uint32_t len) {
  return fs_error_code((const char*)payload, len);
}

/* Read one whole frame payload. Caller frees *payload when non-NULL. */
static inline int fs_read_frame(int fd, uint8_t* type, uint8_t** payload,
                                uint32_t* payload_len, uint32_t max_payload) {
  uint32_t len = 0;
  int rc = fs_read_frame_header(fd, type, &len);
  if (rc != 0) return rc;
  if (len > max_payload) return -EMSGSIZE;
  uint8_t* data = NULL;
  if (len) {
    data = (uint8_t*)malloc(len);
    if (!data) return -ENOMEM;
    rc = fs_recv_all(fd, data, len);
    if (rc != 0) {
      free(data);
      return rc;
    }
  }
  *payload = data;
  *payload_len = len;
  return 0;
}

static inline void fs_set_timeouts(int fd, int timeout_s) {
  struct timeval tv;
  tv.tv_sec = timeout_s;
  tv.tv_usec = 0;
  setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
  setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
  int one = 1;
  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &one, sizeof(one));
}

static inline int fogsim_dev_connect(fogsim_device* c, const char* host,
                                     uint16_t port, const char* token) {
  if (!c || !host || !token) return -EINVAL;
  c->fd = -1;
  c->broken = 1;
  c->next_proc_seq = 0;
  size_t tok_len = strlen(token);
  if (tok_len < 1 || tok_len > 64) return FOGSIM_ERR_BAD_TOKEN;
  char portstr[16];
  long p = (long)port;
  int pi = 0;
  if (p <= 0 || p > 65535) return -EINVAL;
  do {
    portstr[pi++] = (char)('0' + (p % 10));
    p /= 10;
  } while (p > 0 && pi < (int)sizeof(portstr) - 1);
  for (int i = 0; i < pi / 2; ++i) {
    char tmp = portstr[i];
    portstr[i] = portstr[pi - 1 - i];
    portstr[pi - 1 - i] = tmp;
  }
  portstr[pi] = 0;

  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_STREAM;
  struct addrinfo* res = NULL;
  int gai = getaddrinfo(host, portstr, &hints, &res);
  if (gai != 0 || !res) return -EHOSTUNREACH;
  int fd = -1;
  int last_err = -ECONNREFUSED;
  for (struct addrinfo* ai = res; ai; ai = ai->ai_next) {
    fd = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (fd < 0) {
      last_err = -errno;
      continue;
    }
    if (connect(fd, ai->ai_addr, ai->ai_addrlen) == 0) break;
    last_err = -errno;
    close(fd);
    fd = -1;
  }
  freeaddrinfo(res);
  if (fd < 0) return last_err;
  fs_set_timeouts(fd, 2);
  c->fd = fd;
  c->broken = 0;

  uint8_t hello[2 + 64];
  hello[0] = (uint8_t)FOGSIM_PROTO_VERSION;
  hello[1] = (uint8_t)tok_len;
  memcpy(hello + 2, token, tok_len);
  uint8_t type = 0;
  uint8_t* payload = NULL;
  uint32_t plen = 0;
  int rc = fs_send_frame(fd, FOGSIM_TYPE_HELLO, hello, (uint32_t)(2 + tok_len));
  if (rc != 0) goto fail;
  rc = fs_read_frame(fd, &type, &payload, &plen, 4u * 1024u * 1024u);
  if (rc != 0) goto fail;
  if (type == FOGSIM_TYPE_ERROR) {
    rc = fs_map_error_payload(payload, plen);
    free(payload);
    goto fail;
  }
  if (type != FOGSIM_TYPE_HELLO || plen != 0) {
    rc = -EPROTO;
    free(payload);
    goto fail;
  }
  free(payload);
  return 0;

fail:
  free(payload);
  close(fd);
  c->fd = -1;
  c->broken = 1;
  return rc;
}

static inline int fogsim_connect(fogsim_device* c, const char* host,
                                 uint16_t port, const char* token) {
  return fogsim_dev_connect(c, host, port, token);
}

static inline void fogsim_close(fogsim_device* c) {
  if (!c) return;
  if (c->fd >= 0) {
    close(c->fd);
    c->fd = -1;
  }
  c->broken = 1;
}
static inline void fogsim_dev_close(fogsim_device* c) { fogsim_close(c); }

static inline int fs_client_send(fogsim_device* c, uint8_t type,
                                 const uint8_t* payload, uint32_t len) {
  if (!c || c->fd < 0 || c->broken) return -EBADF;
  int rc = fs_send_frame(c->fd, type, payload, len);
  if (rc != 0) c->broken = 1;
  return rc;
}

static inline int fogsim_set_servo(fogsim_device* c, float servo_deg) {
  uint8_t payload[4];
  fs_put_f32le(payload, servo_deg);
  return fs_client_send(c, FOGSIM_TYPE_SET_SERVO, payload, 4);
}

static inline int fogsim_set_motorspeed(fogsim_device* c, float left_mps,
                                        float right_mps) {
  uint8_t payload[8];
  fs_put_f32le(payload, left_mps);
  fs_put_f32le(payload + 4, right_mps);
  return fs_client_send(c, FOGSIM_TYPE_SET_MOTORSPEED, payload, 8);
}

/* CAM_INIT: width/height even, >=64, aspect must match the camera source. */
static inline int fogsim_cam_init(fogsim_device* c, uint16_t width,
                                  uint16_t height, uint8_t gray,
                                  uint8_t quality, fogsim_cam_config* out) {
  if (!c || c->fd < 0 || c->broken) return -EBADF;
  uint8_t payload[8];
  fs_put_u16le(payload + 0, width);
  fs_put_u16le(payload + 2, height);
  payload[4] = gray ? FOGSIM_MODE_GRAY : FOGSIM_MODE_COLOR;
  payload[5] = quality;
  fs_put_u16le(payload + 6, 0);
  int rc = fs_client_send(c, FOGSIM_TYPE_CAM_INIT, payload, 8);
  if (rc != 0) return rc;
  for (int attempt = 0; attempt < 4; ++attempt) {
    uint8_t type = 0;
    uint8_t* p = NULL;
    uint32_t plen = 0;
    rc = fs_read_frame(c->fd, &type, &p, &plen, 4u * 1024u * 1024u);
    if (rc != 0) {
      c->broken = 1;
      return rc;
    }
    if (type == FOGSIM_TYPE_ERROR) {
      rc = fs_map_error_payload(p, plen);
      free(p);
      return rc;
    }
    if (type != FOGSIM_TYPE_CAM_INIT_OK || plen != 8) {
      free(p);
      continue;
    }
    if (out) {
      out->width = fs_u16le(p + 0);
      out->height = fs_u16le(p + 2);
      out->mode = p[4];
      out->quality = p[5];
      out->rsv = fs_u16le(p + 6);
    }
    free(p);
    return 0;
  }
  return -EPROTO;
}

/* GET_FB: returns JPEG bytes of the real camera image in `jpeg`. */
static inline int fogsim_get_framebuffer(fogsim_device* c, uint8_t* jpeg,
                                         size_t cap, fogsim_frame_meta* meta) {
  if (!c || c->fd < 0 || c->broken) return -EBADF;
  int send_rc = fs_client_send(c, FOGSIM_TYPE_GET_FB, NULL, 0);
  if (send_rc != 0) return send_rc;
  for (int attempt = 0; attempt < 8; ++attempt) {
    uint8_t type = 0;
    uint8_t* payload = NULL;
    uint32_t plen = 0;
    int rc = fs_read_frame(c->fd, &type, &payload, &plen, 4u * 1024u * 1024u);
    if (rc != 0) {
      c->broken = 1;
      return rc;
    }
    if (type == FOGSIM_TYPE_ERROR) {
      rc = fs_map_error_payload(payload, plen);
      free(payload);
      return rc;
    }
    if (type != FOGSIM_TYPE_FB) {
      free(payload);
      continue;
    }
    if (plen < 24) {
      free(payload);
      return -EPROTO;
    }
    fogsim_frame_meta m;
    memset(&m, 0, sizeof(m));
    m.seq = fs_u32le(payload + 0);
    m.width = fs_u16le(payload + 4);
    m.height = fs_u16le(payload + 6);
    m.format = payload[8];
    m.mode = payload[9];
    m.quality = payload[10];
    m.rsv = payload[11];
    m.capture_ns = fs_u64le(payload + 12);
    m.bytes = fs_u32le(payload + 20);
    if (m.format != FOGSIM_FMT_JPEG || plen != 24u + m.bytes || m.bytes == 0) {
      free(payload);
      return -EPROTO;
    }
    if (payload[24] != 0xFF || payload[25] != 0xD8 ||
        payload[24 + m.bytes - 2] != 0xFF || payload[24 + m.bytes - 1] != 0xD9) {
      free(payload);
      return -EPROTO;
    }
    if (m.bytes > cap || (!jpeg && m.bytes)) {
      free(payload);
      return -EMSGSIZE;
    }
    memcpy(jpeg, payload + 24, m.bytes);
    if (meta) *meta = m;
    free(payload);
    return 0;
  }
  return -EPROTO;
}



static inline int fogsim_get_imu(fogsim_device* c, fogsim_imu* imu) {
  if (!c || c->fd < 0 || c->broken || !imu) return -EBADF;
  int send_rc = fs_client_send(c, FOGSIM_TYPE_GET_IMU, NULL, 0);
  if (send_rc != 0) return send_rc;
  for (int attempt = 0; attempt < 5; ++attempt) {
    uint8_t type = 0;
    uint8_t* payload = NULL;
    uint32_t plen = 0;
    int rc = fs_read_frame(c->fd, &type, &payload, &plen, 4u * 1024u * 1024u);
    if (rc != 0) {
      c->broken = 1;
      return rc;
    }
    if (type == FOGSIM_TYPE_ERROR) {
      rc = fs_map_error_payload(payload, plen);
      free(payload);
      return rc;
    }
    if (type != FOGSIM_TYPE_IMU || plen != 32) {
      free(payload);
      continue;
    }
    imu->ax = fs_f32le(payload + 0);
    imu->ay = fs_f32le(payload + 4);
    imu->az = fs_f32le(payload + 8);
    imu->gx = fs_f32le(payload + 12);
    imu->gy = fs_f32le(payload + 16);
    imu->gz = fs_f32le(payload + 20);
    imu->ts_ns = fs_u64le(payload + 24);
    free(payload);
    return 0;
  }
  return -EPROTO;
}

/* Optional debug return channel: push a processed JPEG (no ACK). */
static inline int fogsim_send_processed_ex(fogsim_device* c, uint16_t width,
                                           uint16_t height, uint8_t gray,
                                           const uint8_t* jpeg, uint32_t len,
                                           uint8_t quality, uint32_t seq,
                                           uint64_t capture_ns) {
  if (!c || c->fd < 0 || c->broken) return -EBADF;
  if (!jpeg || len == 0) return -EINVAL;
  uint8_t hdr[24];
  fs_put_u32le(hdr + 0, seq);
  fs_put_u16le(hdr + 4, width);
  fs_put_u16le(hdr + 6, height);
  hdr[8] = FOGSIM_FMT_JPEG;
  hdr[9] = gray ? FOGSIM_MODE_GRAY : FOGSIM_MODE_COLOR;
  hdr[10] = quality;
  hdr[11] = 0;
  fs_put_u64le(hdr + 12, capture_ns);
  fs_put_u32le(hdr + 20, len);
  uint8_t header[8];
  header[0] = FOGSIM_TYPE_PUT_PROC; header[1] = 0; header[2] = 0; header[3] = 0;
  fs_put_u32le(header + 4, (uint32_t)(24u + len));
  int rc = fs_send_all(c->fd, header, 8);
  if (rc == 0) rc = fs_send_all(c->fd, hdr, 24);
  if (rc == 0) rc = fs_send_all(c->fd, jpeg, len);
  if (rc != 0) c->broken = 1;
  return rc;
}

static inline int fogsim_send_processed(fogsim_device* c, uint16_t width,
                                        uint16_t height, uint8_t gray,
                                        const uint8_t* jpeg, uint32_t len) {
  if (!c) return -EINVAL;
  c->next_proc_seq++;
  return fogsim_send_processed_ex(c, width, height, gray, jpeg, len,
                                  80, c->next_proc_seq, 0);
}

#ifdef __cplusplus
}
#endif

#endif /* FOGSIM_API_H */
