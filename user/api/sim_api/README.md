# sim_api

模拟器后端公共层，C 实现编译为 `build/libsim_api.so`。

```bash
make -C user/api/sim_api all
```

C 程序可链接 `libsim_api.so` 或直接编译 `sim_api.c`；Python 侧由 `py_api/sim_backend.py` 通过 ctypes 加载，可用 `SIM_API_LIB` 指定路径。

```c
sim_api_open / sim_api_close
sim_api_set_motorspeed / sim_api_set_servo
sim_api_cam_init / sim_api_get_fb / sim_api_get_imu
sim_api_send_processed
```

相同 socket path 与 session 的多个句柄复用同一条连接。参数为空时读取 `FOGSIM_API_SOCK` / `FOGSIM_SESSION`。`socket_path` 支持 `tcp://<host>:<port>` 或 `host:port`，此时 `session` 为会话 Token；未显式提供时读取 `FOGSIM_API_HOST`、`FOGSIM_API_PORT`、`FOGSIM_API_TOKEN`。

`sim_api_cam_init(ctx, width, height, mode, quality, fps, out_cfg)` 发送 `CAM_INIT`，返回实际生效配置；`fps=0` 跟随源相机，`1..100` 指定输出采样帧率。
