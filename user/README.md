# FogSim 下位机 SDK（协议 v2）

这里面向写车端控制程序的开发者，不依赖仓库其他 Python 或 C++ 代码，可以直接把需要的文件拷到自己的工程里。

```text
user/
├─ api/
│  ├─ c_api/               # 用户接口：6 init + 6 操作 API，后端句柄按 sim/car 分开
│  │  ├─ c_api.h
│  │  ├─ sim/              # 模拟器句柄定义与实现
│  │  └─ car/              # 实车句柄类型占位与空实现
│  ├─ sim_api/             # 模拟器后端公共 C 实现，编译为 libsim_api.so
│  └─ py_api/              # Python 版 c_api 翻译层，通过 ctypes 调用 sim_api
├─ examples/
│  ├─ c/
│  │  ├─ lap_demo.c        # C99 完整跑圈示例
│  │  ├─ fogsim_jpeg.h     # 示例用灰度 JPEG 编码器
│  │  ├─ national2025_route.h
│  │  └─ stb_image.h       # C 示例用来解码 JPEG
│  └─ py/
│     └─ lap_demo.py       # Python 跑圈示例
└─ README.md
```

接入时可以直接拷贝 `api/` 下对应语言的文件，示例程序在 `examples/` 下，C 和 Python 都以 `national2025` 赛道为目标。


## 标准接口 c_api 与 Python py_api

用户程序优先使用 `user/api/c_api/c_api.h` 暴露的 6 组接口，每组包含 init 和操作函数：

- `c_api_motor_init` / `c_api_set_motorspeed`
- `c_api_servo_init` / `c_api_set_servo`
- `c_api_imu_init` / `c_api_get_imu`
- `c_api_fb_init` / `c_api_get_fb`
- `c_api_processed_init` / `c_api_send_processed`
- `c_api_telemetry_init` / `c_api_get_telemetry`

所有函数返回 `err_code_t`（0 为成功）。各 API 的 `param`、`runtime`、`handle` 类型在 `c_api/sim/c_api_handles.h` 或 `c_api/car/c_api_handles.h` 中定义；通过 `-DC_API_BACKEND_SIM` 或 `-DC_API_BACKEND_CAR` 选择后端。

模拟器后端由 `user/api/sim_api` 提供，构建动态库：

```bash
make -C user/api/sim_api all
```

C 编译示例（模拟器后端）：

```bash
gcc -O2 -std=c99 -Wall -Wextra -DC_API_BACKEND_SIM \
    -Iuser/api/c_api -Iuser/api/sim_api \
    app.c user/api/c_api/sim/c_api_sim.c user/api/sim_api/sim_api.c \
    -pthread -lm -o app
```

Python 侧使用同名函数和 dataclass 句柄：

```python
from user.api import py_api
```

详细的接口说明见 `user/api/c_api/README.md`、`user/api/sim_api/README.md` 和 `user/api/py_api/README.md`。

## 画面约定

`GET_FB` 返回的是 Webots 相机渲染出的 JPEG 画面，会叠加 envconfig 里的雾、曝光、模糊、噪声和丢帧等效果。相机所在位置进入 `track.fog_polygons` 雾区时，画面是一整帧纯白。网页会话页的 Camera View 和这个画面同源。

服务器不会在画面里添加 OSD、真值或者模拟器调试信息，`vehicle.osd` 字段只是兼容保留。下位机通过 `PUT_PROC` 推回的处理结果会显示在网页的 Algo View 里，这个通道是可选的，不推回也不影响控制。

## 协议摘要

下位机 API 使用每会话独立的 Unix socket：

```text
/dev/shm/fogsim/<sid>/api.sock
```

会话内部程序和终端可以通过 `FOGSIM_API_SOCK`、`FOGSIM_SESSION` 自动找到当前会话。所有字段小端。帧格式是 `[u8 type][u8 rsv×3][u32 payload_len][payload]`。连接后先发送 `HELLO(proto_ver=2, session_marker)`，服务端返回空的 `HELLO_OK`；版本不是 2 时返回 `BAD_VERSION`。同一个会话同时只保持一条连接。

| type | 方向 | 名称 | 内容 |
| --- | --- | --- | --- |
| `0x00` | 双向 | `HELLO` / `HELLO_OK` | `u8 ver=2, u8 len, session_marker` / 空 |
| `0x01` | C→S | `SET_SERVO` | `f32 servo_deg` |
| `0x02` | C→S | `SET_MOTORSPEED` | `f32 left_mps, f32 right_mps` |
| `0x10` | C→S | `GET_FB` | 空，返回 `0x81` |
| `0x11` | C→S | `GET_IMU` | 空，返回 `0x82` |
| `0x14` | C→S | `GET_TELEMETRY` | 空，返回 `0x83` |
| `0x12` | C→S | `CAM_INIT` | `u16 w, u16 h, u8 gray, u8 quality, u16 rsv` |
| `0x92` | S→C | `CAM_INIT_OK` | 实际生效的 8 字节配置 |
| `0x13` | C→S | `PUT_PROC` | 24 字节头 + JPEG，无 ACK |
| `0x81` | S→C | `FB` | 24 字节头 + JPEG |
| `0x82` | S→C | `IMU` | `f32 ax,ay,az,gx,gy,gz; u64 ts_ns` |
| `0x83` | S→C | `TELEMETRY` | 40 字节遥测数据 |
| `0x8F` | S→C | `ERROR` | ASCII 错误文本 |

错误文本包括 `BAD_SESSION`、`BAD_VERSION`、`NOT_READY`、`BUSY`、`NO_FRAME`、`BAD_LEN`、`BAD_STATE`、`UNKNOWN_TYPE`、`BAD_CONFIG` 和 `BAD_IMAGE`。`session_marker` 可以为空；非空时必须和当前 socket 所属的 `sid` 一致。

### FB 头（24 字节）

```text
u32 seq          // 帧序号，复位后归零
u16 width
u16 height
u8  format       // 1 = JPEG
u8  mode         // 0 = 彩色，1 = 灰度
u8  quality      // 实际 JPEG 质量
u8  rsv
u64 capture_ns   // 捕获时刻的仿真时间，单位 ns
u32 bytes        // 后面的 JPEG 字节数
JPEG bytes[bytes]
```

### TELEMETRY（40 字节）

用于视觉算法调参和 headless 数据采集的仿真真值遥测，不包含在相机画面里。字段小端：

```text
u32 seq           // 位姿对应的相机帧序号，可和 GET_FB 的 seq 对齐
u32 step_ctr      // 仿真 basicTimeStep 计数
u64 sim_time_ns   // 当前仿真时间
u64 capture_ns    // 位姿帧捕获时刻的仿真时间
u32 pose_x        // 世界坐标 x，单位 m（按 IEEE754 float 存储）
u32 pose_y        // 世界坐标 y，单位 m
u32 pose_yaw      // 航向角，单位 rad，正值为左转
u32 reserved      // 预留
```

`c_api` / `py_api` 提供 `c_api_telemetry_init` / `c_api_get_telemetry`，对应 runtime 中包含 `seq`、`step_ctr`、`sim_time_ns`、`capture_ns`、`pose_x`、`pose_y`、`pose_yaw`。`GET_FB` 返回 JPEG 和 `seq`/`capture_ns`，需要同步图像与真值时可按 `seq` 或 `capture_ns` 配对。

### CAM_INIT

用来设置 `GET_FB` 的输出尺寸、颜色和 JPEG 质量。宽高需要是偶数、不小于 32、不超过源渲染分辨率，并且保持源画面的宽高比。`gray` 为 0 是彩色，1 是灰度，`quality` 范围 1 到 100。

没有调用 `CAM_INIT` 时默认宽度不超过 640 的等比降采样（1280×720 输出 640×360），彩色，质量 80。参数不合法会收到 `BAD_CONFIG`，连接保持；调用成功后旧帧作废，很快会返回新配置的画面。envconfig 里的 `jpeg_quality_cap` 会和这里的质量取较小值。

### PUT_PROC 与 NO SIGNAL

下位机取到 JPEG 后可以在本地处理，再把结果编码成 JPEG 推回。服务端只保存最新一帧，不修改内容，也不落盘，复位时清空。

`PUT_PROC` 的头也是 24 字节：`fmt` 为 1，`width` 和 `height` 与 JPEG 本身一致且在源分辨率范围内，`mode` 与 JPEG 分量数一致（灰度 1、彩色 3），单帧不超过 512 KiB。数据不合法会返回 `BAD_IMAGE` 并保持连接。

网页的 Algo View 从 `/s/<sid>/user.mjpg` 读取推回的图像，`/s/<sid>/user/state` 返回 `has_signal`、`connected`、`age_ms`、`timeout_ms`、`seq`、`width`、`height`、`mode` 和 `fps`。从未推过、超过 `FOGSIM_ALGO_TIMEOUT_MS` 没有新帧或者连接断开时，页面显示 NO SIGNAL；重新推流后会恢复。

## C 使用示例

```c
#include "c_api.h"

int main(void) {
  c_api_sim_config_t cfg;
  memset(&cfg, 0, sizeof(cfg));
  /* 留空时自动读取 FOGSIM_API_SOCK / FOGSIM_SESSION */
  cfg.socket_path = NULL;
  cfg.session = NULL;
  cfg.timeout_s = 2;
  c_api_motor_param_t motor_p = {&cfg};
  c_api_motor_runtime_t motor_r;
  c_api_motor_handle_t motor_h;
  c_api_fb_param_t fb_p;
  c_api_fb_runtime_t fb_r;
  c_api_fb_handle_t fb_h;
  uint8_t jpeg[2 * 1024 * 1024];

  memset(&fb_p, 0, sizeof(fb_p));
  memset(&fb_r, 0, sizeof(fb_r));
  fb_p.config = &cfg;
  fb_p.width = 320;
  fb_p.height = 180;
  fb_p.quality = 80;
  fb_r.buf = jpeg;
  fb_r.cap = sizeof(jpeg);

  if (c_api_motor_init(&motor_p, &motor_r, &motor_h) != ERR_OK) return 1;
  if (c_api_fb_init(&fb_p, &fb_r, &fb_h) != ERR_OK) return 1;

  motor_r.left_mps = 0.5f;
  motor_r.right_mps = 0.5f;
  c_api_set_motorspeed(&motor_h);
  if (c_api_get_fb(&fb_h) == ERR_OK) {
    /* fb_r.buf 中为 fb_r.bytes 字节的 JPEG */
  }
  return 0;
}
```

每个 API 的 `param`、`runtime`、`handle` 定义在 `c_api/sim/c_api_handles.h` 中；实车替换 `c_api/car/` 下的类型和实现即可。

遥测读取示例：

```c
c_api_telemetry_param_t tele_p = {&cfg};
c_api_telemetry_runtime_t tele_r;
c_api_telemetry_handle_t tele_h;
memset(&tele_r, 0, sizeof(tele_r));
if (c_api_telemetry_init(&tele_p, &tele_r, &tele_h) == ERR_OK &&
    c_api_get_telemetry(&tele_h) == ERR_OK) {
  /* tele_r.pose_x / pose_y / pose_yaw, tele_r.sim_time_ns, tele_r.seq */
}
```

## Python 使用示例

```python
from user.api import py_api

# 留空时自动读取 FOGSIM_API_SOCK / FOGSIM_SESSION
cfg = py_api.CApiSimConfig()
motor_p = py_api.CApiMotorParam(config=cfg)
motor_r = py_api.CApiMotorRuntime()
motor_h = py_api.CApiMotorHandle()
fb_p = py_api.CApiFbParam(config=cfg, width=320, height=180, gray=0, quality=80)
fb_r = py_api.CApiFbRuntime()
fb_h = py_api.CApiFbHandle()

assert py_api.c_api_motor_init(motor_p, motor_r, motor_h) == py_api.ERR_OK
assert py_api.c_api_fb_init(fb_p, fb_r, fb_h) == py_api.ERR_OK

motor_r.left_mps = 0.5
motor_r.right_mps = 0.5
py_api.c_api_set_motorspeed(motor_h)
rc = py_api.c_api_get_fb(fb_h)
if rc == py_api.ERR_OK:
    jpeg = bytes(fb_r.buf[:fb_r.bytes])

tele_p = py_api.CApiTelemetryParam(config=cfg)
tele_r = py_api.CApiTelemetryRuntime()
tele_h = py_api.CApiTelemetryHandle()
assert py_api.c_api_telemetry_init(tele_p, tele_r, tele_h) == py_api.ERR_OK
if py_api.c_api_get_telemetry(tele_h) == py_api.ERR_OK:
    print(tele_r.seq, tele_r.sim_time_ns, tele_r.pose_x, tele_r.pose_y, tele_r.pose_yaw)
```

### 遥测与 headless 参数迭代

- 用户程序可以通过 `GET_TELEMETRY` / `c_api_get_telemetry` 获取真值位姿、仿真时间、帧序号，不需要访问 `state.bin`；
- 配合 `GET_FB` 的 `seq` / `capture_ns` 可以同步相机帧与真值，用于视觉算法参数迭代和数据集采集；
- 仿真器本身始终以 Webots `--batch` + Xvfb 方式无界面运行，`WEBOTS_MODE=fast` 仍可用于本地/测试快速迭代；浏览器不是运行仿真的必要条件。

## 示例程序

`user/examples/` 下按语言分成 `c/` 和 `py/` 两个目录，两边都以 `national2025` 赛道为目标：

- `examples/py/lap_demo.py`：Python 版跑圈示例，需要 `opencv-python` 和 `numpy`。
- `examples/c/lap_demo.c`：C99 版跑圈示例，不依赖 OpenCV，JPEG 解码用同目录的 `stb_image.h`，调试叠图编码用同目录的 `fogsim_jpeg.h`；默认包含 `national2025_route.h`，也可以通过编译宏换成网页导出的路线头文件。
- `examples/c/national2025_route.h`：C 版内嵌的完整闭合路线数据。

Python 版在会话内部运行（或手动指定 socket）：

```bash
# 会话环境已注入 FOGSIM_API_SOCK / FOGSIM_SESSION
python3 user/examples/py/lap_demo.py
# 或手动指定
python3 user/examples/py/lap_demo.py /dev/shm/fogsim/<sid>/api.sock <sid>
```

可选参数有 `--speed`（默认 2.0 m/s）、`--lateral-accel`（默认 12.0）、`--max-servo`（默认 45°）、`--timeout`（默认 60 秒）、`--no-proc`、`--proc-every` 和 `--debug`。程序会请求 640×360 彩色画面，识别赛道边界并做局部路径跟踪，默认每帧把 320×180 的调试叠图推回 Algo View。这是局部中心线跟踪，在交叉口会按画面自然选路，通常跑的是短路。

C 版请求 640×360 灰度画面，推回 320×180 灰度叠图：

```bash
gcc -O2 -std=c99 -Wall -Wextra -DC_API_BACKEND_SIM \
    -Iuser/api/c_api -Iuser/api/sim_api \
    user/examples/c/lap_demo.c user/api/c_api/sim/c_api_sim.c \
    user/api/sim_api/sim_api.c -pthread -o lap_demo -lm
./lap_demo --speed 2.0 --timeout 45
./lap_demo --local --speed 1.5 --timeout 30
```

默认会沿着内嵌的 `national2025_route.h` 跑完整路线，约 39.2 m，包含两个环岛整圈、中下交叉回路、停车区外圈和障碍绕行，理想环境下大约 26 秒完成；`--local` 会改用和 Python 版类似的相机局部跟踪。程序结束时会把舵机和电机归零。

## 在 C 示例中使用网页导出的路线

在网页 `/worlds` 页面里，给某个 World 生成路线后，路线列和“生成路线”面板都会出现“生成头文件”按钮，点击会下载 `<world>_route.h`（也可以直接访问 `/worlds/<world>/route.h`）。

生成的头文件使用固定符号，方便直接替换到控制程序里：

```c
#include "<world>_route.h"

/* 闭合路线点数量；最后一个点会连回第 0 个点 */
int n = FOGSIM_ROUTE_N;

/* 2D 世界坐标（单位 m），数组长度均为 FOGSIM_ROUTE_N */
float x = FOGSIM_ROUTE_X[i];
float y = FOGSIM_ROUTE_Y[i];

/* 路线名称、长度和闭合标记 */
FOGSIM_ROUTE_NAME;
FOGSIM_ROUTE_LENGTH_M;
FOGSIM_ROUTE_CLOSED;
```

`user/examples/c/lap_demo.c` 里的 `route_init`、路线投影和曲线跟踪代码就是使用这组符号的示范：默认编译使用内置的 `national2025_route.h`，想换成网页生成的路线时，把下载的头文件放到某个目录，再用编译宏指定：

```bash
gcc -O2 -std=c99 -Wall -Wextra -DC_API_BACKEND_SIM \
    -Iuser/api/c_api -Iuser/api/sim_api -I/path/to/route_header \
    -DFOGSIM_ROUTE_HEADER='"myworld_route.h"' \
    user/examples/c/lap_demo.c user/api/c_api/sim/c_api_sim.c \
    user/api/sim_api/sim_api.c -pthread -o lap_demo -lm
./lap_demo
```

一个程序里只应包含一份路线头文件，因为 `FOGSIM_ROUTE_*` 是固定宏名。路线点从第一个路径点开始，按行驶顺序排列，使用 World 的 2D 世界坐标；开始的朝向和车速规划需要根据你的 World 起点自行设置，`lap_demo.c` 里的 `route_init` 中默认写的是 `national2025` 的起始朝向和障碍物位置，换赛道时按实际 `world.json` 调整即可。

跑圈前先在网页里创建一个 `national2025` + `demo_car` 会话，等待状态变成 `running`。Envconfig 留空是理想环境，选 `foggy_demo` 可以看到雾和噪声下的效果。程序在会话内部自动使用 `FOGSIM_API_SOCK` 连接当前会话，不再需要 host/port/token。
