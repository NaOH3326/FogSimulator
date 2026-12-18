# c_api

面向用户程序的统一 C 接口，包含 6 个 init 和 6 个操作函数。

- `c_api.h`：精简错误码 `err_code_t`、6 个 init、6 个操作函数声明，以及后端句柄头选择。
- `sim/c_api_handles.h`：模拟器后端的 param/runtime/handle 定义。
- `sim/c_api_sim.c`：模拟器实现，内部调用 `sim_api`。
- `car/c_api_handles.h`：实车类型名占位。
- `car/c_api_car.c`：实车函数签名空实现。

平台选择通过编译宏完成：

```bash
# 模拟器
-DC_API_BACKEND_SIM
# 实车
-DC_API_BACKEND_CAR
```

接口清单：

```c
c_api_motor_init / c_api_set_motorspeed
c_api_servo_init / c_api_set_servo
c_api_imu_init   / c_api_get_imu
c_api_fb_init    / c_api_get_fb
c_api_processed_init / c_api_send_processed
c_api_telemetry_init / c_api_get_telemetry
```

init 签名统一为：

```c
err_code_t c_api_xxx_init(c_api_xxx_param_t *param,
                          c_api_xxx_runtime_t *runtime,
                          c_api_xxx_handle_t *handle);
```

init 完成后 handle 绑定 param 与 runtime。
