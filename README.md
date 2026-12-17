# FogSim v2

FogSim 是一个基于 Webots 的雾天智能车仿真平台：浏览器里启动会话、观看自由相机与**真实相机 JPEG 画面**，下位机通过固定端口 TCP API（协议 v2，只返回真实相机画面）控制小车、读取 JPEG 相机帧与 IMU，可以可选地回传处理后的调试图像；环境与传感器扰动通过 `envconfig` 配置（默认理想世界）；支持 AMD/Intel 核显硬件渲染（VirtualGL/EGL），无 GPU 时自动回退软件渲染。

> designed by **钠的水溶液**

本仓库同时内置一张按 2025 全国大学生智能车竞赛完全模型组预赛赛道简化的演示赛道（`national2025`，环岛已简化/删除）以及一个可直接调用 API 跑完一圈的独立演示程序。

---

## 1. 快速开始

依赖：Docker + Docker Compose（镜像内含 Webots R2025a、Xvfb、Python 依赖）。

```bash
# 在仓库根目录（CPU 软件渲染）
docker compose up -d --build

# 或者启用 AMD/Intel 核显硬件渲染（挂载 /dev/dri + VirtualGL/EGL）
docker compose -f compose.yaml -f compose.gpu.yaml up -d --build
# 强制软件渲染：FOGSIM_RENDERER=software docker compose up -d

# 浏览器打开
# http://localhost:8000        （若 host 8000 被占用：FOGSIM_WEB_PORT=18000 docker compose up -d）
# API 网关固定端口：31000       （host 冲突可设 FOGSIM_API_HOST_PORT=...）
```

容器入口会按 `FOGSIM_UID/FOGSIM_GID`（默认 `1000:1000`）修正 `./data` 属主后降权运行，宿主机可直接管理 `data/` 下日志与目录；如宿主 UID 不同可 `UID=$(id -u) GID=$(id -g) docker compose up -d`。

默认密码由 `compose.yaml` 的 `FOGSIM_PASSWORD` 指定（默认 `team-password`）。登录后：

1. 在首页选择 World（如 `demo` 或 `national2025`）、Vehicle（`demo_car`）、可选 Envconfig（不选 = 理想世界），填写 Token（`[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`），点击 **Start**。
2. 等待状态变为 `running`，会话页会显示 **API 地址、Token、Envconfig、渲染器、日志链接**。
3. 页面中的视图**上下排列**并占满内容区宽度（最大 1280px）：
   - **Free View**（1280×720）：自由相机。左键拖动环绕、右键拖动平移、滚轮缩放；**不受 envconfig 雾影响**，拉远/调试始终清晰。
   - **Camera View**（1280×720）：真实车载相机画面（`GET_FB` JPEG 同源，不含 OSD/白雾块；envconfig 雾/相机扰动在 worker 后处理施加，光照/天空走 Webots 物理渲染）。
   - **下位机回传 / Algo View**：固定 16:9 带边框视频框位，下位机可选 `PUT_PROC` 推回的 JPEG（二值化/搜线等调试图）；未推、停止推流超过 `FOGSIM_ALGO_TIMEOUT_MS` 或断连时框内居中显示 **NO SIGNAL**，服务器不伪造占位图。
4. 会话操作：`Pause` / `Resume` / `Reset`（车辆复位到起点，清空 FB/回传槽）/ `Stop`。会话列表支持删除：终态记录显示 **Delete**（含日志/目录清理），活跃会话需 **Stop & Delete**；还有 **Clear finished** 批量清理。日志：`worker.log`、`webots.log`，会话信息：`session.json`。

常用环境变量（`compose.yaml`）：

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `FOGSIM_PASSWORD` | Web 登录密码 | `team-password` |
| `FOGSIM_WEB_PORT` | 宿主机映射到容器 8000 的端口 | `8000` |
| `FOGSIM_API_HOST_PORT` | 宿主机映射到容器 31000 的端口 | `31000` |
| `WEBOTS_MODE` | `realtime` / `fast` | `realtime` |
| `MAX_SESSIONS` | 并发会话软上限，0 不限 | `0` |
| `FOGSIM_START_TIMEOUT` | 会话启动超时（秒） | `45` |
| `FOGSIM_UID` / `FOGSIM_GID` | 容器内运行身份/数据属主 | `1000` |
| `FOGSIM_RENDERER` | `auto` / `hardware` / `software`（无 GPU 自动回退） | `auto` |
| `FOGSIM_MJPEG_QUALITY` | Web MJPEG 质量（1..100；相机还受 envconfig cap 限制） | `88` |
| `FOGSIM_ALGO_TIMEOUT_MS` | 下位机回传无新帧超时，超时显示 NO SIGNAL | `1000` |

硬件渲染说明：`compose.gpu.yaml` 映射 `/dev/dri`，worker 通过 VirtualGL `vglrun -d egl` + Mesa EGL 在核显上渲染 Webots；启动时若 `vglrun` 或可写 render node 不可用会自动回退 `LIBGL_ALWAYS_SOFTWARE=1`。实际 renderer 记录在 `session.json` / `worker.log` 并显示在会话状态栏。若 render node 非全局可读，可在 overlay 中为容器添加 `group_add`（宿主机 render/video GID）。

运行时数据在 `./data`（bind mount）：

```text
data/
├─ fogsim.db                 # 会话状态（SQLite）
├─ worlds/<name>/{world.json,track.png}
├─ vehicles/<name>.json
├─ envconfigs/<name>.json    # 环境/传感器扰动配置（可选）
└─ sessions/<sid>/           # 会话快照 world/vehicle/envconfig.json、world.wbt、scene.txt、日志
/dev/shm/fogsim/<sid>/state.bin   # tmpfs 共享状态缓冲区（ABI v2，~24MB/会话）
```

首次启动会自动从 `worlds_sample/`、`vehicles_sample/`、`envconfigs_sample/` 补全缺失的内置样例（不会覆盖同名自定义文件；样例 `foggy_demo` 演示雾/光照/相机/IMU 扰动）。

---

## 2. 内置赛道与车辆

### 2.1 `demo`

最小示例：6.0 m × 4.0 m 直线/弯道，带两个障碍物，适合快速验证接口；旧 `track.fog_polygons` 字段保留仅为兼容旧文件，不再产生相机白块（雾请用 envconfig）。

### 2.2 `national2025`（按 2025 智能车预赛赛道简化）

- 尺寸：`7.416 m × 5.235 m`，赛道中心线宽 `0.50 m`，总长约 17.5 m。
- 按原图保留了：底部起跑/斑马线直道、左下弯与左侧斜向爬升、顶部左大弯、中部内凹谷、右侧回环、右下/中下波浪弯。
- **环岛、停车区、充电停车场等复杂分支已删除或简化**，所有圆角半径 ≥ 0.82 m，适配 `demo_car`（轴距 0.40 m，最大前轮转角 0.50 rad）。
- `track.png`：浅灰路面（~205）+ 深色边界线（~35）+ 起终点黑白格斑马线；图像上方 = 2D 世界 +y，右方 = 2D 世界 +x。
- 生成脚本可复现/调整：

```bash
python3 tools/gen_track.py --write
# 输出 worlds_sample/national2025/{track.png,world.json}
```

### 2.3 `demo_car`

- **科技感外观模型**：石墨色底盘、金属蓝装甲壳、半透明座舱、青色 LED 灯带（前灯/侧裙/尾灯）、车顶 LiDAR 转塔、后扰流板、相机吊舱，以及金属轮辋 + 霓虹轮毂 + 合金辐条车轮（全部为纯视觉几何，不改变碰撞/质量/转动惯量）。
- **前轮阿克曼转向**：前轮为 `Hinge2Joint`（绕 +Y 转向 + 绕 +Z 滚动），后轮为 `HingeJoint`；`car_bridge` 将舵机模型给出的中心转角按轴距/轮距换算成左右前轮不同转角（内轮转得更多，负方向盘对称），`scene.txt` 的 `motor` 行携带 `wheelbase`/`track`，`steering_limit` 逐轮限幅。四轮均有 `RotationalMotor`。

vehicle.json 主要字段：

- `vehicle.wheelbase_m / track_width_m / wheel_radius_m / wheel_width_m / wheel_mass_kg`
- `vehicle.physics`: `mass_kg`、`body_size_m: [长, 宽, 高]`、`ground_clearance_m`、`tire_friction`、`steering_limit_rad`、`self_collision`
- `vehicle.servo_calibration`: `[[servo_deg, wheel_rad], ...]`，`servo_deg` 域做死区/一阶/限速，最后映射到前轮转角；`wheel_rad > 0` 为左转
- `actuators.servo`: `tau_s`、`max_rate_deg_s`、`deadband_deg`、`latency_s`
- `actuators.motor`: `tau_s`、`max_accel_mps2`、`max_speed_mps`
- `sensors.camera`: `width/height/fov_deg/fps/mount{x_m,y_m,z_m,pitch_deg}`（安装点必须在底盘盒外）
- `sensors.imu`: 噪声与固定偏置；`osd`: 旧字段（已废弃，不再进入相机/API 输出）。相机默认渲染分辨率 `1280×720`


### 2.4 Envconfig（环境/传感器扰动，默认理想世界）

- 文件：`data/envconfigs/<name>.json`，Web `/envconfigs` 提供**可视化扰动编辑器**：每个数值参数都是滑条 + 数字输入框双向同步，支持从现有 Envconfig 一键载入（默认可用 `foggy_demo`）、Ideal 重置、实时 JSON 预览、保存/覆盖；也保留 JSON 上传。启动会话时下拉选择，**不选 = 内置 ideal（全部无额外扰动）**。会话目录保存解析后的 `envconfig.json` 快照，`session.json` 记录名称。
- 扰动叠加在车辆自身基线（`vehicle.sensors.imu` 噪声/偏置）之上，不覆盖；固定 `seed` 保证可复现；reset 会重置 envconfig 的随机漂移状态（车辆 IMU RNG 保持既有 reset 不重播种语义）。内置样例 `envconfigs_sample/foggy_demo.json` 是当前端到端测试预设（雾 vis=4.5m、曝光 -0.35 EV、相机 blur=0.6 / noise=4 / dropout=2% / qcap=80、IMU 噪声与尺度误差/漂移）。跑圈端到端测试用例见 §4 `lap_demo.py`。
- Schema（字段均可选，缺省 = 0/关闭，作用同上）：

| 区块 | 字段 |
| --- | --- |
| 顶层 | `schema_version: 1`、`id`、`description`、`seed` |
| `fog` | `enabled`、`visibility_m`、`color_rgb[3]`、`fog_type`（`LINEAR`/`EXPONENTIAL`/`EXPONENTIAL2`）→ 车载相机后处理距离雾（按地面交点近似深度，Free View 不受影响） |
| `lighting` | `exposure_ev`、`sky_color[3]`、`directional_intensity`、`directional_color[3]`、`tint_rgb[3]`、`flicker_hz`、`flicker_depth` |
| `camera` | `exposure_ev`、`gamma`、`blur_sigma_px`、`motion_blur_length_px`、`motion_blur_angle_deg`、`noise_gaussian_sigma`、`salt_pepper_prob`、`jpeg_quality_cap`、`dropout_prob`、`latency_ms` |
| `imu` | `extra_accel_noise`、`extra_gyro_noise`、`bias_walk_accel[3]`、`bias_walk_gyro[3]`、`scale_error[6]`、`dropout_prob`、`latency_ms` |

- 落点：`lighting` 静态部分注入 Webots `Background`/`DirectionalLight`；`fog` 与 `camera`/`lighting` 动态扰动均在 worker 相机管线按固定种子/帧序号施加（对 `GET_FB` 与 Web Camera View 一致生效，Free View 保持干净），雾先按相机射线-地面距离掺入再依次做 dropout/曝光/flicker/tint/gamma/模糊/噪声；`jpeg_quality_cap` 与 `cam_init.quality` 取较小值；`imu` 扰动由 `car_bridge` 按 `scene.txt` 的 `env_imu` 行叠加（额外白噪、尺度误差、bias 随机游走、丢样）。
- `latency_ms` 字段已进入 schema/校验，真实延迟队列留待后续阶段；当前不施加额外延迟。
- 旧的 `track.fog_polygons`（整帧涂白）与 `vehicle.osd` 不再进入相机/API 输出（已废弃；world/vehicle 校验仍兼容旧文件）。

---

## 3. TCP API 与下位机接口（协议 v2）

- 地址：`<host>:31000`（compose 中容器端口固定 31000；host 映射可用 `FOGSIM_API_HOST_PORT` 覆盖）。
- 协议：little-endian 帧 `[u8 type][u8 rsv×3][u32 payload_len][payload]`；**`HELLO` 必须 `proto_ver=2`**（旧 v1 返回 `BAD_VERSION`）。同一 token 同一时刻只允许一个 TCP 连接。
- **`GET_FB` 固定返回 JPEG（真实相机画面）**：24 字节 packed 头（`seq,width,height,format=1,mode,quality,rsv,capture_ns,bytes`）+ JPEG；不再传 RGB888，也不含 OSD/白雾块/模拟器叠层。
- **`CAM_INIT`（`0x12`）**：`u16 width, u16 height, u8 mode(0彩/1灰), u8 quality(1..100), u16 rsv` → `CAM_INIT_OK`（`0x92`）；尺寸需偶数、≥32、不超源分辨率且保持宽高比；非法参数返回 `ERROR BAD_CONFIG` 且保持连接；未调用时默认宽度≤640 等比降采样、彩色、q80。
- **`PUT_PROC`（`0x13`，可选调试回传）**：下位机把处理后的 JPEG（如二值化/搜线图）用 24 字节头 + JPEG 推回；无 ACK、latest-wins、不改写原图；非法图返回 `BAD_IMAGE` 且保持连接；reset 清空。Web 第三视图 `/s/<token>/user.mjpg` 透传，`/s/<token>/user/state` 提供 `has_signal/connected/age_ms/timeout_ms/seq/width/height/mode/fps`；未推、超过 `FOGSIM_ALGO_TIMEOUT_MS` 或断连显示 **NO SIGNAL**。
- 控制：`SET_SERVO(f32 deg)`、`SET_MOTORSPEED(f32 left_mps, f32 right_mps)`（无 ack）；读取：`GET_IMU` 返回 6 个 float（契约 FLU 系 accel/gyro）+ `ts_ns`。
- **下位机 SDK 在 `user/`**：`user/fogsim_api.h`（C99 单头、POSIX、零依赖）、`user/fogsim_api.py`（标准库镜像）、`user/stb_image.h`、完整说明见 `user/README.md`。`client/fogsim_client.{h,py}` 保留为兼容 shim。
- 错误文本：`BAD_TOKEN`、`BAD_VERSION`、`NOT_READY`、`BUSY`、`NO_FRAME`、`BAD_LEN`、`BAD_STATE`、`UNKNOWN_TYPE`、`BAD_CONFIG`、`BAD_IMAGE`。

最小 Python 示例（JPEG 解码用 OpenCV；下位机工程也可只用标准库接收 JPEG）：

```python
import cv2, numpy as np
from user.fogsim_api import FogSimDevice

dev = FogSimDevice()
dev.connect("127.0.0.1", 31000, "mytoken")
print(dev.cam_init(320, 180, gray=False, quality=80))  # (320, 180, 0, 80)
meta, jpeg = dev.get_framebuffer()
img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
dev.set_servo(0.0)
dev.set_motorspeed(0.5, 0.5)
# 可选：把处理后的 JPEG 推回 Algo View（无 ACK）
# ok, enc = cv2.imencode(".jpg", processed); dev.send_processed(enc.tobytes())
imu = dev.get_imu()
dev.set_motorspeed(0.0, 0.0)
dev.close()
```

C 示例（`line_follow.c` 用 `user/stb_image.h` 解码 JPEG，链接需 `-lm`）：

```bash
gcc -O2 -std=c99 -Wall -Wextra client/examples/line_follow.c -o line_follow -lm
./line_follow <host> 31000 <token>
```

---

## 4. 独立演示：调用 API 跑一圈 `national2025`

`client/examples/lap_demo.py` 是独立 Python 程序（依赖 `opencv-python`、`numpy` + 本仓库客户端 shim），不需要在容器内运行；它会调用 `cam_init(640, 360)` 并把 `GET_FB` 的 JPEG 解码回 RGB 做车道识别：

```bash
python3 client/examples/lap_demo.py <host> 31000 <token>
```

可选参数：

```text
--speed MPS       目标速度，默认 0.55 m/s（弯道自动减速）
--max-servo DEG   舵机限幅，默认 40°
--timeout SEC     超时，默认 90 s
--debug           打印每帧诊断（cx / err / servo / finish score）
```

工作方式：

1. 对解码后的相机 RGB 画面做颜色分层：路面灰蓝（RGB≈166,173,181）、赛道外亮灰（≈186,193,201）、深色边界线（<120）。
2. 在画面下半部按行找最长路面带并取中点，按“越远行权重越大”加权得到带前视的横向误差；误差经 PD 映射到 `servo_deg`，弯道降速。
3. 检测起终点斑马线：赛道内部出现大比例深色条块时判定过线；启动先驶离起点后进入待触发状态，再次检测到斑马线即完成一圈并自动停车。
4. 实测在 `national2025` + `demo_car` 上约 35 s 完成一圈（默认参数）。

操作步骤：

1. Web 页面用 `world=national2025`、`vehicle=demo_car`、token（例如 `lapdemo`）启动会话，等待 `running`；Envconfig 留空为理想世界，选择 `foggy_demo` 可测试雾/噪声/模糊下的跑圈。
2. 运行上面的命令（容器部署时 host 填 `127.0.0.1`，端口 31000）。
3. 看到 `LAP COMPLETE in ...s` 即完成；程序退出前会发送零速、零舵角。硬件渲染下实测约 31–32 s（FogSim v2.1 + 阿克曼转向模型）。

也可以直接使用 `client/examples/line_follow.py` 做常速巡线，或参考 `client/README.md` 编写自己的 C/Python 控制程序。

---

## 5. 坐标与物理约定（写算法时注意）

- 世界：`WorldInfo.coordinateSystem "EUN"`，Y 向上；2D 赛道坐标 `(x, y)` → Webots `(x, 0, -y)`。
- 车辆契约系 FLU：`x` 前、`y` 左、`z` 上；`yaw=0` 朝 Webots +X；正 yaw 左转。
- 相机：默认渲染 1280×720（或 vehicle 配置），水平 FOV `fov_deg`；图像左 = 车辆左，图像上 = 车辆上。Webots Camera 节点已加 `Rx(-90°)` 基准朝向。下位机 `GET_FB` 默认 640×360 JPEG，可通过 `CAM_INIT` 调整为保持宽高比的其他分辨率/灰度。
- 转向：`servo_deg > 0`（经标定表后 `wheel_rad > 0`）= 左转；电机输入 `mps`，前进为负角速度内部实现。
- IMU：静止重力在契约 `z` 轴约 +9.81；`gx,gy,gz` 为角速度（左转为正 `gz`）。
- 地面 `Plane` 与柱状障碍 `Cylinder` 均已按 EUN 世界做 `Rx(-90°)` 放置；不要再移除这些旋转。

---

## 6. 测试与维护

```bash
# 本地单元测试（无 Webots 时集成测试自动 skip）
.venv/bin/python -m pytest -q

# 容器内全部测试（含真实 Webots 集成）
docker compose exec -T fogsim pytest -q

# 仅真实 Webots 集成测试
FOGSIM_RUN_WEBOTS=1 docker compose exec -T fogsim pytest -q -m integration

# 启用 GPU 叠加后检查渲染器（session.json / worker.log 会记录 hardware/software）
docker compose -f compose.yaml -f compose.gpu.yaml up -d --build
```

- 生成/重建赛道：`python3 tools/gen_track.py --write`
- 重新构建镜像：`docker compose up -d --build`
- 查看会话日志：`data/sessions/<sid>/worker.log`、`webots.log`
- 重置运行数据：停止容器后删除 `data/sessions/*` 与 `data/fogsim.db*`（保留 `data/worlds`、`data/vehicles` 中自定义内容）

常见问题：

- `NOT_READY`：会话还在启动，客户端应重试连接。
- `BUSY`：同一 token 已有其他 TCP 连接，断开旧客户端后重连。
- `NO_FRAME`：后处理尚未产出有效帧，稍等重试即可。
- 页面不断跳登录：容器重启后旧会话失效，重新登录并新建会话。
- 浏览器画面黑/卡：查看 `webots.log` 与 `worker.log`，确认宿主端口映射与防火墙。
- 端口冲突：设置 `FOGSIM_WEB_PORT` / `FOGSIM_API_HOST_PORT` 后重启 compose。

---

## 7. 仓库结构

```text
controllers/        car_bridge（车控/传感器/相机采集/env IMU 扰动）、freecam（自由相机/暂停/复位）C++ 控制器
worker/             worldgen（WBT/scene + Fog/Light）、envconfig、state.bin ABI v2、相机管线（真实相机 + cam_init + JPEG）、会话进程
portal/             FastAPI Web/门户、会话删除/数据权限、TCP 网关（协议 v2）、MJPEG/回传视图、envconfig 管理
user/               下位机独立接口 SDK（C99/Python、README、stb_image.h）
client/             兼容 shim、line_follow（JPEG + 可选 PUT_PROC）、lap_demo
tools/              gen_track.py（赛道生成）
worlds_sample/      demo、national2025 赛道样例
vehicles_sample/    demo_car 车辆样例
envconfigs_sample/  foggy_demo 环境/扰动样例
tests/              单元测试、C/C++ 探针、真实 Webots 集成测试
docker/             Dockerfile、entrypoint（UID/GID 降权）、控制器构建
compose.yaml / compose.gpu.yaml   基础部署 / /dev/dri 硬件渲染叠加
DESIGN.md           完整设计文档（§18 为 v2.1 增补）
```

---

FogSim · designed by **钠的水溶液**

