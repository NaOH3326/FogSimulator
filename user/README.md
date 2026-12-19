# FogSim 下位机 SDK（协议 v2）

面向车端控制程序的开发者文档。接入时可拷贝 `user/api/` 下对应语言的文件。

```text
user/
├─ api/
│  ├─ c_api/               # 5 组接口：init + 操作；sim / car 两种后端
│  ├─ sim_api/             # 模拟器后端公共 C 实现，编译为 libsim_api.so
│  └─ py_api/              # Python 版 c_api，通过 ctypes 调用 sim_api
├─ examples/
│  ├─ c/                   # lap_demo.c、JPEG 头文件、fogsim.json、national2025_route.h
│  ├─ py/                  # lap_demo.py、upload_verify.py、headless_agent.py
│  └─ lap_demo_c_upload.zip # C 示例上传包
└─ README.md
```

## 接口

用户程序使用 `user/api/c_api/c_api.h` 的 5 组接口：

- `c_api_motor_init` / `c_api_set_motorspeed`
- `c_api_servo_init` / `c_api_set_servo`
- `c_api_imu_init` / `c_api_get_imu`
- `c_api_fb_init` / `c_api_get_fb`
- `c_api_processed_init` / `c_api_send_processed`

所有函数返回 `err_code_t`（0 为成功）。类型定义在 `c_api/sim/c_api_handles.h` 与 `c_api/car/c_api_handles.h`，通过 `-DC_API_BACKEND_SIM` 或 `-DC_API_BACKEND_CAR` 选择后端。

构建模拟器后端：

```bash
make -C user/api/sim_api all
```

C 编译示例：

```bash
gcc -O2 -std=c99 -Wall -Wextra -DC_API_BACKEND_SIM \
    -Iuser/api/c_api -Iuser/api/sim_api \
    app.c user/api/c_api/sim/c_api_sim.c user/api/sim_api/sim_api.c \
    -pthread -lm -o app
```

Python 侧使用同名函数与 dataclass 句柄：`from user.api import py_api`。接口细节见 `user/api/c_api/README.md`、`user/api/sim_api/README.md`、`user/api/py_api/README.md`。

## 画面约定

`GET_FB` 返回 Webots 相机渲染的 JPEG，叠加 envconfig 中的雾、曝光、模糊、噪声和丢帧效果，并按 `CAM_INIT` 缩放/抽帧。雾仅在相机位于 `track.fog_polygons` 内时生效，`visibility_m=0` 时输出整帧雾颜色。网页 Camera View 与 `processed` 槽保持源渲染分辨率。

`PUT_PROC` 将处理结果推回网页 Algo View，可选。

## 连接与协议

两种连接方式的帧格式和协议相同：

1. 会话内部 / 本地：Unix socket `/dev/shm/fogsim/<sid>/api.sock`，程序可从环境变量 `FOGSIM_API_SOCK`、`FOGSIM_SESSION` 获取。
2. 外部板卡：TCP `<host>:31000`，HELLO 中发送会话页显示的 `Token`。`sim_api` 的 `socket_path` 支持 `tcp://<host>:<port>`，`session` 参数传 Token；也可设置 `FOGSIM_API_HOST`、`FOGSIM_API_PORT`、`FOGSIM_SESSION`（或 `FOGSIM_API_TOKEN`）。`FOGSIM_TCP_API=0` 关闭 TCP。

所有字段小端。帧格式：`[u8 type][u8 rsv×3][u32 payload_len][payload]`。连接后发送 `HELLO(proto_ver=2, session_marker)`，返回空 `HELLO_OK`；版本不符返回 `BAD_VERSION`。每个会话同时只保持一条连接。

| type | 方向 | 名称 | 内容 |
| --- | --- | --- | --- |
| `0x00` | 双向 | `HELLO` / `HELLO_OK` | `u8 ver=2, u8 len, session_marker` / 空 |
| `0x01` | C→S | `SET_SERVO` | `f32 servo_deg` |
| `0x02` | C→S | `SET_MOTORSPEED` | `f32 left_mps, f32 right_mps` |
| `0x10` | C→S | `GET_FB` | 空，返回 `0x81` |
| `0x11` | C→S | `GET_IMU` | 空，返回 `0x82` |
| `0x12` | C→S | `CAM_INIT` | `u16 w, u16 h, u8 gray, u8 quality, u16 fps` |
| `0x92` | S→C | `CAM_INIT_OK` | 实际生效的 8 字节配置 |
| `0x13` | C→S | `PUT_PROC` | 24 字节头 + JPEG，无 ACK |
| `0x81` | S→C | `FB` | 24 字节头 + JPEG |
| `0x82` | S→C | `IMU` | `f32 ax,ay,az,gx,gy,gz; u64 ts_ns` |
| `0x8F` | S→C | `ERROR` | ASCII 错误文本 |

错误文本：`BAD_TOKEN`、`BAD_SESSION`、`BAD_VERSION`、`NOT_READY`、`BUSY`、`NO_FRAME`、`BAD_LEN`、`BAD_STATE`、`UNKNOWN_TYPE`、`BAD_CONFIG`、`BAD_IMAGE`。Unix socket 的 `session_marker` 为空或等于当前 `sid`；TCP 中为会话 `Token`。

### FB 头（24 字节）

```text
u32 seq          // 帧序号，复位后归零
u16 width
u16 height
u8  format       // 1 = JPEG
u8  mode         // 0 = 彩色，1 = 灰度
u8  quality      // 实际 JPEG 质量
u8  rsv
u64 capture_ns   // 捕获时刻的仿真时间（ns）
u32 bytes        // 后续 JPEG 字节数
JPEG bytes[bytes]
```

### CAM_INIT

配置 `GET_FB` 输出：宽高需为偶数、`32..`源渲染分辨率并保持源宽高比；`gray` 为 0/1；`quality` 为 `1..100`；`fps=0` 跟随源相机，`1..100` 指定输出帧率。

抽帧按 `capture_ns` 计算：距上一帧发布不足 `1e9 / fps` ns 的原始帧只更新 `processed`。`CAM_INIT_OK` 返回实际生效配置。默认宽度不超过 640 的等比降采样、彩色、质量 80、FPS 跟随源相机。非法参数返回 `BAD_CONFIG` 并保持连接；成功调用后旧帧作废。envconfig 的 `jpeg_quality_cap` 与请求质量取较小值。

`c_api_fb_init` 在 `width > 0 && height > 0` 时以 `fps=0` 发送 `CAM_INIT`；配置错误延迟到 `c_api_get_fb` 返回对应错误码。直接用 `sim_api_cam_init` 或协议可指定 `fps`。

### PUT_PROC

下位机可将处理后的 JPEG 推回，服务端保存最新一帧，不落盘，复位时清空。24 字节头：`fmt=1`，`width`/`height` 与 JPEG 一致且在源分辨率内，`mode` 与分量数一致，单帧不超过 512 KiB；非法数据返回 `BAD_IMAGE`。

网页 Algo View 读取 `/s/<sid>/user.mjpg`；`/s/<sid>/user/state` 返回 `has_signal`、`connected`、`age_ms`、`timeout_ms`、`seq`、`width`、`height`、`mode`、`fps`。从未推送、超过 `FOGSIM_ALGO_TIMEOUT_MS` 无新帧或连接断开时显示 NO SIGNAL。

## 使用示例

```c
#include "c_api.h"

int main(void) {
  c_api_sim_config_t cfg = {0};
  cfg.timeout_s = 2;
  c_api_motor_param_t motor_p = {&cfg};
  c_api_motor_runtime_t motor_r;
  c_api_motor_handle_t motor_h;
  c_api_fb_param_t fb_p = {0};
  c_api_fb_runtime_t fb_r = {0};
  c_api_fb_handle_t fb_h;
  uint8_t jpeg[2 * 1024 * 1024];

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
    /* fb_r.buf[0..fb_r.bytes] 为 JPEG */
  }
  return 0;
}
```

```python
from user.api import py_api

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
if py_api.c_api_get_fb(fb_h) == py_api.ERR_OK:
    jpeg = bytes(fb_r.buf[:fb_r.bytes])
```

空配置自动读取 `FOGSIM_API_SOCK` / `FOGSIM_SESSION`。

## 服务器编译约定

会话页面的“代码上传与编译”面板支持单个源码文件或压缩包（zip、tar、tar.gz、tgz、tar.bz2、tar.xz）。上传覆盖已有代码，之后点击“编译”构建，再点击“运行程序”运行。编译在沙箱中执行，输出写入 `compile.log`。

构建配置按以下优先级识别：

1. `fogsim.json`：指定 `language`、`build` 命令列表和 `run` 命令，例如：

   ```json
   {
     "language": "cpp",
     "build": ["cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release", "cmake --build build -j2"],
     "run": "./build/car"
   }
   ```

2. `build.sh` / `run.sh`：使用 `bash build.sh` 构建、`bash run.sh` 运行。
3. `CMakeLists.txt`：CMake + Ninja 构建，在 `build/` 中查找可执行文件；多个可执行文件时在 `fogsim.json` 的 `run` 或 `run.sh` 指定。
4. `Makefile` / `makefile` / `GNUmakefile`：`make -j2`，构建后查找单个 ELF 可执行文件。
5. 单个 `.c` / `.cpp` / `.py`：C/C++ 编译到 `build/<stem>` 并链接预编译 SDK，Python 直接执行。

编译和运行环境提供：

```text
FOGSIM_SDK_DIR=/opt/fogsim
FOGSIM_INCLUDE_DIR=/opt/fogsim/include
FOGSIM_LIB_DIR=/opt/fogsim/lib
C_INCLUDE_PATH / CPLUS_INCLUDE_PATH
LIBRARY_PATH
LD_LIBRARY_PATH
PYTHONPATH=/opt/fogsim/python:/workspace
SIM_API_LIB=/opt/fogsim/lib/libsim_api.so
```

C/C++ 预编译库为 `libfogsim_c_api.a` 与 `libsim_api.{a,so}`；Python 可直接 `from user.api import py_api`。

程序用 `printf` + `fflush(stdout)` 或 `print(..., flush=True)` 输出，内容进入 `controller.log` 与只读 shell。

## 示例程序

- `examples/py/lap_demo.py`：Python 跑圈示例，需要 `opencv-python` 和 `numpy`。
- `examples/py/upload_verify.py`：最小验证程序，检查 py_api 连接、舵机与 IMU。
- `examples/py/headless_agent.py`：headless HTTP agent 客户端示例。
- `examples/c/lap_demo.c`：C99 跑圈示例，JPEG 解码用 `stb_image.h`，调试叠图编码用 `fogsim_jpeg.h`，默认包含 `national2025_route.h`。
- `examples/lap_demo_c_upload.zip`：C 示例上传包，内容与 `examples/c/` 一致。重新打包可在 `user/examples/c` 执行：

  ```bash
  python3 -m zipfile -c ../lap_demo_c_upload.zip fogsim.json lap_demo.c stb_image.h fogsim_jpeg.h national2025_route.h
  ```

Python 示例可在会话内部直接运行：

```bash
python3 user/examples/py/lap_demo.py
python3 user/examples/py/lap_demo.py /dev/shm/fogsim/<sid>/api.sock <sid>
```

网页上传时，Python 示例上传单文件 `user/examples/py/lap_demo.py`，C 示例上传 `user/examples/lap_demo_c_upload.zip`；上传后点击“编译”，再点击“运行程序”。C 示例的 `fogsim.json` 运行命令为 `./build/lap_demo --speed 2.0 --timeout 45`，加 `--local` 使用相机局部跟踪模式。

可选参数：`--speed`（默认 2.0 m/s）、`--lateral-accel`（默认 12.0）、`--max-servo`（默认 45°）、`--timeout`（默认 60 秒）、`--no-proc`、`--proc-every`、`--debug`。

C 版本地编译：

```bash
gcc -O2 -std=c99 -Wall -Wextra -DC_API_BACKEND_SIM \
    -Iuser/api/c_api -Iuser/api/sim_api \
    user/examples/c/lap_demo.c user/api/c_api/sim/c_api_sim.c \
    user/api/sim_api/sim_api.c -pthread -o lap_demo -lm
./lap_demo --speed 2.0 --timeout 45
./lap_demo --local --speed 1.5 --timeout 30
```

默认沿 `national2025_route.h` 跑完整路线（约 39.2 m，理想环境约 26 秒）；`--local` 使用相机局部跟踪。程序结束时舵机和电机归零。

## 路线头文件

`/worlds` 页面的“生成头文件”按钮或 `/worlds/<world>/route.h` 导出 `<world>_route.h`，包含固定符号：

```c
#include "<world>_route.h"

int n = FOGSIM_ROUTE_N;
float x = FOGSIM_ROUTE_X[i];
float y = FOGSIM_ROUTE_Y[i];
FOGSIM_ROUTE_NAME;
FOGSIM_ROUTE_LENGTH_M;
FOGSIM_ROUTE_CLOSED;
```

`FOGSIM_ROUTE_*` 为固定宏名，同一程序只包含一份路线头文件。`lap_demo.c` 默认使用内置 `national2025_route.h`，替换路线时指定头文件目录与宏：

```bash
gcc -O2 -std=c99 -Wall -Wextra -DC_API_BACKEND_SIM \
    -Iuser/api/c_api -Iuser/api/sim_api -I/path/to/route_header \
    -DFOGSIM_ROUTE_HEADER='"myworld_route.h"' \
    user/examples/c/lap_demo.c user/api/c_api/sim/c_api_sim.c \
    user/api/sim_api/sim_api.c -pthread -o lap_demo -lm
```

路线点按行驶顺序排列，使用 World 的 2D 坐标。换赛道时需按实际 `world.json` 调整 `lap_demo.c` 中 `route_init` 的起始朝向和障碍物位置。

跑圈前在网页创建 `national2025` + `demo_car` 会话并等待状态变为 `running`。Envconfig 留空为理想环境，`foggy_demo` 带雾和噪声。会话内部程序通过 `FOGSIM_API_SOCK` 连接；外部板卡在会话页读取 `API` 与 `Token`，或设置 `FOGSIM_API_SOCK=tcp://<host>:31000` 和 `FOGSIM_SESSION=<token>`。
