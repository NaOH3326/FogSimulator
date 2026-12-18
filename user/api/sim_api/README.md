# sim_api

模拟器后端公共层，C 实现编译为 `build/libsim_api.so`，可供 C 和 Python 共用。

```bash
make -C user/api/sim_api all
```

C 程序可链接 `libsim_api.so` 或直接编译 `sim_api.c`；Python 侧由 `user/api/py_api/sim_backend.py` 通过 `ctypes` 加载动态库，也可用环境变量 `SIM_API_LIB` 指定路径。

导出的 C ABI：

```c
sim_api_open / sim_api_close
sim_api_set_motorspeed / sim_api_set_servo
sim_api_cam_init / sim_api_get_fb / sim_api_get_imu
sim_api_send_processed
```

多个句柄使用相同 socket path 和 session 时，内部复用同一条模拟器连接。`sim_api_open` 在参数为空时会读取 `FOGSIM_API_SOCK` / `FOGSIM_SESSION`，因此会话内程序可以直接自动连接当前会话。

`socket_path` 也支持 TCP 端点，例如 `tcp://192.168.1.10:31000`（或 `host:port`），此时 `session` 参数应传入会话页显示的 `Token`。如果没有提供显式地址，也会回退读取 `FOGSIM_API_HOST` + `FOGSIM_API_PORT`（默认 31000）和 `FOGSIM_API_TOKEN`；`FOGSIM_API_SOCK` 仍然是会话内部 Unix socket 的首选。最外层 `c_api` / `py_api` 函数和结构体没有新增或改名。
