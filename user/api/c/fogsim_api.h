#ifndef FOGSIM_API_H
#define FOGSIM_API_H

#include <stddef.h>
#include <stdint.h>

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
    void *sim_ctx;
} fogsim_device;

typedef fogsim_device fogsim_client;

typedef struct {
    uint32_t seq;
    uint16_t width;
    uint16_t height;
    uint8_t format;
    uint8_t mode;
    uint8_t quality;
    uint8_t rsv;
    uint64_t capture_ns;
    uint32_t bytes;
} fogsim_frame_meta;

typedef fogsim_frame_meta fogsim_fb_meta;

typedef struct {
    float ax, ay, az;
    float gx, gy, gz;
    uint64_t ts_ns;
} fogsim_imu;

typedef struct {
    uint16_t width;
    uint16_t height;
    uint8_t mode;
    uint8_t quality;
    uint16_t rsv;
} fogsim_cam_config;

int fogsim_dev_connect(fogsim_device *c, const char *host,
                       uint16_t port, const char *token);
int fogsim_connect(fogsim_device *c, const char *host,
                   uint16_t port, const char *token);
void fogsim_close(fogsim_device *c);
void fogsim_dev_close(fogsim_device *c);
int fogsim_set_servo(fogsim_device *c, float servo_deg);
int fogsim_set_motorspeed(fogsim_device *c, float left_mps, float right_mps);
int fogsim_cam_init(fogsim_device *c, uint16_t width, uint16_t height,
                    uint8_t gray, uint8_t quality, fogsim_cam_config *out);
int fogsim_get_framebuffer(fogsim_device *c, uint8_t *jpeg, uint32_t cap,
                           fogsim_frame_meta *meta);
int fogsim_get_imu(fogsim_device *c, fogsim_imu *imu);
int fogsim_send_processed_ex(fogsim_device *c, uint16_t width, uint16_t height,
                             uint8_t gray, const uint8_t *jpeg, uint32_t len,
                             uint8_t quality, uint32_t seq, uint64_t capture_ns);
int fogsim_send_processed(fogsim_device *c, uint16_t width, uint16_t height,
                          uint8_t gray, const uint8_t *jpeg, uint32_t len);

#ifdef __cplusplus
}
#endif

#endif
