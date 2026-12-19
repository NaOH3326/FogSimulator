#ifndef C_API_H
#define C_API_H

#include <stddef.h>
#include <stdint.h>

// 0 表示成功，负值表示错误。
typedef enum {
    ERR_OK = 0,
    ERR_FAILED = -1,
    ERR_INVALID_PARAM = -2,
    ERR_NULL_PTR = -3,
    ERR_NOT_INIT = -4,
    ERR_ALREADY_INIT = -5,
    ERR_BUSY = -6,
    ERR_TIMEOUT = -7,
    ERR_OUT_OF_RANGE = -8,
    ERR_NOT_SUPPORTED = -9,
    ERR_INVALID_STATE = -10,
    ERR_NO_RESOURCE = -11,
    ERR_IO = -16,
    ERR_HANDLE_NULL = -200,
    ERR_HANDLE_PARAM_NULL = -201,
    ERR_HANDLE_RUNTIME_NULL = -202,
    ERR_HANDLE_NOT_BOUND = -203,
    ERR_COMM_FAULT = -400,
    ERR_FRAME_ERROR = -405,
    ERR_LENGTH_ERROR = -408,
    ERR_QUEUE_EMPTY = -411,
    ERR_IMU_FAULT = -510,
    ERR_MOTOR_FAULT = -710,
    ERR_SERVO_FAULT = -720
} err_code_t;

#if defined(C_API_BACKEND_SIM)
#include "sim/c_api_handles.h"
#elif defined(C_API_BACKEND_CAR)
#include "car/c_api_handles.h"
#else
#error "select C_API_BACKEND_SIM or C_API_BACKEND_CAR"
#endif

#ifdef __cplusplus
extern "C" {
#endif

// init 成功时 handle 绑定 param 与 runtime。
err_code_t c_api_motor_init(c_api_motor_param_t *param,
                            c_api_motor_runtime_t *runtime,
                            c_api_motor_handle_t *handle);
err_code_t c_api_servo_init(c_api_servo_param_t *param,
                            c_api_servo_runtime_t *runtime,
                            c_api_servo_handle_t *handle);
err_code_t c_api_imu_init(c_api_imu_param_t *param,
                          c_api_imu_runtime_t *runtime,
                          c_api_imu_handle_t *handle);
err_code_t c_api_fb_init(c_api_fb_param_t *param,
                         c_api_fb_runtime_t *runtime,
                         c_api_fb_handle_t *handle);
err_code_t c_api_processed_init(c_api_processed_param_t *param,
                                c_api_processed_runtime_t *runtime,
                                c_api_processed_handle_t *handle);

// 输入字段位于 runtime，结果写回 runtime。
err_code_t c_api_set_motorspeed(c_api_motor_handle_t *handle);
err_code_t c_api_set_servo(c_api_servo_handle_t *handle);
err_code_t c_api_get_imu(c_api_imu_handle_t *handle);
err_code_t c_api_get_fb(c_api_fb_handle_t *handle);
err_code_t c_api_send_processed(c_api_processed_handle_t *handle);

#ifdef __cplusplus
}
#endif

#endif
