# FogSim v2

FogSim 是一个基于 Webots 的雾天智能车仿真平台：浏览器里启动会话、观看自由相机与**真实相机 JPEG 画面**，下位机通过固定端口 TCP API（协议 v2，只返回真实相机画面）控制小车、读取 JPEG 相机帧与 IMU，可以可选地回传处理后的调试图像；环境与传感器扰动通过 `envconfig` 配置（默认理想世界）；支持 AMD/Intel 核显硬件渲染（VirtualGL/EGL），无 GPU 时自动回退软件渲染。

> designed by **钠的水溶液**

本仓库内置按 2025 全国大学生智能车竞赛完全模型组预赛官方图构建的完整赛道（`national2025`，7.416 m × 5.235 m，含 4 个环岛/回路、斜向停车区、充电停车场、临时停车区与障碍物）以及 Python / C99 两个可直接调用 API 的独立演示程序。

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
4. 会话操作：`Pause` / `Resume` / `Reset`（车辆复位到起点，清空 FB/回传槽）/ `Stop`。会话列表支持删除：终态记录显示 **Delete**（含日志/目录清理），活跃会话需 **Stop & Delete**；还有 **Clear finished** 批量清理。日志：`worker.log`、`webots.log`、`events.log`（行人碰撞事件），会话信息：`session.json`。

常用环境变量（`compose.yaml`）：

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `FOGSIM_PASSWORD` | Web 登录密码 | `team-password` |
| `FOGSIM_WEB_PORT` | 宿主机映射到容器 8000 的端口 | `8000` |
| `FOGSIM_API_HOST_PORT` | 宿主机映射到容器 31000 的端口 | `31000` |
| `WEBOTS_MODE` | `realtime` / `fast` | `realtime` |
| `MAX_SESSIONS` | 并发会话软上限，0 不限 | `0` |
| `FOGSIM_START_TIMEOUT` | 会话启动超时（秒；软件渲染启动可能需 10–35 s） | `120` |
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

首次启动会自动从 `samples/`（`worlds/`、`vehicles/`、`envconfigs/`）补全缺失的内置样例（不覆盖同名已有文件；样例 `foggy_demo` 演示雾/光照/相机/IMU 扰动）。

---

## 2. 内置赛道与车辆

### 2.1 `national2025`（2025 完全模型组预赛完整赛道）

- 尺寸：场地与路面外沿严格按 `7.416 m × 5.235 m`；路面宽度按官方图测得 `0.45 m`（两侧粗边界线中心距）；完整道路网（含支路/环岛）铺装面积约 `16.75 m²`，总长按 58 件套官方图约 `42.0 m`。
- 平台外延：赛道纹理外围再延伸 `2.0 m` 的连续地面（视觉与碰撞体均为 `11.416 m × 9.235 m`），避免赛道边沿紧贴虚空/天空干扰图像识别；Free View 仍以赛道区域为主要视野。
- 几何来源：`tools/assets/national2025_layout.png` 为官方 58 件套预赛赛道图（2000×1366）；`tools/gen_track.py` 自动提取粗黑边界线围成的完整可行驶区域并生成干净纹理，保留原图所有复杂元素：
  - 3 个圆形环岛/回路（左下、中下、右下，R50/R60 圆环转接片）+ 斜向停车区三角岛（共 4 个 off-track 小岛）；
  - 左侧蛇形弯与顶部直道（3×L100 + L69.8）；
  - 斜向停车区分支、顶部充电停车场、右侧临时停车区；
  - 右侧竖道上的 **障碍物**（box `0.14 × 0.24 × 0.15 m`，位于 `(5.742, 3.635)`，贴近左边界，右侧留出约 0.31 m 通道）。
- 起点/斑马线位于底部直道 `(1.867, 0.236)`，车头朝西（`yaw=π`）；方向与官方图一致。
- **完整复杂路线**：`samples/worlds/national2025/route.json`（及 C 头文件 `user/examples/national2025_route.h`）是由 `tools/gen_route.py` 以距离变换加权 A* 生成的闭合路线，全长约 `39.20 m`：依次经过底部直道 → **左下环岛**（顺时针完整绕岛 360°，从直道与圆环的切点进出，轨迹在切点自相交）→ 左侧蛇形弯/顶部直道 → 顶部外圈 R50-90（不抄停车区斜道） → 右侧高架蛇形与障碍物右侧绕行（+0.050 m 偏移） → **右下环岛**（逆时针完整绕岛 360°，同切点进出、轨迹在切点自相交） → 中下交叉回路（按车道中线直行通过：入口引道 → 环岛 → 出口引道，两条对角引道在 X 处交叉、轨迹自相交） → 底部直道回到斑马线。
- `track.png`：浅灰路面（~205）+ 深色边界线（~35）+ 起终点黑白格斑马线；图像上方 = 2D 世界 +y，右方 = 2D 世界 +x。静态障碍由 `world.json` 的 `obstacles` 生成 Webots 3D 实体，纹理中对应位置保持连续路面。
- 生成脚本可复现/调整：

```bash
python3 tools/gen_track.py --write
# 读取 tools/assets/national2025_layout.png
# 输出 samples/worlds/national2025/{track.png,world.json}
python3 tools/gen_route.py --write
# 输出 samples/worlds/national2025/route.json
# 与 user/examples/national2025_route.h
```

### 2.2 `demo_car`（逐飞 C1 车模尺寸）

- **C1 车模实际尺寸**：整车约 `长 200 mm × 宽 180 mm × 高 80 mm`；轮胎直径 `64 mm`、宽 `27 mm`。配置取轴距 `0.132 m`、轮距 `0.153 m`（外侧加 27 mm 轮宽正好 180 mm）、底盘盒 `0.160 × 0.120 × 0.060 m`、离地间隙 `0.020 m`、整备质量 `0.65 kg`。
- **负压抓地假设**：`tire_friction = 10.0`（近似不打滑），电机 `max_accel = 3.0 m/s²`、`max_speed = 3.0 m/s`；`car_bridge` 按阿克曼几何把前轮滚动速度修正为 `后轮速度 / cos(前轮转角)`，避免高抓地时四轮互相卡滞。
- **舵机模型（线性 + 50 Hz 刷新）**：`tau_s = 0`、`deadband_deg = 0`、空载 `max_rate_deg_s = 300`（`0.2 s / 60°`；负载下的 0.4 s/60° 不再使用）、刷新率 `50 Hz`（`car_bridge` 每 20 ms 采样一次目标，按 6°/20 ms 线性移动），Webots 转向关节扭矩按 `20 kgf·cm ≈ 1.96 N·m` 设置。
- **当前默认速度**：巡航 `2.0 m/s`、弯道横向加速度上限 `12.0 m/s²`。
- **舵机映射（估计）**：`±45°` 舵机角映射到中心前轮转角 `±0.45 rad`；阿克曼内轮最大约 `0.59 rad`，逐轮限幅 `steering_limit_rad = 0.60 rad`。
- **相机**：水平 **FOV 120°**，安装高度 **0.20 m**（`z=0.20`），前伸 `x=0.085 m`，向下俯仰 `-5°`（`pitch_deg=-5`，约定正值抬头），分辨率 1280×720@**50fps**（100 Hz 基础步长下 `sample_steps=2`，实际 50 Hz 采样）。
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


### 2.3 World / Vehicle 生成器、世界背景与行人

Web 页 `/worlds`、`/vehicles` 的生成/上传面板默认折叠（`<details>`），点击标题展开；`/envconfigs` 的 Builder 同样默认折叠（列表里点「载入」会自动展开）。

- **World 生成（图像底图）**：上传任意图片并填写整图对应的现实 `width_m / height_m`（>4096 px 自动等比降采样，统一转 `track.png`；带透明通道合成到白底）。画布编辑器可直接可视化放置：
  - **起点**（点击位置 + `yaw_rad`）、**障碍**（`barrel` 桶 / `box` 箱 / `pedestrian` 行人）；
  - **行人移动路径**：选中行人后勾选「移动」，设置 `loop`（循环）/ `patrol`（往返）与 `speed_mps`，再点画布追加 waypoint；
  - **雾区**：依次点击顶点并闭合（强制凸多边形）；**二维码**：点击放置并编辑内容 `content` / 边长 `size_m` / 牌中心高度 `height_m` / 朝向 `yaw_rad`。
  - 表单提交 `world_meta` JSON 与图片，后端统一校验后原子写入 `data/worlds/<name>/`。
  - 也保留「快速形状生成」：`oval` / `stadium` 闭环赛道（灰度路面约定同 `national2025`）。
- **Vehicle 生成**：折叠表单预填 `demo_car` 默认值，可调几何（轴距/轮距/轮径/轮宽）、物理（质量/底盘尺寸/离地间隙/摩擦/转向限幅/自碰撞）、执行器（舵机速率/负载衰减、电机 tau/加速度/最高速）与相机（分辨率/FPS/FOV/安装位姿），生成前走 `validate_vehicle_data`。
- **世界背景主题**：`world.json` 可选 `"background": "default" | "stars" | "solar_system"`（缺省 `default` = envconfig `sky_color` 渐变）。`stars` / `solar_system` 由 `worker/skybox.py` 程序化生成六面 512×512 cubemap（深空星野/银河带；太阳系含太阳、行星与带环行星），`/worlds` 列表每行的下拉框可直接原地切换背景（`POST /worlds/{name}/background`）。
- **行人（动态障碍）**：`obstacles` 类型 `pedestrian`（`id` 必填、`diameter_m`、`height_m`、`mass_kg` 默认 0.5，可选 `motion`: `{mode, speed_mps, waypoints}`）。Webots 中是带 `Physics` 的站立圆柱体 + 人形外观；`freecam` Supervisor 按 waypoint 折线驱动行走（`loop`/`patrol`，确定性），发生碰撞时给其施加速度冲量（车速度×1.2 + 向上 0.6 m/s + 角速度）并释放物理，由 Webots 物理完成击倒/翻滚/滑行；本次会话的碰撞事件写入 `data/sessions/<sid>/events.log`（会话页 Logs 可直接查看，同时输出到 `webots.log`）。`Reset` 会复位所有行人到初始 waypoint/相位并清零速度。静止行人（无 `motion`）同样参与物理碰撞与日志。
- **雾区（`track.fog_polygons`）**：恢复生效且极简实现——相机地面点（车体位姿 + 相机安装偏移）落入任一凸多边形时，整帧直接返回纯白 `(255,255,255)`（能见度视为 0，跳过后续全局雾/扰动计算），Free View 不受影响。
- **二维码（`qr_codes`）**：`worldgen` 用 OpenCV 自带 `QRCodeEncoder` 生成 512×512 PNG（无需额外依赖），在场景中放置竖直二维码标牌（纯视觉，不参与碰撞），相机画面可直接用 `cv2.QRCodeDetector` 识别。

### 2.4 Envconfig（环境/传感器扰动，默认理想世界）

- 文件：`data/envconfigs/<name>.json`，Web `/envconfigs` 提供**可视化扰动编辑器**：每个数值参数都是滑条 + 数字输入框双向同步，支持从现有 Envconfig 一键载入（默认可用 `foggy_demo`）、Ideal 重置、实时 JSON 预览、保存/覆盖；也保留 JSON 上传。启动会话时下拉选择，**不选 = 内置 ideal（全部无额外扰动）**。会话目录保存解析后的 `envconfig.json` 快照，`session.json` 记录名称。
- 扰动叠加在车辆自身基线（`vehicle.sensors.imu` 噪声/偏置）之上，不覆盖；固定 `seed` 保证可复现；reset 会重置 envconfig 的随机漂移状态（车辆 IMU RNG 保持既有 reset 不重播种语义）。内置样例 `samples/envconfigs/foggy_demo.json` 是当前端到端测试预设（雾 vis=4.5m、曝光 -0.35 EV、相机 blur=0.6 / noise=4 / dropout=2% / qcap=80、IMU 噪声与尺度误差/漂移）。跑圈端到端测试用例见 §4 `lap_demo.py`。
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
- `track.fog_polygons` 为「能见度 0」纯白雾区（相机地面点落入即整帧纯白，Free View 不受影响）；`vehicle.osd` 仍已废弃，不进入相机/API/Web Camera View（校验兼容旧文件）。

---

## 3. TCP API 与下位机接口（协议 v2）

- 地址：`<host>:31000`（compose 中容器端口固定 31000；host 映射可用 `FOGSIM_API_HOST_PORT` 覆盖）。
- 协议：little-endian 帧 `[u8 type][u8 rsv×3][u32 payload_len][payload]`；**`HELLO` 必须 `proto_ver=2`**（旧 v1 返回 `BAD_VERSION`）。同一 token 同一时刻只允许一个 TCP 连接。
- **`GET_FB` 固定返回 JPEG（真实相机画面）**：24 字节 packed 头（`seq,width,height,format=1,mode,quality,rsv,capture_ns,bytes`）+ JPEG；不再传 RGB888，也不含 OSD/白雾块/模拟器叠层。
- **`CAM_INIT`（`0x12`）**：`u16 width, u16 height, u8 mode(0彩/1灰), u8 quality(1..100), u16 rsv` → `CAM_INIT_OK`（`0x92`）；尺寸需偶数、≥32、不超源分辨率且保持宽高比；非法参数返回 `ERROR BAD_CONFIG` 且保持连接；未调用时默认宽度≤640 等比降采样、彩色、q80。
- **`PUT_PROC`（`0x13`，可选调试回传）**：下位机把处理后的 JPEG（如二值化/搜线图）用 24 字节头 + JPEG 推回；无 ACK、latest-wins、不改写原图；非法图返回 `BAD_IMAGE` 且保持连接；reset 清空。Web 第三视图 `/s/<token>/user.mjpg` 透传，`/s/<token>/user/state` 提供 `has_signal/connected/age_ms/timeout_ms/seq/width/height/mode/fps`；未推、超过 `FOGSIM_ALGO_TIMEOUT_MS` 或断连显示 **NO SIGNAL**。
- 控制：`SET_SERVO(f32 deg)`、`SET_MOTORSPEED(f32 left_mps, f32 right_mps)`（无 ack）；读取：`GET_IMU` 返回 6 个 float（契约 FLU 系 accel/gyro）+ `ts_ns`。
- **下位机 SDK 在 `user/`**：`user/fogsim_api.h`（C99 单头、POSIX、零依赖）、`user/fogsim_api.py`（标准库镜像）、`user/stb_image.h`、示例在 `user/examples/`、完整说明见 `user/README.md`。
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
gcc -O2 -std=c99 -Wall -Wextra user/examples/line_follow.c -o line_follow -lm
./line_follow <host> 31000 <token>
```

---

## 4. 独立演示：调用 API 跑一圈 `national2025`

`user/examples/lap_demo.py` 是独立 Python 程序（依赖 `opencv-python`、`numpy` + `user/fogsim_api.py`），不需要在容器内运行；它会调用 `cam_init(640, 360)` 并把 `GET_FB` 的 JPEG 解码回 RGB 做车道识别：

```bash
python3 user/examples/lap_demo.py <host> 31000 <token>
```

可选参数：

```text
--speed MPS           目标速度，默认 2.0 m/s（弯道按曲率 + 制动距离预瞄自动减速）
--lateral-accel MPS2  弯道横向加速度上限，默认 12.0（负压抓地假设）
--max-servo DEG       舵机限幅，默认 45°
--timeout SEC         超时，默认 60 s
--no-proc             关闭 PUT_PROC 调试叠图回传（Algo View）
--proc-every N       每 N 帧推一次 PUT_PROC，默认 1（≈50 Hz）
--debug               打印每帧诊断（cx / err / servo / finish score）
```

工作方式：

1. 在 120° 广角相机画面下半部逐行检测深色赛道边界线，沿边界法线向内偏移半个路宽（0.45 m）求出中心线采样点，投影到车身坐标系。
2. 用 IMU `gz` 积分航向、电机模型估计轮速维护短滑窗 `PathMap`；RANSAC 圆/直线拟合得到局部曲率、航向误差和横向偏差，Stanley + 曲率前馈 + 偏航阻尼 + 转向低通控制转向，并按制动距离预瞄降速；弯道视觉遮挡时保持上次曲率。
3. 检测起终点斑马线：启动驶离起点后再次检测到斑马线并继续通过 0.45 m 即完成一圈并自动停车。
4. 默认每帧通过 `PUT_PROC` 推送 320×180 调试叠图到 Web Algo View（边界中心线、地图点、目标点与状态 HUD），随 50 Hz 相机刷新；`--proc-every` 可降低回传频率。
5. C99 版本 `user/examples/lap_demo.c` 无 OpenCV/numpy 依赖，单帧视觉分析约 `2.2 ms`；**默认使用内嵌的完整复杂路线**（`national2025_route.h`，基于 IMU/编码器里程计位姿投影 + 路线上曲率/航向/横向误差控制 + 曲率预瞄降速；弯道等效横向加速度上限按 5 m/s² 保守限制），并用相机斑马线检测做终点判定（仅在走完 85% 路线后才接受终点，避免充电停车场/障碍线条误触发）。加 `--local` 可退回相机局部中心线跟踪。C 版本请求 640×360 灰度 `CAM_INIT`，并以 320×180 灰度叠图回传 `PUT_PROC`：

```bash
gcc -O2 -std=c99 -Wall -Wextra user/examples/lap_demo.c -o lap_demo -lm
# 默认完整复杂路线（约 39.2 m，2 个环岛整圈 + 中下交叉回路 + 蛇形 + 障碍绕行）
./lap_demo <host> 31000 <token> --speed 2.0 --timeout 45
# 旧版局部相机跟踪
./lap_demo <host> 31000 <token> --local --speed 1.5 --timeout 30
```

6. 实测（真实 Webots，理想环境，软件渲染）：
   - C 默认完整复杂路线 `--speed 2.0` 一圈约 `26 s`（路线 `39.20 m`，含左下/右下环岛各一整圈、中下交叉回路、停车区外圈、右侧蛇形与障碍右侧偏移），`LAP COMPLETE` 正常触发；
   - `--local` 或 Python `lap_demo.py` 仍是局部中心线跟踪，在交叉口会按局部中心线自然选路（约 11–13 s 的短路，不覆盖完整 39.2 m 路线）。

操作步骤：

1. Web 页面用 `world=national2025`、`vehicle=demo_car`、token（例如 `lapdemo`）启动会话，等待 `running`；Envconfig 留空为理想世界，选择 `foggy_demo` 可测试雾/噪声/模糊下的跑圈。
2. 运行上面的命令（容器部署时 host 填 `127.0.0.1`，端口 31000）。
3. 看到 `LAP COMPLETE in ...s` 即完成；程序退出前会发送零速、零舵角；Algo View 在演示运行期间显示调试叠图，断开后恢复 NO SIGNAL。

也可以直接使用 `user/examples/line_follow.py` 做常速巡线，或参考 `user/README.md` 编写自己的 C/Python 控制程序。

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
controllers/        car_bridge（车控/传感器/相机采集/env IMU 扰动）、freecam（自由相机/暂停/复位 + 行人行走/碰撞/日志）C++ 控制器
worker/             worldgen（WBT/scene + Fog/Light + 行人/QR/天空盒）、skybox 程序化 cubemap、qr 生成、envconfig、state.bin ABI v2、相机管线（真实相机 + cam_init + JPEG）、会话进程
portal/             FastAPI Web/门户、会话删除/数据权限、TCP 网关（协议 v2）、MJPEG/回传视图、world/vehicle/envconfig 管理与生成器（generators.py、static/worldgen.js）
user/               下位机 SDK（C99/Python、stb_image.h、README）+ examples/（line_follow、lap_demo、national2025_route.h）
samples/            内置样例：worlds/national2025、vehicles/demo_car.json、envconfigs/foggy_demo.json
tools/              gen_track.py / gen_route.py + assets/national2025_layout.png
tests/              单元测试、C/C++ 探针、真实 Webots 集成测试
docker/             Dockerfile、entrypoint（UID/GID 降权）、控制器构建
compose.yaml / compose.gpu.yaml   基础部署 / /dev/dri 硬件渲染叠加
docs/DESIGN.md      完整设计文档（§18 为 v2.1 增补）
```

---

FogSim · designed by **钠的水溶液**

