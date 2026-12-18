#ifndef SIM_API_H
#define SIM_API_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct sim_api_ctx sim_api_ctx_t;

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
} sim_api_fb_meta_t;

typedef struct {
    float ax;
    float ay;
    float az;
    float gx;
    float gy;
    float gz;
    uint64_t ts_ns;
} sim_api_imu_t;

typedef struct {
    uint16_t width;
    uint16_t height;
    uint8_t mode;
    uint8_t quality;
} sim_api_cam_config_t;

typedef struct {
    uint32_t seq;          /* camera frame sequence associated with pose */
    uint32_t step_ctr;     /* simulation basic step counter */
    uint64_t sim_time_ns;  /* current simulation time */
    uint64_t capture_ns;   /* capture time of the pose frame */
    float pose_x;          /* ground-truth/contract world pose, meters */
    float pose_y;
    float pose_yaw;        /* radians, positive left */
    uint32_t reserved;
} sim_api_telemetry_t;

enum {
    SIM_API_OK = 0,
    SIM_API_ERR_BAD_TOKEN = -1001,
    SIM_API_ERR_BAD_VERSION = -1002,
    SIM_API_ERR_NOT_READY = -1003,
    SIM_API_ERR_BUSY = -1004,
    SIM_API_ERR_NO_FRAME = -1005,
    SIM_API_ERR_BAD_LEN = -1006,
    SIM_API_ERR_BAD_STATE = -1007,
    SIM_API_ERR_UNKNOWN_TYPE = -1008,
    SIM_API_ERR_BAD_CONFIG = -1009,
    SIM_API_ERR_BAD_IMAGE = -1010,
    SIM_API_ERR_INVALID_PARAM = -2001,
    SIM_API_ERR_NULL_PTR = -2002,
    SIM_API_ERR_NO_MEMORY = -2003,
    SIM_API_ERR_TIMEOUT = -2004,
    SIM_API_ERR_IO = -2005,
    SIM_API_ERR_CONNECT = -2006,
    SIM_API_ERR_BROKEN = -2007,
    SIM_API_ERR_BUFFER_SMALL = -2008,
    SIM_API_ERR_NOT_CONNECTED = -2009,
    SIM_API_ERR_FRAME = -2010,
    SIM_API_ERR_IMU = -2011
};

int32_t sim_api_open(const char* socket_path, const char* session,
                     int32_t timeout_s, sim_api_ctx_t** out_ctx);
int32_t sim_api_close(sim_api_ctx_t* ctx);
int32_t sim_api_set_motorspeed(sim_api_ctx_t* ctx, float left_mps, float right_mps);
int32_t sim_api_set_servo(sim_api_ctx_t* ctx, float servo_deg);
int32_t sim_api_cam_init(sim_api_ctx_t* ctx, uint16_t width, uint16_t height,
                         uint8_t mode, uint8_t quality,
                         sim_api_cam_config_t* out_cfg);
int32_t sim_api_get_fb(sim_api_ctx_t* ctx, int32_t use_cam_cfg,
                       uint16_t width, uint16_t height, uint8_t mode, uint8_t quality,
                       uint8_t* buf, uint32_t cap,
                       sim_api_fb_meta_t* meta, uint32_t* out_len);
int32_t sim_api_get_imu(sim_api_ctx_t* ctx, sim_api_imu_t* imu);
int32_t sim_api_get_telemetry(sim_api_ctx_t* ctx, sim_api_telemetry_t* telemetry);
int32_t sim_api_send_processed(sim_api_ctx_t* ctx,
                               const uint8_t* jpeg, uint32_t len,
                               uint16_t width, uint16_t height,
                               uint8_t mode, uint8_t quality,
                               uint32_t seq, uint64_t capture_ns);

#ifdef __cplusplus
}
#endif

#endif
