#ifndef C_API_BACKEND_CAR
#define C_API_BACKEND_CAR 1
#endif
#include "../c_api.h"

err_code_t c_api_motor_init(c_api_motor_param_t *param,
                            c_api_motor_runtime_t *runtime,
                            c_api_motor_handle_t *handle) {
    (void)param;
    (void)runtime;
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_servo_init(c_api_servo_param_t *param,
                            c_api_servo_runtime_t *runtime,
                            c_api_servo_handle_t *handle) {
    (void)param;
    (void)runtime;
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_imu_init(c_api_imu_param_t *param,
                          c_api_imu_runtime_t *runtime,
                          c_api_imu_handle_t *handle) {
    (void)param;
    (void)runtime;
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_fb_init(c_api_fb_param_t *param,
                         c_api_fb_runtime_t *runtime,
                         c_api_fb_handle_t *handle) {
    (void)param;
    (void)runtime;
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_processed_init(c_api_processed_param_t *param,
                                c_api_processed_runtime_t *runtime,
                                c_api_processed_handle_t *handle) {
    (void)param;
    (void)runtime;
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_telemetry_init(c_api_telemetry_param_t *param,
                                c_api_telemetry_runtime_t *runtime,
                                c_api_telemetry_handle_t *handle) {
    (void)param;
    (void)runtime;
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_set_motorspeed(c_api_motor_handle_t *handle) {
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_set_servo(c_api_servo_handle_t *handle) {
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_get_imu(c_api_imu_handle_t *handle) {
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_get_fb(c_api_fb_handle_t *handle) {
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_get_telemetry(c_api_telemetry_handle_t *handle) {
    (void)handle;
    return ERR_NOT_SUPPORTED;
}

err_code_t c_api_send_processed(c_api_processed_handle_t *handle) {
    (void)handle;
    return ERR_NOT_SUPPORTED;
}
