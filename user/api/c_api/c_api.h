#ifndef C_API_H
#define C_API_H

#include <stddef.h>
#include <stdint.h>

/**
 * @brief 标准接口错误码
 * @note  0 表示成功，负值表示错误
 */
typedef enum {
    ERR_OK = 0,                      /**< @brief 成功 */
    ERR_FAILED = -1,                 /**< @brief 通用失败 */
    ERR_INVALID_PARAM = -2,          /**< @brief 入参非法 */
    ERR_NULL_PTR = -3,               /**< @brief 空指针 */
    ERR_NOT_INIT = -4,               /**< @brief 尚未初始化 */
    ERR_ALREADY_INIT = -5,           /**< @brief 重复初始化 */
    ERR_BUSY = -6,                   /**< @brief 资源忙 */
    ERR_TIMEOUT = -7,                /**< @brief 超时 */
    ERR_OUT_OF_RANGE = -8,           /**< @brief 数值或容量越界 */
    ERR_NOT_SUPPORTED = -9,          /**< @brief 当前后端不支持 */
    ERR_INVALID_STATE = -10,         /**< @brief 当前状态不允许该操作 */
    ERR_NO_RESOURCE = -11,           /**< @brief 资源不足 */
    ERR_IO = -16,                    /**< @brief 通用 IO 错误 */
    ERR_HANDLE_NULL = -200,          /**< @brief 句柄指针为空 */
    ERR_HANDLE_PARAM_NULL = -201,    /**< @brief 句柄未绑定 param */
    ERR_HANDLE_RUNTIME_NULL = -202,  /**< @brief 句柄未绑定 runtime */
    ERR_HANDLE_NOT_BOUND = -203,     /**< @brief 句柄的下层对象未绑定 */
    ERR_COMM_FAULT = -400,           /**< @brief 通信故障 */
    ERR_FRAME_ERROR = -405,          /**< @brief 帧格式错误 */
    ERR_LENGTH_ERROR = -408,         /**< @brief 长度错误 */
    ERR_QUEUE_EMPTY = -411,          /**< @brief 当前没有可用帧 */
    ERR_IMU_FAULT = -510,            /**< @brief IMU 数据或通信错误 */
    ERR_MOTOR_FAULT = -710,          /**< @brief 电机相关错误 */
    ERR_SERVO_FAULT = -720           /**< @brief 舵机相关错误 */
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

/**
 * @brief 初始化电机句柄
 * @param param   只读参数，包含后端配置
 * @param runtime 运行时对象
 * @param handle  句柄对象，初始化成功后绑定 param 与 runtime
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_motor_init(c_api_motor_param_t *param,
                            c_api_motor_runtime_t *runtime,
                            c_api_motor_handle_t *handle);

/**
 * @brief 初始化舵机句柄
 * @param param   只读参数
 * @param runtime 运行时对象
 * @param handle  句柄对象
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_servo_init(c_api_servo_param_t *param,
                            c_api_servo_runtime_t *runtime,
                            c_api_servo_handle_t *handle);

/**
 * @brief 初始化 IMU 句柄
 * @param param   只读参数
 * @param runtime 运行时对象
 * @param handle  句柄对象
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_imu_init(c_api_imu_param_t *param,
                          c_api_imu_runtime_t *runtime,
                          c_api_imu_handle_t *handle);

/**
 * @brief 初始化相机采集句柄
 * @param param   只读参数，包含图像尺寸和格式
 * @param runtime 运行时对象，调用前设置接收缓冲区和容量
 * @param handle  句柄对象
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_fb_init(c_api_fb_param_t *param,
                         c_api_fb_runtime_t *runtime,
                         c_api_fb_handle_t *handle);

/**
 * @brief 初始化处理图像回显句柄
 * @param param   只读参数
 * @param runtime 运行时对象
 * @param handle  句柄对象
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_processed_init(c_api_processed_param_t *param,
                                c_api_processed_runtime_t *runtime,
                                c_api_processed_handle_t *handle);

/**
 * @brief 初始化遥测句柄
 * @param param   只读参数
 * @param runtime 运行时对象
 * @param handle  句柄对象
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_telemetry_init(c_api_telemetry_param_t *param,
                                c_api_telemetry_runtime_t *runtime,
                                c_api_telemetry_handle_t *handle);

/**
 * @brief 下发左右电机速度目标
 * @param handle 电机句柄，输入字段位于 runtime
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_set_motorspeed(c_api_motor_handle_t *handle);

/**
 * @brief 下发舵机目标角度
 * @param handle 舵机句柄，输入字段位于 runtime
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_set_servo(c_api_servo_handle_t *handle);

/**
 * @brief 读取 IMU 数据
 * @param handle IMU 句柄，结果写入 runtime
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_get_imu(c_api_imu_handle_t *handle);

/**
 * @brief 读取相机帧
 * @param handle 相机句柄，缓冲区和容量由 runtime 提供，结果写入 runtime
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_get_fb(c_api_fb_handle_t *handle);

/**
 * @brief 读取当前仿真遥测（真值位姿、仿真时间和帧序号）
 * @param handle 遥测句柄，结果写入 runtime
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_get_telemetry(c_api_telemetry_handle_t *handle);

/**
 * @brief 发送处理后的图像用于回显
 * @param handle 回显句柄，图像和元数据由 runtime 提供
 * @return ERR_OK 成功；其他值为错误码
 */
err_code_t c_api_send_processed(c_api_processed_handle_t *handle);

#ifdef __cplusplus
}
#endif

#endif
