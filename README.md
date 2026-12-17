# FogSim v2

FogSim 是一个基于 Webots 的雾天智能车仿真平台：浏览器里启动会话、同时观看自由相机和车载相机画面，外部程序通过固定端口 TCP API 控制小车、读取相机与 IMU，完成巡线、雾区/OSD 等任务。

> designed by **钠的水溶液**

本仓库同时内置一张按 2025 全国大学生智能车竞赛完全模型组预赛赛道简化的演示赛道（`national2025`，环岛已简化/删除）以及一个可直接调用 API 跑完一圈的独立演示程序。

---

## 1. 快速开始

依赖：Docker + Docker Compose（镜像内含 Webots R2025a、Xvfb、Python 依赖）。

```bash
# 在仓库根目录
docker compose up -d --build

# 浏览器打开
# http://localhost:8000        （若 host 8000 被占用：FOGSIM_WEB_PORT=18000 docker compose up -d）
# API 网关固定端口：31000       （host 冲突可设 FOGSIM_API_HOST_PORT=...）
```

默认密码由 `compose.yaml` 的 `FOGSIM_PASSWORD` 指定（默认 `team-password`）。登录后：

1. 在首页选择 World（如 `demo` 或 `national2025`）、Vehicle（`demo_car`），填写 Token（`[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`），点击 **Start**。
2. 等待状态变为 `running`，会话页会显示 **API 地址、Token、日志链接**。
3. 页面中的两个视图**上下排列**并占满内容区宽度：
   - **Free View**（640×360）：自由相机。左键拖动环绕、右键拖动平移、滚轮缩放。
   - **Camera View**（640×480）：车载相机，已叠加白雾与 OSD。
4. 会话操作：`Pause` / `Resume` / `Reset`（车辆复位到起点，不清会话）/ `Stop`。日志：`worker.log`、`webots.log`，会话信息：`session.json`。

常用环境变量（`compose.yaml`）：

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `FOGSIM_PASSWORD` | Web 登录密码 | `team-password` |
| `FOGSIM_WEB_PORT` | 宿主机映射到容器 8000 的端口 | `8000` |
| `FOGSIM_API_HOST_PORT` | 宿主机映射到容器 31000 的端口 | `31000` |
| `WEBOTS_MODE` | `realtime` / `fast` | `realtime` |
| `MAX_SESSIONS` | 并发会话软上限，0 不限 | `0` |
| `FOGSIM_START_TIMEOUT` | 会话启动超时（秒） | `45` |

运行时数据在 `./data`（bind mount）：

```text
data/
├─ fogsim.db                 # 会话状态（SQLite）
├─ worlds/<name>/{world.json,track.png}
├─ vehicles/<name>.json
└─ sessions/<sid>/           # 会话快照、world.wbt、scene.txt、日志
/dev/shm/fogsim/<sid>/state.bin   # tmpfs 共享状态缓冲区
```

首次启动会自动从 `worlds_sample/`、`vehicles_sample/` 补全缺失的内置样例（不会覆盖同名自定义文件）。

---

## 2. 内置赛道与车辆

### 2.1 `demo`

最小示例：6.0 m × 4.0 m 直线/弯道，带一个 1 m 宽中心带、两个障碍物和一块雾区，适合快速验证接口与投影。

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

阿克曼转向布局：前轮 `Hinge2Joint`（绕 +Y 转向 + 绕 +Z 滚动）、后轮 `HingeJoint`，四轮均有 `RotationalMotor`。车轮外观上增加了高对比度辐条标记（纯视觉，无碰撞），行驶时可以直接看到车轮旋转。

vehicle.json 主要字段：

- `vehicle.wheelbase_m / track_width_m / wheel_radius_m / wheel_width_m / wheel_mass_kg`
- `vehicle.physics`: `mass_kg`、`body_size_m: [长, 宽, 高]`、`ground_clearance_m`、`tire_friction`、`steering_limit_rad`、`self_collision`
- `vehicle.servo_calibration`: `[[servo_deg, wheel_rad], ...]`，`servo_deg` 域做死区/一阶/限速，最后映射到前轮转角；`wheel_rad > 0` 为左转
- `actuators.servo`: `tau_s`、`max_rate_deg_s`、`deadband_deg`、`latency_s`
- `actuators.motor`: `tau_s`、`max_accel_mps2`、`max_speed_mps`
- `sensors.camera`: `width/height/fov_deg/fps/mount{x_m,y_m,z_m,pitch_deg}`（安装点必须在底盘盒外）
- `sensors.imu`: 噪声与固定偏置；`osd`: 开关、距离、扫描角数、颜色


---

## 3. TCP API 与客户端

- 地址：`<host>:31000`（compose 中容器端口固定 31000；host 映射可用 `FOGSIM_API_HOST_PORT` 覆盖）。
- 协议：little-endian 帧 `[u8 type][u8 rsv×3][u32 payload_len][payload]`。
- 连接后发 `HELLO(proto_ver=1, token)` 等空 `HELLO_OK`；错误以 `ERROR` 帧返回（`BAD_TOKEN`、`NOT_READY`、`BUSY`、`NO_FRAME` 等）。同一 token 同一时刻只允许一个 TCP 连接。
- 控制：`SET_SERVO(f32 deg)`、`SET_MOTORSPEED(f32 left_mps, f32 right_mps)`（无 ack）。
- 读取：`GET_FB` 返回 24 字节头 + RGB888（640×480，约 0.92 MB/帧）；`GET_IMU` 返回 6 个 float（契约 FLU 系 accel/gyro）+ `ts_ns`。
- 客户端实现：`client/fogsim_client.h`（C99，单头文件，POSIX）与 `client/fogsim_client.py`（Python 镜像）。

最小 Python 示例：

```python
from client.fogsim_client import FogSimClient
c = FogSimClient()
c.connect("127.0.0.1", 31000, "mytoken")
c.set_servo(0.0)
c.set_motorspeed(0.5, 0.5)
meta, rgb = c.get_framebuffer()
imu = c.get_imu()
c.set_motorspeed(0.0, 0.0)
c.close()
```

C 示例（自带 line_follow）：

```bash
cd client/examples
gcc -O2 -std=c99 -Wall -Wextra -o line_follow line_follow.c
./line_follow <host> 31000 <token>
```

---

## 4. 独立演示：调用 API 跑一圈 `national2025`

`client/examples/lap_demo.py` 是独立 Python 程序（仅依赖标准库 + 本仓库 `fogsim_client.py`），不需要在容器内运行：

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

1. 对相机 RGB888 画面做颜色分层：路面灰蓝（RGB≈166,173,181）、赛道外亮灰（≈186,193,201）、深色边界线（<120）。
2. 在画面下半部按行找最长路面带并取中点，按“越远行权重越大”加权得到带前视的横向误差；误差经 PD 映射到 `servo_deg`，弯道降速。
3. 检测起终点斑马线：赛道内部出现大比例深色条块时判定过线；启动先驶离起点后进入待触发状态，再次检测到斑马线即完成一圈并自动停车。
4. 实测在 `national2025` + `demo_car` 上约 35 s 完成一圈（默认参数）。

操作步骤：

1. Web 页面用 `world=national2025`、`vehicle=demo_car`、token（例如 `lapdemo`）启动会话，等待 `running`。
2. 运行上面的命令（容器部署时 host 填 `127.0.0.1`，端口 31000）。
3. 看到 `LAP COMPLETE in ...s` 即完成；程序退出前会发送零速、零舵角。

也可以直接使用 `client/examples/line_follow.py` 做常速巡线，或参考 `client/README.md` 编写自己的 C/Python 控制程序。

---

## 5. 坐标与物理约定（写算法时注意）

- 世界：`WorldInfo.coordinateSystem "EUN"`，Y 向上；2D 赛道坐标 `(x, y)` → Webots `(x, 0, -y)`。
- 车辆契约系 FLU：`x` 前、`y` 左、`z` 上；`yaw=0` 朝 Webots +X；正 yaw 左转。
- 相机：图像 640×480（或 vehicle 配置），水平 FOV `fov_deg`；图像左 = 车辆左，图像上 = 车辆上。Webots Camera 节点已加 `Rx(-90°)` 基准朝向。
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
controllers/        car_bridge（车控/传感器/相机采集）、freecam（自由相机/暂停/复位）C++ 控制器
worker/             worldgen、state.bin 镜像、后处理（白雾/OSD）、会话进程
portal/             FastAPI Web/门户、会话生命周期、TCP 网关、MJPEG、模板与静态资源
client/             C/Python 客户端、line_follow、lap_demo
tools/              gen_track.py（赛道生成）
worlds_sample/      demo、national2025 赛道样例
vehicles_sample/    demo_car 车辆样例
tests/              单元测试、C/C++ 探针、真实 Webots 集成测试
DESIGN.md           完整设计文档
```

---

FogSim · designed by **钠的水溶液**

