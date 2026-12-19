# c_api

用户程序统一 C 接口，包含 5 个 init 和 5 个操作函数。

- `c_api.h`：错误码 `err_code_t` 与函数声明。
- `sim/c_api_handles.h`、`sim/c_api_sim.c`：模拟器后端的类型与实现。
- `car/c_api_handles.h`、`car/c_api_car.c`：实车类型占位与空实现。

通过 `-DC_API_BACKEND_SIM` 或 `-DC_API_BACKEND_CAR` 选择后端。

```c
c_api_motor_init / c_api_set_motorspeed
c_api_servo_init / c_api_set_servo
c_api_imu_init   / c_api_get_imu
c_api_fb_init    / c_api_get_fb
c_api_processed_init / c_api_send_processed
```

init 签名统一为：

```c
err_code_t c_api_xxx_init(c_api_xxx_param_t *param,
                          c_api_xxx_runtime_t *runtime,
                          c_api_xxx_handle_t *handle);
```

init 完成后 handle 绑定 param 与 runtime。
