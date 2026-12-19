#define _POSIX_C_SOURCE 200809L
#ifndef C_API_BACKEND_SIM
#define C_API_BACKEND_SIM 1
#endif
#include "../c_api.h"
#include "../../sim_api/sim_api.h"

#include <stdlib.h>
#include <string.h>
#include <time.h>

static uint64_t now_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static err_code_t map_sim_error(int32_t rc) {
    switch (rc) {
    case SIM_API_OK: return ERR_OK;
    case SIM_API_ERR_BAD_TOKEN: return ERR_INVALID_PARAM;
    case SIM_API_ERR_BAD_VERSION: return ERR_INVALID_PARAM;
    case SIM_API_ERR_NOT_READY: return ERR_INVALID_STATE;
    case SIM_API_ERR_BUSY: return ERR_BUSY;
    case SIM_API_ERR_NO_FRAME: return ERR_QUEUE_EMPTY;
    case SIM_API_ERR_BAD_LEN: return ERR_LENGTH_ERROR;
    case SIM_API_ERR_BAD_STATE: return ERR_INVALID_STATE;
    case SIM_API_ERR_UNKNOWN_TYPE: return ERR_NOT_SUPPORTED;
    case SIM_API_ERR_BAD_CONFIG: return ERR_INVALID_PARAM;
    case SIM_API_ERR_BAD_IMAGE: return ERR_FRAME_ERROR;
    case SIM_API_ERR_INVALID_PARAM: return ERR_INVALID_PARAM;
    case SIM_API_ERR_NULL_PTR: return ERR_NULL_PTR;
    case SIM_API_ERR_NO_MEMORY: return ERR_NO_RESOURCE;
    case SIM_API_ERR_TIMEOUT: return ERR_TIMEOUT;
    case SIM_API_ERR_IO: return ERR_IO;
    case SIM_API_ERR_CONNECT: return ERR_COMM_FAULT;
    case SIM_API_ERR_BROKEN: return ERR_COMM_FAULT;
    case SIM_API_ERR_BUFFER_SMALL: return ERR_OUT_OF_RANGE;
    case SIM_API_ERR_NOT_CONNECTED: return ERR_INVALID_STATE;
    case SIM_API_ERR_FRAME: return ERR_FRAME_ERROR;
    case SIM_API_ERR_IMU: return ERR_IMU_FAULT;
    default: return ERR_FAILED;
    }
}

static err_code_t open_sim(const c_api_sim_config_t *cfg, void **out_ctx) {
    if (!cfg || !out_ctx) return ERR_INVALID_PARAM;
    *out_ctx = NULL;
    /* sim_api_open resolves explicit values, then FOGSIM_API_SOCK / FOGSIM_API_HOST /
       FOGSIM_API_PORT / FOGSIM_SESSION / FOGSIM_API_TOKEN. Keep this layer thin so
       c_api and py_api share the same UDS/TCP selection rules. */
    const char *sock = cfg->socket_path ? cfg->socket_path : "";
    const char *session = cfg->session ? cfg->session : "";
    sim_api_ctx_t *ctx = NULL;
    int32_t rc = sim_api_open(sock, session, cfg->timeout_s, &ctx);
    if (rc != SIM_API_OK) return map_sim_error(rc);
    *out_ctx = ctx;
    return ERR_OK;
}

static err_code_t check_motor(c_api_motor_handle_t *handle,
                              c_api_motor_param_t **param,
                              c_api_motor_runtime_t **runtime) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!handle->object_param) return ERR_HANDLE_PARAM_NULL;
    if (!handle->object_runtime) return ERR_HANDLE_RUNTIME_NULL;
    if (!handle->object_runtime->sim_ctx) return ERR_HANDLE_NOT_BOUND;
    *param = handle->object_param;
    *runtime = handle->object_runtime;
    return ERR_OK;
}

static err_code_t check_servo(c_api_servo_handle_t *handle,
                              c_api_servo_param_t **param,
                              c_api_servo_runtime_t **runtime) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!handle->object_param) return ERR_HANDLE_PARAM_NULL;
    if (!handle->object_runtime) return ERR_HANDLE_RUNTIME_NULL;
    if (!handle->object_runtime->sim_ctx) return ERR_HANDLE_NOT_BOUND;
    *param = handle->object_param;
    *runtime = handle->object_runtime;
    return ERR_OK;
}

static err_code_t check_imu(c_api_imu_handle_t *handle,
                            c_api_imu_param_t **param,
                            c_api_imu_runtime_t **runtime) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!handle->object_param) return ERR_HANDLE_PARAM_NULL;
    if (!handle->object_runtime) return ERR_HANDLE_RUNTIME_NULL;
    if (!handle->object_runtime->sim_ctx) return ERR_HANDLE_NOT_BOUND;
    *param = handle->object_param;
    *runtime = handle->object_runtime;
    return ERR_OK;
}

static err_code_t check_fb(c_api_fb_handle_t *handle,
                           c_api_fb_param_t **param,
                           c_api_fb_runtime_t **runtime) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!handle->object_param) return ERR_HANDLE_PARAM_NULL;
    if (!handle->object_runtime) return ERR_HANDLE_RUNTIME_NULL;
    if (!handle->object_runtime->sim_ctx) return ERR_HANDLE_NOT_BOUND;
    *param = handle->object_param;
    *runtime = handle->object_runtime;
    return ERR_OK;
}

static err_code_t check_processed(c_api_processed_handle_t *handle,
                                  c_api_processed_param_t **param,
                                  c_api_processed_runtime_t **runtime) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!handle->object_param) return ERR_HANDLE_PARAM_NULL;
    if (!handle->object_runtime) return ERR_HANDLE_RUNTIME_NULL;
    if (!handle->object_runtime->sim_ctx) return ERR_HANDLE_NOT_BOUND;
    *param = handle->object_param;
    *runtime = handle->object_runtime;
    return ERR_OK;
}

err_code_t c_api_motor_init(c_api_motor_param_t *param,
                            c_api_motor_runtime_t *runtime,
                            c_api_motor_handle_t *handle) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!param || !runtime) return ERR_NULL_PTR;
    if (!param->config) return ERR_INVALID_PARAM;
    void *ctx = NULL;
    err_code_t err = open_sim(param->config, &ctx);
    if (err != ERR_OK) return err;
    runtime->left_mps = 0.0f;
    runtime->right_mps = 0.0f;
    runtime->updated_ns = 0;
    runtime->sim_ctx = ctx;
    handle->object_param = param;
    handle->object_runtime = runtime;
    return ERR_OK;
}

err_code_t c_api_servo_init(c_api_servo_param_t *param,
                            c_api_servo_runtime_t *runtime,
                            c_api_servo_handle_t *handle) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!param || !runtime) return ERR_NULL_PTR;
    if (!param->config) return ERR_INVALID_PARAM;
    void *ctx = NULL;
    err_code_t err = open_sim(param->config, &ctx);
    if (err != ERR_OK) return err;
    runtime->angle_deg = 0.0f;
    runtime->updated_ns = 0;
    runtime->sim_ctx = ctx;
    handle->object_param = param;
    handle->object_runtime = runtime;
    return ERR_OK;
}

err_code_t c_api_imu_init(c_api_imu_param_t *param,
                          c_api_imu_runtime_t *runtime,
                          c_api_imu_handle_t *handle) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!param || !runtime) return ERR_NULL_PTR;
    if (!param->config) return ERR_INVALID_PARAM;
    void *ctx = NULL;
    err_code_t err = open_sim(param->config, &ctx);
    if (err != ERR_OK) return err;
    runtime->ax = runtime->ay = runtime->az = 0.0f;
    runtime->gx = runtime->gy = runtime->gz = 0.0f;
    runtime->ts_ns = 0;
    runtime->seq = 0;
    runtime->sim_ctx = ctx;
    handle->object_param = param;
    handle->object_runtime = runtime;
    return ERR_OK;
}

err_code_t c_api_fb_init(c_api_fb_param_t *param,
                         c_api_fb_runtime_t *runtime,
                         c_api_fb_handle_t *handle) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!param || !runtime) return ERR_NULL_PTR;
    if (!param->config) return ERR_INVALID_PARAM;
    void *ctx = NULL;
    err_code_t err = open_sim(param->config, &ctx);
    if (err != ERR_OK) return err;
    runtime->bytes = 0;
    runtime->width = 0;
    runtime->height = 0;
    runtime->mode = 0;
    runtime->quality = 0;
    runtime->seq = 0;
    runtime->capture_ns = 0;
    runtime->sim_ctx = ctx;
    handle->object_param = param;
    handle->object_runtime = runtime;
    if (param->width > 0 && param->height > 0) {
        /* Apply the requested stream config at init (fps=0 follows the source
           camera because the outer c_api struct carries no fps field). Config
           errors are surfaced by c_api_get_fb to keep the documented API
           contract: fb_init succeeds after connection, get_fb reports config
           errors. */
        (void)sim_api_cam_init((sim_api_ctx_t*)ctx,
                               param->width, param->height,
                               param->gray ? 1u : 0u, param->quality,
                               0u, NULL);
    }
    return ERR_OK;
}

err_code_t c_api_processed_init(c_api_processed_param_t *param,
                                c_api_processed_runtime_t *runtime,
                                c_api_processed_handle_t *handle) {
    if (!handle) return ERR_HANDLE_NULL;
    if (!param || !runtime) return ERR_NULL_PTR;
    if (!param->config) return ERR_INVALID_PARAM;
    void *ctx = NULL;
    err_code_t err = open_sim(param->config, &ctx);
    if (err != ERR_OK) return err;
    runtime->sim_ctx = ctx;
    handle->object_param = param;
    handle->object_runtime = runtime;
    return ERR_OK;
}

err_code_t c_api_set_motorspeed(c_api_motor_handle_t *handle) {
    c_api_motor_param_t *param = NULL;
    c_api_motor_runtime_t *runtime = NULL;
    err_code_t err = check_motor(handle, &param, &runtime);
    if (err != ERR_OK) return err;
    (void)param;
    int32_t rc = sim_api_set_motorspeed((sim_api_ctx_t*)runtime->sim_ctx,
                                        runtime->left_mps, runtime->right_mps);
    if (rc != SIM_API_OK) return map_sim_error(rc);
    runtime->updated_ns = now_ns();
    return ERR_OK;
}

err_code_t c_api_set_servo(c_api_servo_handle_t *handle) {
    c_api_servo_param_t *param = NULL;
    c_api_servo_runtime_t *runtime = NULL;
    err_code_t err = check_servo(handle, &param, &runtime);
    if (err != ERR_OK) return err;
    (void)param;
    int32_t rc = sim_api_set_servo((sim_api_ctx_t*)runtime->sim_ctx, runtime->angle_deg);
    if (rc != SIM_API_OK) return map_sim_error(rc);
    runtime->updated_ns = now_ns();
    return ERR_OK;
}

err_code_t c_api_get_imu(c_api_imu_handle_t *handle) {
    c_api_imu_param_t *param = NULL;
    c_api_imu_runtime_t *runtime = NULL;
    err_code_t err = check_imu(handle, &param, &runtime);
    if (err != ERR_OK) return err;
    (void)param;
    sim_api_imu_t imu;
    memset(&imu, 0, sizeof(imu));
    int32_t rc = sim_api_get_imu((sim_api_ctx_t*)runtime->sim_ctx, &imu);
    if (rc != SIM_API_OK) return map_sim_error(rc);
    runtime->ax = imu.ax;
    runtime->ay = imu.ay;
    runtime->az = imu.az;
    runtime->gx = imu.gx;
    runtime->gy = imu.gy;
    runtime->gz = imu.gz;
    runtime->ts_ns = imu.ts_ns;
    runtime->seq++;
    return ERR_OK;
}

err_code_t c_api_get_fb(c_api_fb_handle_t *handle) {
    c_api_fb_param_t *param = NULL;
    c_api_fb_runtime_t *runtime = NULL;
    err_code_t err = check_fb(handle, &param, &runtime);
    if (err != ERR_OK) return err;
    if (!runtime->buf && runtime->cap > 0) return ERR_NULL_PTR;
    int32_t use_cam_cfg = (param->width > 0 && param->height > 0) ? 1 : 0;
    sim_api_fb_meta_t meta;
    memset(&meta, 0, sizeof(meta));
    uint32_t out_len = 0;
    int32_t rc = sim_api_get_fb((sim_api_ctx_t*)runtime->sim_ctx, use_cam_cfg,
                                param->width, param->height,
                                param->gray ? 1u : 0u, param->quality,
                                runtime->buf, runtime->cap, &meta, &out_len);
    if (rc != SIM_API_OK) return map_sim_error(rc);
    runtime->bytes = meta.bytes;
    runtime->width = meta.width;
    runtime->height = meta.height;
    runtime->mode = meta.mode;
    runtime->quality = meta.quality;
    runtime->seq = meta.seq;
    runtime->capture_ns = meta.capture_ns;
    (void)out_len;
    return ERR_OK;
}

err_code_t c_api_send_processed(c_api_processed_handle_t *handle) {
    c_api_processed_param_t *param = NULL;
    c_api_processed_runtime_t *runtime = NULL;
    err_code_t err = check_processed(handle, &param, &runtime);
    if (err != ERR_OK) return err;
    (void)param;
    int32_t rc = sim_api_send_processed((sim_api_ctx_t*)runtime->sim_ctx,
                                        runtime->jpeg, runtime->len,
                                        runtime->width, runtime->height,
                                        runtime->gray ? 1u : 0u, runtime->quality,
                                        runtime->seq, runtime->capture_ns);
    if (rc != SIM_API_OK) return map_sim_error(rc);
    return ERR_OK;
}
