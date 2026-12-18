#ifndef C_API_SIM_HANDLES_H
#define C_API_SIM_HANDLES_H

#include <stdint.h>

typedef struct {
    const char *socket_path; /**< @brief Unix socket 路径；为空时读取 FOGSIM_API_SOCK */
    const char *session;     /**< @brief 会话标记；为空时读取 FOGSIM_SESSION */
    int32_t timeout_s;       /**< @brief 通信超时，单位秒 */
} c_api_sim_config_t;

typedef struct {
    const c_api_sim_config_t *config;
} c_api_motor_param_t;

typedef struct {
    float left_mps;      /**< @brief 输入：左轮速度 m/s */
    float right_mps;     /**< @brief 输入：右轮速度 m/s */
    uint64_t updated_ns; /**< @brief 输出：最近一次下发时间 */
    void *sim_ctx;
} c_api_motor_runtime_t;

typedef struct {
    c_api_motor_param_t *object_param;
    c_api_motor_runtime_t *object_runtime;
} c_api_motor_handle_t;

typedef struct {
    const c_api_sim_config_t *config;
} c_api_servo_param_t;

typedef struct {
    float angle_deg;     /**< @brief 输入：舵机角度 */
    uint64_t updated_ns; /**< @brief 输出：最近一次下发时间 */
    void *sim_ctx;
} c_api_servo_runtime_t;

typedef struct {
    c_api_servo_param_t *object_param;
    c_api_servo_runtime_t *object_runtime;
} c_api_servo_handle_t;

typedef struct {
    const c_api_sim_config_t *config;
} c_api_imu_param_t;

typedef struct {
    float ax, ay, az, gx, gy, gz;
    uint64_t ts_ns;
    uint32_t seq;
    void *sim_ctx;
} c_api_imu_runtime_t;

typedef struct {
    c_api_imu_param_t *object_param;
    c_api_imu_runtime_t *object_runtime;
} c_api_imu_handle_t;

typedef struct {
    const c_api_sim_config_t *config;
    uint16_t width;   /**< @brief 输入：期望图像宽度 */
    uint16_t height;  /**< @brief 输入：期望图像高度 */
    uint8_t gray;     /**< @brief 输入：0 彩色，1 灰度 */
    uint8_t quality;  /**< @brief 输入：JPEG 质量 */
} c_api_fb_param_t;

typedef struct {
    uint8_t *buf;     /**< @brief 输入：接收缓冲区 */
    uint32_t cap;     /**< @brief 输入：缓冲区容量 */
    uint32_t bytes;   /**< @brief 输出：JPEG 字节数 */
    uint16_t width;   /**< @brief 输出：图像宽度 */
    uint16_t height;  /**< @brief 输出：图像高度 */
    uint8_t mode;     /**< @brief 输出：0 彩色，1 灰度 */
    uint8_t quality;  /**< @brief 输出：JPEG 质量 */
    uint32_t seq;
    uint64_t capture_ns;
    void *sim_ctx;
} c_api_fb_runtime_t;

typedef struct {
    c_api_fb_param_t *object_param;
    c_api_fb_runtime_t *object_runtime;
} c_api_fb_handle_t;

typedef struct {
    const c_api_sim_config_t *config;
} c_api_processed_param_t;

typedef struct {
    const uint8_t *jpeg; /**< @brief 输入：JPEG 数据 */
    uint32_t len;        /**< @brief 输入：JPEG 长度 */
    uint16_t width;
    uint16_t height;
    uint8_t gray;
    uint8_t quality;
    uint32_t seq;
    uint64_t capture_ns;
    void *sim_ctx;
} c_api_processed_runtime_t;

typedef struct {
    c_api_processed_param_t *object_param;
    c_api_processed_runtime_t *object_runtime;
} c_api_processed_handle_t;

typedef struct {
    const c_api_sim_config_t *config;
} c_api_telemetry_param_t;

typedef struct {
    uint32_t seq;          /**< 输出：位姿对应的相机帧序号 */
    uint32_t step_ctr;     /**< 输出：仿真步计数 */
    uint64_t sim_time_ns;  /**< 输出：当前仿真时间 */
    uint64_t capture_ns;   /**< 输出：位姿帧捕获时间 */
    float pose_x;          /**< 输出：世界坐标 x（米） */
    float pose_y;          /**< 输出：世界坐标 y（米） */
    float pose_yaw;        /**< 输出：航向角（弧度，正为左转） */
    uint32_t reserved;
    void *sim_ctx;
} c_api_telemetry_runtime_t;

typedef struct {
    c_api_telemetry_param_t *object_param;
    c_api_telemetry_runtime_t *object_runtime;
} c_api_telemetry_handle_t;

#endif
