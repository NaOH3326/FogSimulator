#include "fogsim_api.h"
#include "../sim_api/sim_api.h"

#include <errno.h>
#include <string.h>

static int legacy_rc(int32_t rc) {
    if (rc == SIM_API_OK) return 0;
    if (rc <= -1001 && rc >= -1010) return (int)rc;
    switch (rc) {
    case SIM_API_ERR_INVALID_PARAM: return -EINVAL;
    case SIM_API_ERR_NULL_PTR: return -EINVAL;
    case SIM_API_ERR_NO_MEMORY: return -ENOMEM;
    case SIM_API_ERR_TIMEOUT: return -ETIMEDOUT;
    case SIM_API_ERR_CONNECT: return -ECONNREFUSED;
    case SIM_API_ERR_BROKEN: return -ECONNRESET;
    case SIM_API_ERR_NOT_CONNECTED: return -EBADF;
    case SIM_API_ERR_BUFFER_SMALL: return -EMSGSIZE;
    case SIM_API_ERR_FRAME: return -EPROTO;
    case SIM_API_ERR_IMU: return -EPROTO;
    default: return -1;
    }
}

int fogsim_dev_connect(fogsim_device *c, const char *host,
                       uint16_t port, const char *token) {
    if (!c || !host || !token) return -EINVAL;
    if (c->sim_ctx) {
        sim_api_close((sim_api_ctx_t*)c->sim_ctx);
        c->sim_ctx = NULL;
    }
    sim_api_ctx_t *ctx = NULL;
    int32_t rc = sim_api_open(host, port, token, 2, &ctx);
    if (rc != SIM_API_OK) {
        c->fd = -1;
        c->broken = 1;
        return legacy_rc(rc);
    }
    c->fd = -1;
    c->broken = 0;
    c->next_proc_seq = 0;
    c->sim_ctx = ctx;
    return 0;
}

int fogsim_connect(fogsim_device *c, const char *host,
                   uint16_t port, const char *token) {
    return fogsim_dev_connect(c, host, port, token);
}

void fogsim_close(fogsim_device *c) {
    if (!c) return;
    if (c->sim_ctx) {
        sim_api_close((sim_api_ctx_t*)c->sim_ctx);
        c->sim_ctx = NULL;
    }
    c->fd = -1;
    c->broken = 1;
}

void fogsim_dev_close(fogsim_device *c) {
    fogsim_close(c);
}

int fogsim_set_servo(fogsim_device *c, float servo_deg) {
    if (!c || !c->sim_ctx) return -EBADF;
    int32_t rc = sim_api_set_servo((sim_api_ctx_t*)c->sim_ctx, servo_deg);
    return legacy_rc(rc);
}

int fogsim_set_motorspeed(fogsim_device *c, float left_mps, float right_mps) {
    if (!c || !c->sim_ctx) return -EBADF;
    int32_t rc = sim_api_set_motorspeed((sim_api_ctx_t*)c->sim_ctx,
                                        left_mps, right_mps);
    return legacy_rc(rc);
}

int fogsim_cam_init(fogsim_device *c, uint16_t width, uint16_t height,
                    uint8_t gray, uint8_t quality, fogsim_cam_config *out) {
    if (!c || !c->sim_ctx) return -EBADF;
    sim_api_cam_config_t cfg;
    memset(&cfg, 0, sizeof(cfg));
    int32_t rc = sim_api_cam_init((sim_api_ctx_t*)c->sim_ctx, width, height,
                                  gray ? 1u : 0u, quality, &cfg);
    if (rc == SIM_API_OK && out) {
        out->width = cfg.width;
        out->height = cfg.height;
        out->mode = cfg.mode;
        out->quality = cfg.quality;
        out->rsv = 0;
    }
    return legacy_rc(rc);
}

int fogsim_get_framebuffer(fogsim_device *c, uint8_t *jpeg, uint32_t cap,
                           fogsim_frame_meta *meta) {
    if (!c || !c->sim_ctx) return -EBADF;
    if (!meta) return -EINVAL;
    sim_api_fb_meta_t m;
    memset(&m, 0, sizeof(m));
    uint32_t out_len = 0;
    int32_t rc = sim_api_get_fb((sim_api_ctx_t*)c->sim_ctx, 0, 0, 0, 0, 0,
                                jpeg, cap, &m, &out_len);
    if (rc == SIM_API_OK) {
        meta->seq = m.seq;
        meta->width = m.width;
        meta->height = m.height;
        meta->format = m.format;
        meta->mode = m.mode;
        meta->quality = m.quality;
        meta->rsv = m.rsv;
        meta->capture_ns = m.capture_ns;
        meta->bytes = m.bytes;
    }
    return legacy_rc(rc);
}

int fogsim_get_imu(fogsim_device *c, fogsim_imu *imu) {
    if (!c || !c->sim_ctx) return -EBADF;
    if (!imu) return -EINVAL;
    sim_api_imu_t sample;
    memset(&sample, 0, sizeof(sample));
    int32_t rc = sim_api_get_imu((sim_api_ctx_t*)c->sim_ctx, &sample);
    if (rc == SIM_API_OK) {
        imu->ax = sample.ax;
        imu->ay = sample.ay;
        imu->az = sample.az;
        imu->gx = sample.gx;
        imu->gy = sample.gy;
        imu->gz = sample.gz;
        imu->ts_ns = sample.ts_ns;
    }
    return legacy_rc(rc);
}

int fogsim_send_processed_ex(fogsim_device *c, uint16_t width, uint16_t height,
                             uint8_t gray, const uint8_t *jpeg, uint32_t len,
                             uint8_t quality, uint32_t seq, uint64_t capture_ns) {
    if (!c || !c->sim_ctx) return -EBADF;
    int32_t rc = sim_api_send_processed((sim_api_ctx_t*)c->sim_ctx,
                                        jpeg, len, width, height,
                                        gray ? 1u : 0u, quality, seq, capture_ns);
    return legacy_rc(rc);
}

int fogsim_send_processed(fogsim_device *c, uint16_t width, uint16_t height,
                          uint8_t gray, const uint8_t *jpeg, uint32_t len) {
    if (!c) return -EINVAL;
    c->next_proc_seq++;
    return fogsim_send_processed_ex(c, width, height, gray, jpeg, len,
                                    80, c->next_proc_seq, 0);
}
