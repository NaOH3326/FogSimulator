# FogSim 下位机接口 SDK（`user/`，协议 v2）

这是面向下位机/算法工程的独立接口目录，不依赖 `client/` 或仓库其余
Python/C++ 源码。

```text
user/
  fogsim_api.h      # C99 单头文件（POSIX socket，零依赖；可直接拷到目标板工程）
  fogsim_api.py     # Python 标准库镜像
  stb_image.h       # C 示例解码 JPEG 用（公共领域，也可替换为 libjpeg-turbo）
  README.md
```

`client/fogsim_client.{h,py}` 保留为兼容 shim，实际实现都收口到本目录。

---

## 1. 设计原则：只返回真实相机会产生的画面

- `GET_FB` 返回**真实摄像头 JPEG**：来自 Webots Camera 渲染的环境画面（雾/光照由
  envconfig 物理渲染），再加 `cam_init` 配置的分辨率/灰度/JPEG 质量和 envconfig
  相机传感器扰动（曝光/噪声/模糊/丢帧等）。
- 服务器**不会**返回 OSD、`fog_polygons` 白块、真值/调试叠层等真实摄像头不存在的东西。
- 旧的 `fog_polygons` / `osd` 字段不再进入 Camera View / GET_FB；如有需要只可作为
  Web 侧独立调试层，永不会出现在 API 相机帧。
- 下位机处理结果回传（`PUT_PROC`）是**完全可选的调试通道**，不推也能正常控制。

---

## 2. 协议 v2 摘要

- TCP 固定端口 `31000`；小端帧：`[u8 type][u8 rsv×3][u32 payload_len][payload]`。
- 连接后发送 `HELLO(proto_ver=2, token)` → 空 `HELLO_OK`；v1 客户端会收到
  `ERROR BAD_VERSION`。同一 token 同时只允许一条 TCP 连接。
- 消息表：

| type | 方向 | 名称 | payload |
|---|---|---|---|
| `0x00` | C→S / S→C | `HELLO` / `HELLO_OK` | `u8 ver=2, u8 len, token` / 空 |
| `0x01` | C→S | `SET_SERVO` | `f32 servo_deg` |
| `0x02` | C→S | `SET_MOTORSPEED` | `f32 left_mps, f32 right_mps` |
| `0x10` | C→S | `GET_FB` | 空；返回 `0x81` |
| `0x11` | C→S | `GET_IMU` | 空；返回 `0x82` |
| `0x12` | C→S | `CAM_INIT` | `u16 w, u16 h, u8 gray(0彩/1灰), u8 quality(1..100), u16 rsv`（8B） |
| `0x92` | S→C | `CAM_INIT_OK` | 同上 8B（实际生效配置） |
| `0x13` | C→S | `PUT_PROC` | 24B 头 + JPEG（**无 ACK**，latest-wins） |
| `0x81` | S→C | `FB` | 24B 头 + JPEG（`format=1` 固定） |
| `0x82` | S→C | `IMU` | `f32 ax,ay,az,gx,gy,gz; u64 ts_ns`（32B） |
| `0x8F` | S→C | `ERROR` | ASCII：`BAD_TOKEN` / `BAD_VERSION` / `NOT_READY` / `BUSY` / `NO_FRAME` / `BAD_LEN` / `BAD_STATE` / `UNKNOWN_TYPE` / `BAD_CONFIG` / `BAD_IMAGE` |

### FB 24 字节头（packed，capture_ns 在偏移 12）

```text
u32 seq          // 帧序号（reset 后归零）
u16 width        // 输出宽
u16 height       // 输出高
u8  format       // 1 = JPEG
u8  mode         // 0 = 彩色，1 = 灰度
u8  quality      // 实际 JPEG 质量（受 envconfig cap 影响）
u8  rsv
u64 capture_ns   // 捕获时刻仿真时间 ns
u32 bytes        // JPEG 字节数
JPEG bytes[bytes]
```

24 字节头布局与 v1 相同，只是原 `format/rsv` 字段正式启用。

### `CAM_INIT` 语义与限制

- 配置下位机 `GET_FB` 的输出：宽高为偶数、均 ≥32、不超过源渲染分辨率；
  **宽高比必须与相机渲染源一致**（如 1280×720 → 320×180 / 640×360 / 960×540 等），
  不允许拉伸改变 FOV。
- `gray=0` 彩色 / `gray=1` 灰度；`quality ∈ [1,100]`。
- 未调用 `CAM_INIT` 时默认：宽度不超过 640 的等比降采样（1280×720 → 640×360）、
  彩色、q80。
- 非法参数返回 `ERROR BAD_CONFIG` 且**保持连接**；合法调用会立即失效旧 FB，短暂
  `NO_FRAME` 后返回新配置帧。
- envconfig 的 `camera.jpeg_quality_cap` 会与 `quality` 取较小值。

### 可选回传通道 `PUT_PROC` 与 NO SIGNAL

- 下位机 pull JPEG → 本地二值化/搜线/画框 → 如愿意，用 JPEG 编码处理结果后通过
  `PUT_PROC` 推回；服务器原样保存最新帧，不改写、不加叠加、不落盘；reset 清空。
- 头字段：`fmt` 必须为 1；`width/height` 必须与 JPEG SOF 一致且在源分辨率内；
  `mode` 与 JPEG 分量数一致（灰=1、彩=3）；单帧 ≤512 KiB。
- 反例返回 `ERROR BAD_IMAGE` 并保持连接；畸形/超长帧按 `BAD_LEN` 关闭连接。
- Web 会话页第三视图 **下位机回传 / Algo View**：
  - `GET /s/<token>/user.mjpg`：透传回传 JPEG（无二次编码）；
  - `GET /s/<token>/user/state`：`has_signal, connected, age_ms, timeout_ms, seq,
    width, height, mode, fps`；
  - 从未推过、超过 `FOGSIM_ALGO_TIMEOUT_MS`（默认 1000ms）未推、或 TCP 断开时显示
    **NO SIGNAL**；恢复推流自动恢复。服务器不会生成占位图。

---

## 3. C99 用法（`user/fogsim_api.h`）

```c
#include "fogsim_api.h"

fogsim_device dev;
memset(&dev, 0, sizeof(dev));
dev.fd = -1;

if (fogsim_dev_connect(&dev, "192.168.1.10", 31000, "mytoken") != 0) { /* retry NOT_READY */ }

fogsim_cam_config cfg;
fogsim_cam_init(&dev, 320, 180, 0 /*gray*/, 80, &cfg);

uint8_t jpeg[2 * 1024 * 1024];
fogsim_frame_meta meta;
if (fogsim_get_framebuffer(&dev, jpeg, sizeof(jpeg), &meta) == 0) {
  /* decode meta.bytes of JPEG with your decoder (see examples) */
}

fogsim_set_servo(&dev, 0.0f);
fogsim_set_motorspeed(&dev, 0.5f, 0.5f);

/* optional debug upload, e.g. jpeg points to processed image */
fogsim_send_processed(&dev, w, h, gray, jpeg, len);

fogsim_imu imu;
fogsim_get_imu(&dev, &imu);
fogsim_close(&dev);
```

`fogsim_fb_meta` / `fogsim_client` / `fogsim_connect` / `fogsim_get_framebuffer`
是兼容别名，新工程建议使用 `fogsim_device` / `fogsim_dev_connect` 等新名字。

C 示例（`client/examples/line_follow.c`）用 `stb_image.h` 解码 JPEG：

```bash
gcc -std=c99 -O2 -Wall -Wextra client/examples/line_follow.c -o line_follow -lm
./line_follow <host> 31000 <token>
```

---

## 4. Python 用法（`user/fogsim_api.py`）

```python
import cv2, numpy as np
from user.fogsim_api import FogSimDevice

dev = FogSimDevice()
dev.connect("127.0.0.1", 31000, "mytoken")
print(dev.cam_init(320, 180, gray=False, quality=80))  # (320, 180, 0, 80)

meta, jpeg = dev.get_framebuffer()
img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)

# optional debug return image (binary/gray JPEG)
vis = cv2.cvtColor(cv2.threshold(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), 90, 255,
                                 cv2.THRESH_BINARY)[1], cv2.COLOR_GRAY2BGR)
ok, enc = cv2.imencode(".jpg", vis)
dev.send_processed(enc.tobytes(), width=meta.width, height=meta.height, gray=False)

dev.set_servo(0.0)
dev.set_motorspeed(0.5, 0.5)
print(dev.get_imu())
dev.close()
```

也可以继续 `from client.fogsim_client import FogSimClient`（兼容 shim）。
示例：`client/examples/line_follow.py`、`client/examples/lap_demo.py`
（JPEG 解码使用 OpenCV）；`line_follow.py` 还会把二值化结果通过 `PUT_PROC`
推到 Algo View。

---

## 5. 带宽参考

| 配置 | JPEG/帧 | @30fps |
|---|---|---|
| 640×480 彩色 q80 | 约 25–50 KB | 约 0.8–1.5 MB/s（约 6–12 Mbps） |
| 320×180 灰度 q80 | 约 5–15 KB | 约 0.2–0.5 MB/s |
| 旧 RGB888 640×480 | 921.6 KB | 约 27.6 MB/s（约 220 Mbps） |

网络侧不再传 RGB888；内部共享内存仍保留 raw BGRA 供后处理，属于本地 tmpfs，不占网络。
