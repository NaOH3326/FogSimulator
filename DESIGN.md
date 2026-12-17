# FogSim v2 详细工作文档

> 文档版本：v1.2（2026-12-17）· 状态：设计定稿，待实现
> 用途：换到主力机开发的自包含工作文档。实现时以本文档为权威；与旧仓库 FogRescueSimulator 无任何依赖关系。
> 工作名：`fogsim`（可改）
> v1.2 相对 v1.1 的变更摘要：
> - **主机完全被动**：每会话一块 mmap 共享"状态缓冲区"（latest-wins）；取代 worker↔portal 的 Queue/Pipe、views.sock、control 文件；Webots 控制器不做任何网络 I/O、不推流。
> - **TCP API 固定入口 + token**：唯一入口端口 `31000`（portal 内 asyncio 网关），连接后 `HELLO(token)` 握手；token 由用户在启动会话时提供（非随机）；活跃会话内唯一；结束释放、可复用、可重入（同 token 重复启动 → 进入现有会话）。去掉 `MAX_SESSIONS` 槽位表、`31000+i` 动态端口、`:100+i` 显示号；**不限会话实例数**（仅受资源限制）。
> - **生命周期管理**：`starting→running⇄paused→stopping→stopped / failed`；进程组隔离（killpg）；启动/心跳/停止超时；崩溃与容器重启 reconcile；目录保留策略。
> - 浏览器视图改为 **MJPEG 拉流**（`/s/<token>/cam.mjpg`、`/s/<token>/free.mjpg`），去掉 WS 二进制帧；token 是全部会话数据的路由键。
> - **Webots 行为固化**：相机 buffer 为 BGRA(4B) 左上原点、FOV 为水平；Accelerometer 含重力；`WorldInfo.coordinateSystem "EUN"`；采样按仿真步对齐；设电机 `maxVelocity/controlPID`；地面有碰撞体。
> - `vehicle.json` 增加 `vehicle.physics`、`sensors.camera.mount`、OSD 参数；**vehicle 支持上传**；world 雾区**仅凸多边形**；OSD 语义定稿（障碍无限高、2D 射线、投影到相机同高点、3×3 红点）。
> - 舵机模型域统一（servo_deg 域 clamp/死区/限速/一阶 → 最后标定表映射到 wheel_rad）；协议边界默认值定稿；C/Python 客户端增加 token 握手与流同步规则。
> - compose 只映射 `8000`、`31000`；`./data:/data` bind mount；去掉 host 网络方案。

**目录**：1 目标与边界 · 2 硬件基线与运行环境 · 3 技术选型 · 4 总体架构 · 5 对外 API 规格 · 6 车辆/执行器/传感器模型 · 7 World 与 Vehicle 文件格式 · 8 Portal · 9 Worker 与 Webots 集成 · 10 客户端 SDK · 11 Docker 部署 · 12 测试与验收 · 13 目录结构 · 14 里程碑 · 15 默认参数 · 16 风险与 P0 必验 · 17 待确认的默认值

## 1. 目标与边界

### 1.1 一句话定位

FogSim v2 是 **Linux-only、Docker 部署的智能车"虚拟外设台"仿真平台**：

- 对外只暴露 **4 个与实体车硬件一致的 API**：`framebufferout`（相机帧，pull）、`imu`（原始 IMU，pull）、`servoangle`（物理舵角，push）、`motorspeed`（左右轮目标速度，push）；承载在一个**固定 TCP 入口端口**（默认 31000）上，用**用户提供的 session token** 识别会话；
- 算法跑在任何地方（PC / 目标板），通过 TCP + token 连模拟器 → **虚拟与现实插拔**，同一份算法对接模拟器与实车（握手加 token，帧语义不变）；
- **主机完全被动**：仿真进程不 push 任何数据；传感器由客户端 pull、控制量由客户端 push；一切经每会话的**共享状态缓冲区**解耦（latest-wins），仿真步永不被 I/O 阻塞；
- Web 平台：**共享密码登录** → **主页面（固定端口）上的"启动仿真"按钮**（选 world + vehicle + 自定 token）→ 每会话自动拉起一套进程；**不限实例数**（仅受资源限制）；**人类观战 GUI**（自由相机 + 相机视角，MJPEG 拉流）；**暂停/重置/停止**；共享 world / vehicle 目录（均支持上传，world 与 vehicle 解耦）；
- 雾 = 整屏白（没有密度概念）；避障提示以 **OSD 叠加在白雾之上**（P3）。

### 1.2 旧项目结论（为什么重做）

- 单机本地调试工具，无会话/服务化；单窗口全局状态、壁钟耦合 → 不适合多实例
- 无有效 GPU 路径（推理 CPU 单线程、渲染每帧 CPU 回读）
- 4900 行单文件 immediate-mode 前端、像素硬编码布局
- 公共 API 面大（40 头文件、78 个 CLI 开关），无统一入口

→ 新方案：Web 平台化 + 复用 Webots + 只给 4 个硬件级 API。

### 1.3 功能需求（确认过的最终版）

| # | 需求 | 决定 |
|---|---|---|
| 1 | 对外 API | 只有 4 个：`framebufferout` / `imu` / `servoangle` / `motorspeed` |
| 2 | 视觉数据 | `framebufferout`：相机最新一帧（默认 640×480 RGB888，采样按仿真步对齐） |
| 3 | 姿态 | 直接提供**原始 IMU**（6 轴：3 加速度 + 3 角速度），不做融合 |
| 4 | 舵机输入 | `servoangle`：**物理舵角**（相对中位，度，可正负）；内部**标定函数**（分段线性表）映射到前轮转角 |
| 5 | 电机输入 | `motorspeed`：**左轮/右轮目标速度**（m/s），双通道，直接给目标速度 |
| 6 | 模型可调 | 电机速度延迟、舵机收敛时间等"API 特性"由 vehicle.json 参数控制 |
| 7 | 控速 | 实车电机控速由用户算法自行保证；模拟器无内置速度闭环 |
| 8 | 延迟语义 | 指令收到即写目标值（latest-wins）；延迟/收敛/死区由执行器模型体现；不做时钟对齐 |
| 9 | 视角 | 相机视角固定（车载相机）；自由视角为**纯自由相机**，浏览器鼠标拖动（orbit / pan / zoom） |
| 10 | 界面操作 | 暂停、重置、停止；手动遥控不做 |
| 11 | 雾 | 没有密度概念——就是一片白；**摄像头位置进入雾区（凸多边形）→ 帧全白** |
| 12 | OSD | 画在 fb 上的避障提示：2D 扇形射线扫描障碍 → 投影到帧上画 3×3 红点；**画在白雾之上**；障碍视为无限高 |
| 13 | 赛道 | 赛道上传（俯视 PNG + JSON meta）；共享 world 目录；world 与车辆解耦 |
| 14 | 障碍 | 手动放、不随机、保存在 world 文件内 |
| 15 | 登录 | 只提供共享密码、无用户名；密码安全团队自理 |
| 16 | 多用户 | 登录后点"启动"即拉起一套进程；**无实例数量上限**（仅受资源限制）；会话对外以**用户提供的 token** 标识 |
| 17 | 提交方式 | **不上传代码包**：提供 API，算法 push/pull 直连 |
| 18 | 部署 | Docker；只支持 Linux；算力基准 AMD 锐龙 AI 7 H 350 |
| 19 | GUI | 主模式带 GUI（浏览器，人看）；headless 只用于测试 |
| 20 | world/vehicle 解耦 | world.json（环境）与 vehicle.json（车辆+物理+执行器+传感器+相机安装+OSD）为独立文件；会话启动时自由组合 |
| 21 | 被动主机 | 仿真进程只读写共享状态缓冲区；不监听端口、不推流 |
| 22 | token | 启动会话时由用户输入；`^[A-Za-z0-9_.-]{1,64}$`；活跃会话内唯一；结束后释放可复用；同 token 重复启动 → 进入现有会话 |

### 1.4 非目标（明确不做）

- Windows / LoongArch 宿主（目标板仅作 API 客户端）
- 代码包上传/编译/批量评测流水线
- 随机障碍、手动遥控（键盘）
- 安全隔离/沙箱/防作弊（用户可信；token 不是安全边界）
- GPU/NPU 推理、训练/数据集/标注
- 视频导出、逐帧回放
- 不复用旧仓库代码/文档

## 2. 硬件基线与运行环境

| 项 | 约定 |
|---|---|
| 目标机 | AMD 锐龙 AI 7 H 350（假定）：4×Zen5 + 4×Zen5c，8C/16T；iGPU Radeon 860M；NPU XDNA2 50 TOPS；LPDDR5X；假定 32GB RAM |
| 算力使用 | 物理/控制器全 CPU；渲染默认软件 GL；iGPU 渲染可选；**不用 NPU** |
| 宿主 | Linux x86_64，Docker + Docker Compose |
| 容器 | Ubuntu 24.04 单镜像（Webots + Xvfb + Python） |
| 渲染 | 默认 Xvfb + Mesa llvmpipe 软件 OpenGL（确定性、零硬件依赖）；可选挂 `/dev/dri` 用 iGPU |
| 容量 | **不设硬上限**（`MAX_SESSIONS` 为可选软上限，默认 0 = 不限），实际受 CPU/RAM 约束；参考：每会话 ~2–3 线程 / ~1.5GB RAM（P0 实测） |
| 固定端口 | Web/流：`8000`；TCP API 网关：`31000`（env `FOGSIM_API_PORT`）；compose 只映射这两个端口 |
| 会话资源命名 | 目录 `/data/sessions/<sid>/`；display 由 `Xvfb -displayfd` 自动分配；无固定端口/显示号 |

## 3. 技术选型与复用清单

| 能力 | 选型 | 说明 |
|---|---|---|
| **仿真引擎** | **Webots R2025a**（Apache-2.0，构建时固定版本） | 物理（ODE）、Camera、Gyro、Accelerometer、InertialUnit、HingeJoint/RotationalMotor、world/PROTO、C/C++ controller API、Supervisor API、无头运行（`--batch --mode=fast/realtime`、`--stdout --stderr`、`--no-rendering`） |
| Web 后端 | Python 3.12 + FastAPI + Uvicorn（单进程） | portal：HTTP + MJPEG + asyncio TCP API 网关（31000）+ 会话编排 |
| 前端 | Jinja2 + htmx（CDN）+ 原生 JS | 仅 5 个页面；视图用 `<img src=...mjpg>` 拉流；不引入 SPA 构建链 |
| 数据库 | SQLite（`/data/fogsim.db`，WAL） | 会话元数据与 token |
| 图像处理 | opencv-python-headless | 读 PNG、BGRA→RGB、JPEG 编码（视图流） |
| 跨进程状态 | mmap 共享缓冲区（`state.bin`，seqlock + 双缓冲） | 会话内唯一数据交换通道；无 Queue/Pipe/socket |
| 容器 | Docker / Compose | 见 §11 |
| C 客户端 | 自写单头文件（POSIX socket，约 250 行，header-only） | 目标板零依赖；含 HELLO(token) 握手 |
| Python 客户端 | 标准库 socket/struct | 联调/测试用 |
| 不选 | Gazebo Harmonic / Godot / MuJoCo / CARLA | 前者无内置 web 流、无 Fog 且更重；Godot/MuJoCo 传感器与机器人接口要自建 = 重新造轮子；CARLA 太重且偏城市驾驶 |

Webots 依赖能力清单（用到的功能，P0 逐项验证）：

- `--batch --mode=fast|realtime --stdout --stderr --no-rendering --port`
- C controller API（`webots/robot.h`、`camera.h`、`gyro.h`、`accelerometer.h`、`motor.h`、`gps.h`、`inertial_unit.h` 等）
- Supervisor API（`wb_supervisor_node_get_self/from_def`、`wb_supervisor_field_set_sf_*`、`wb_supervisor_simulation_set_mode`、`wb_supervisor_node_reset_physics`；**暂停中 `wb_robot_step(0)` 轮询**）
- world 文件（`.wbt`）文本模板生成；controller 自动按 `controllers/<name>/<name>` 路径加载；`controllerArgs` 传会话目录
- `Xvfb -displayfd`（自动选空闲 display）
- 资产缓存离线预置（`~/.cache/Cyberbotics/Webots/assets`）

已核实的 Webots 语义（写进实现注释，P0 只做复核）：

- Camera：image buffer = **BGRA（4B/px），行序 top→bottom**；`fieldOfView` 是**水平** FOV（垂直 FOV = `2·atan(tan(hfov/2)·h/w)`）；`wb_camera_enable(period_ms)` 后采样从第一个周期起生效；buffer 只在两次 `wb_robot_step` 之间有效（每步复制）。
- Accelerometer：**含重力**（静止 1g 沿竖直轴，自由落体 0）；父节点需有 Physics。
- Motor：`maxVelocity` 默认 10 rad/s 且是硬上限（必须按最大车速设置）；`acceleration` 默认 -1（不限）；`minPosition=maxPosition=0` 表示不启用软限位；位置控制 PID 默认 `10 0 0`；`maxTorque` 默认 10 N·m。
- WorldInfo：`coordinateSystem` 默认 `"ENU"`（影响 Accelerometer/InertialUnit/GPS 返回值）→ 本项目显式设 `"EUN"`；`gpsCoordinateSystem "local"` 直接返回 Webots 笛卡尔坐标。
- Supervisor：`simulation_set_mode(PAUSE)` 后，controller 的 `wb_robot_step(dt>0)` 阻塞直到恢复；设置 PAUSE 的那个 supervisor 可用 `wb_robot_step(0)` 继续与引擎通信并调用 `set_mode` 恢复。
- `node_reset_physics`：清零该节点及后代的线/角速度（不含关节角）；`wb_robot_step(duration)` 的 duration 必须是 basicTimeStep 的整数倍。

## 4. 总体架构

### 4.1 架构图

```
┌──────────────────── Docker 容器 fogsim（Ubuntu 24.04，bind mount ./data:/data）────────────────────┐
│                                                                                                  │
│  portal 主进程（Uvicorn :8000，FastAPI，单进程 asyncio + 线程池）                                     │
│   · /login 共享密码 → cookie                                                                      │
│   · 页面：主页（会话列表 + 启动表单：world + vehicle + token）/ 会话页 / worlds / vehicles            │
│   · 会话编排：DB 状态机、spawn worker、超时/心跳/清理/reconcile（无槽位表，不限实例）                 │
│   · TCP API 网关（固定 :31000）：accept → HELLO(token) → 绑定该会话 state.bin → 4 API 帧            │
│   · MJPEG 拉流：/s/<token>/cam.mjpg、/s/<token>/free.mjpg（读 state.bin 最新帧 → JPEG）            │
│   · /s/<token>/{pause,resume,reset,stop}：写 state.bin 命令计数器 / 走生命周期                      │
│        │ 每次"启动"：snapshot world+vehicle → /data/sessions/<sid>/ → Popen(worker, own session)    │
│        ▼  (全部进程在同一 pgid；停止/异常用 killpg)                                                 │
│  worker 子进程（每会话一个；无监听端口、无推流）                                                     │
│   · 会话快照：world.json / vehicle.json / track.png 复制进会话目录                                  │
│   · worldgen：world.wbt + scene.txt + controllers/ 复制                                            │
│   · 建 mmap state.bin（magic/version/ABI 自检；相机 raw/processed、freecam、IMU、输入槽、命令、心跳）  │
│   · Xvfb -displayfd；webots --batch --mode=realtime --stdout --stderr <world.wbt>                  │
│   · 后处理线程：读 raw 相机帧（BGRA+pose+ts）→ RGB888 → 白雾（凸多边形）→ OSD → 写 processed 槽      │
│   · 监督：webots 退出码 / 启动超时 / stop_flag / 心跳                                               │
│        │ spawn（同一进程组）                                                                        │
│        ▼                                                                                          │
│  webots-bin 进程（加载 world.wbt）                                                                  │
│   ├─ car_bridge 控制器（普通 Robot，零网络 I/O）：采样 Camera/Gyro/Accel/GPS/InertialUnit → 写缓冲； │
│   │    读输入槽 → 舵机/电机模型 → 关节；读 reset 计数器 → 清状态/seq/baseline                        │
│   └─ freecam 控制器（Supervisor，零网络 I/O）：自由相机（读 cam 指令）；pause/resume（暂停时         │
│        wb_robot_step(0) 轮询）；reset（写 CAR 位姿 + reset_physics）；写 freecam 帧槽与 sim_state 回执│
│                                                                                                  │
│  state.bin = /data/sessions/<sid>/state.bin（mmap，seqlock + 双缓冲，latest-wins）                   │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
   算法端（PC/目标板） ──TCP :31000 + HELLO(token)──▶ portal 网关 ──▶ 会话 state.bin
   浏览器 ──HTTP :8000（cookie + /s/<token>/…）──▶ portal ──▶ MJPEG 拉流 / 控制
```

### 4.2 进程模型

- 单容器；portal 主进程（uvicorn workers=1）+ 每会话 spawn 一个 worker 子进程（`subprocess.Popen(..., start_new_session=True)`；不用 fork，避免与 uvicorn 线程冲突）。
- 每会话资源四件套：worker 进程（pgid 领队）、Xvfb 进程、webots 进程（内含两个 controller 子进程）、`state.bin` 文件（mmap）。**无固定端口/显示号/槽位**。
- 停止：portal 置 `stop_flag` → worker 依序终止 webots（SIGTERM→SIGKILL）与 Xvfb → 退出；portal 超时后用 `killpg` 兜底。
- 容器/portal 重启：启动时 reconcile（见 §9.6）。

### 4.3 资源分配表

| 资源 | 规则 |
|---|---|
| HTTP/流/MJPEG | `0.0.0.0:8000`（compose 映射） |
| TCP API 网关 | `0.0.0.0:31000`（`FOGSIM_API_PORT`；compose 映射）；所有会话共用，token 分发 |
| X display | `Xvfb -displayfd <fd>` 自动选择空闲 display（无需命名规则） |
| 会话目录 | `/data/sessions/<sid>/`（停止后按保留策略清理，默认保留最近 50 个 / 7 天） |
| 世界目录 | `/data/worlds/<name>/{world.json, track.png}`（共享、持久） |
| 车辆目录 | `/data/vehicles/<name>.json`（共享、持久） |
| 状态库 | `/data/fogsim.db`（SQLite WAL） |
| 会话快照 | `/data/sessions/<sid>/{world.json, vehicle.json, track.png}`（启动时复制，隔离后续编辑） |

### 4.4 IPC 一览（全部经 state.bin）

| 内容 | 写者（唯一） | 读者 | 同步 |
|---|---|---|---|
| 相机 raw 帧（BGRA）+ 该帧 pose/capture_ns/seq | car_bridge | worker 后处理 | 双缓冲 + seqlock（latest-wins） |
| 相机 processed 帧（RGB888，白雾+OSD 已叠）+ seq/capture_ns | worker 后处理 | portal（API 网关、cam.mjpg） | 双缓冲 + seqlock |
| IMU 快照（6f + ts_ns） | car_bridge | portal（API 网关） | seqlock |
| freecam 帧（RGB888）+ ts | freecam | portal（free.mjpg） | 双缓冲 + seqlock |
| 输入槽：`servo_deg` / `left_mps` / `right_mps` | portal 网关（SET_*） | car_bridge | seq 标记 + seqlock；latest-wins |
| 命令：`cmd_pause_ctr` / `cmd_resume_ctr` / `cmd_reset_ctr` | portal | freecam + car_bridge | 单调计数器（不丢命令） |
| cam 指令：`cam_seq` + op/dx/dy/dz | portal | freecam | 计数器 + 覆盖（latest-wins） |
| 状态：`sim_state`(running/paused)、`sim_step_ctr`、`sim_time_ns`、ready 位 | car_bridge / freecam | portal / worker | 原子写 |
| `worker_heartbeat_wall_ns`、`stop_flag` | worker | portal / worker | 原子写 |

- 大小（默认 640×480 相机 / 640×360 自由视角）：raw 2×(1.23MB)+processed 2×(0.92MB)+free 2×(0.69MB)+控制块 ≈ **6.5MB/会话**（mmap 文件在 `/data`，不占 `/dev/shm` 配额）。
- 同步：帧槽 = 双缓冲 + seqlock（写者先写 inactive 槽，发布后原子切换 active index 与版本；读者读 active index，复制后复核版本，被覆盖则重读重试）；小字段 = seq/计数器。**任何写者都不等待读者**（passive host）。
- ABI 单一真源：`controllers/common/state_buffer.h`（C++ 结构、固定偏移常量、`static_assert`）与 `worker/state.py` 的 Python 常量镜像；文件头写 magic(`FOGSBUF1`)/version/size/偏移表；worker 映射时自检，不一致立即 failed。单测校验 parity。
- 平台假设 x86_64（TSO）下 Python 侧的 seqlock 读写安全；实现里 Python 写侧先写字段再写版本、读侧先读版本后复核。

### 4.5 会话生命周期（概要，细节见 §9.6）

1. 用户填 world + vehicle + token 点"启动" → portal 校验（schema + 文件）→ [若该 token 有活跃会话 → 303 进入现有会话] → 分配 `sid`、建会话目录与快照、DB 插 `starting` → spawn worker → 303 `/s/<token>`（页面轮询 starting）。
2. worker：建 state.bin → worldgen → Xvfb → webots → 两 controller 置 ready → worker 置 ready；portal 监视线程置 `running`。
3. 浏览器经 `/s/<token>/…` 观看/控制；算法连 `host:31000` 发 `HELLO(token)` 后用 4 API。
4. Stop → `stopping` → worker 清理子进程 → 退出 → `stopped`，释放 token（可复用）。
5. 任意阶段异常 / 超时 / 容器重启 → `failed`（message=日志尾部）并清理进程组与缓冲区；token 释放。

## 5. 对外 API 规格（核心契约，实现必须严格遵守）

### 5.1 传输层

- **TCP，固定入口端口 `31000`**（`FOGSIM_API_PORT`）；所有会话共用，靠 token 分发；会话页显示 `API: <host>:31000`。
- 全部**小端（little-endian）**；帧格式：`[u8 type][u8 rsv×3][u32 payload_len][payload]`（帧头 8 字节）。
- **握手**：连接后 5s 内客户端必须发送 `HELLO`；失败/超时 → 断开。HELLO_OK 之前只接受 HELLO，其他 type → ERROR 并断开。
- 握手成功后协议同前。`payload_len` 上限保护 4 MiB；超限 → `ERROR` 并断开。未知 type → 回 `0x8F ERROR` 并保持连接。
- **单客户端（每个 token 同时 1 条连接）**：同 token 第二个连接 → `ERROR BUSY` 并关闭；断开后可重连，仿真不中断。
- 握手只在会话 `running/paused` 时成功；`starting` → `ERROR NOT_READY`；token 不存在 → `ERROR BAD_TOKEN`；`proto_ver≠1` → `ERROR BAD_VERSION`。
- 建议算法端循环节拍：`get_fb` → 计算 → `set_servo` / `set_motorspeed` → 下一轮（频率由算法自定）。**客户端与网关都设 `TCP_NODELAY`**。

### 5.2 消息类型表

| type | 方向 | 名称 | payload | 长度 |
|---|---|---|---|---|
| `0x00` | C→S | `HELLO` | `u8 proto_ver(=1)` + `u8 token_len` + token UTF-8 | 2 + token |
| `0x00` | S→C | `HELLO_OK` | 空 | 0 |
| `0x01` | C→S | `SET_SERVO` | `f32 servo_deg` | 4 |
| `0x02` | C→S | `SET_MOTORSPEED` | `f32 left_mps, f32 right_mps` | 8 |
| `0x10` | C→S | `GET_FB` | 空 | 0 |
| `0x11` | C→S | `GET_IMU` | 空 | 0 |
| `0x81` | S→C | `FB` | 24 字节头 + 像素 | 24 + bytes |
| `0x82` | S→C | `IMU` | `f32 ax,ay,az; f32 gx,gy,gz; u64 ts_ns` | 32 |
| `0x8F` | S→C | `ERROR` | ASCII 文本（`BAD_TOKEN`/`BAD_VERSION`/`NOT_READY`/`BUSY`/`NO_FRAME`/`BAD_LEN`/…） | 变长 |

**FB（0x81）payload 头部布局（24 字节）**：

```
u32 seq          // 帧序号，单调递增，重置后归零
u16 width        // 像素宽
u16 height       // 像素高
u8  format       // 0 = RGB888（默认）；1 = 保留（JPEG）
u8  rsv[3]
u64 capture_ns   // 捕获时刻的仿真时间 ns（相对会话开始/重置 baseline）
u32 bytes        // 像素字节数（= width*height*3）
RGB888 pixels[bytes]   // row-major，原点左上角
```

**IMU（0x82）payload 布局（32 字节）**：

```
f32 ax, ay, az   // 加速度 m/s²（含重力）
f32 gx, gy, gz   // 角速度 rad/s
u64 ts_ns        // 采样时刻的仿真时间 ns
```

### 5.3 语义约定

- **latest-wins**：SET 立即覆盖目标值（不排队）；GET 立即返回最新快照（**不阻塞等待新帧**；没新帧返回上一帧/上一采样）。
- **首帧前/重置后**：尚无快照时 `GET_FB`/`GET_IMU` 立即回 `ERROR NO_FRAME`（客户端自行重试）。
- 时间戳均为**仿真时间 ns**，会话开始（或重置后）为 0 起；暂停时冻结。
- 单位与坐标系约定：

| 量 | 单位 | 约定 |
|---|---|---|
| `servo_deg` | 度 | 相对中位，可正可负；正方向由 vehicle 标定表定义（标定表给出 deg→wheel_rad，符号即翻转；不设单独字段） |
| `left_mps` / `right_mps` | m/s | 正 = 前进；分别对应左轮组、右轮组 |
| IMU 车体系 | — | **契约系：x 前、y 左、z 上（右手系）**；与 Webots 车体系（x 前、y 上、z 后）的映射 `(x, y, z)_contract = (x, -z, y)_webots`；`WorldInfo.coordinateSystem="EUN"` 下由实现统一转换并单测 |
| 加速度 | m/s² | 原始值，**含重力**（Webots Accelerometer 语义；静止 ~9.81 沿车体上轴） |
| 角速度 | rad/s | 原始值 |
| framebuffer | — | RGB888，w×h 由 `vehicle.sensors.camera` 决定（默认 640×480）；processed 帧已叠白雾/OSD |

- **越界**：`servo_deg` 与目标速度按 vehicle 配置**钳位**（不报错）；**非有限数（NaN/Inf）的 SET 直接忽略**。
- **暂停**：GET 返回冻结快照（seq/ts 不变）；SET 只写输入槽（恢复后按模型生效）；连接保持。
- **重置**：软重置（见 §9.3.2）；**命令生效于下一条仿真步**（若处于暂停则在恢复后的第一步生效）：seq/ts 归零、输入槽清 0、模型内部状态清零、车体位姿回 start；TCP 连接不中断；生效后至新帧产生前 GET 回 `NO_FRAME`。
- **错误处理默认值**：已知 type 但 payload_len 不符 → `ERROR BAD_LEN` 并断开（无法安全重同步）；`payload_len > 4MiB` → `ERROR` 并断开；未知 type → `ERROR` 保持连接；握手超时/非法 → 断开。

### 5.4 示例字节

```
HELLO (proto_ver=1, token="demo")   : 00 00 00 00  06 00 00 00  01 04 64 65 6D 6F
SET_SERVO 5.0°                      : 01 00 00 00  04 00 00 00  00 00 A0 40
SET_MOTORSPEED (0.5, 0.5)           : 02 00 00 00  08 00 00 00  00 00 00 3F  00 00 00 3F
GET_FB                              : 10 00 00 00  00 00 00 00
GET_IMU                             : 11 00 00 00  00 00 00 00
```

## 6. 车辆、执行器与传感器模型（"API 特性"）

参数唯一来源：vehicle.json（§7.5）；环境（起点等）在 world.json（§7）。**舵机/电机模型在 car_bridge 中实现**；白雾/OSD 在 worker 后处理中实现。

### 6.1 车辆

- 4 轮车：前轮转向（左/右前轮同转角 = 标定后的前轮转角）+ 左右驱动组（左前+左后 = 左轮组，右前+右后 = 右轮组）
- 车辆坐标系（契约系）：原点 = 车体中心投影到地面，x 前、y 左、z 上（Webots 映射见 §5.3）
- 几何放置（worldgen）：4 轮 x=±wheelbase/2、y=±track_width/2（正=左）、轮心 z=wheel_radius；车体盒中心 z = ground_clearance + body_size_m[2]/2（ground_clearance 默认 0.01）；相机安装位姿见 `sensors.camera.mount`（以地面原点计）
- 参数（`vehicle.vehicle`）：`wheelbase_m`、`track_width_m`、`wheel_radius_m`、`servo_calibration[]`、`physics{...}`（§7.5）
- 初始位姿 = `track.start`；运动学/动力学由 **Webots ODE 物理**驱动（不自己写积分）

### 6.2 舵机模型（servoangle）

输入：`servo_deg`（度，相对中位）。**全部滤波在 servo_deg 域完成后，最后用标定表映射到前轮转角**：

1. 钳位到标定表 `servo_deg` 端点范围
2. 死区：`|servo_target − servo_cur| ≤ deadband_deg` → 保持（`servo_cur` 停住；注意这会产生最多 deadband 的稳态静差）
3. 角速率限制：`max_rate_deg_s`（servo 域增量限幅）
4. 一阶收敛（`tau_s`）：`cur += (target − cur) * (1 − exp(−dt/tau))`（dt=basicTimeStep=10ms；tau→0 视为直接跟随）
5. 可选 `latency_s`：输入延迟环（时间戳环形缓冲，P3；默认 0）
6. 输出：`wheel_rad = calib(servo_cur)`（分段线性插值）→ 转向关节目标角（rad，符号按 §5.3/§9.2 映射）

参数：`vehicle.actuators.servo = {tau_s, max_rate_deg_s, deadband_deg, latency_s}`

### 6.3 电机模型（motorspeed）

输入：`left_mps` / `right_mps`（目标轮线速度）

1. 钳位到 ±`max_speed_mps`
2. 加速度限制：`|Δv|/dt ≤ max_accel_mps2`
3. 一阶滞后 `tau_s`：`v += (target − v) * (1 − exp(−dt/tau))`
4. 轮角速度 = `v / wheel_radius_m` → `wb_motor_set_velocity`（worldgen 必须把每个轮电机 `maxVelocity` 设为 `max_speed_mps/wheel_radius_m × 1.2`，否则 Webots 默认 10 rad/s 会截断）
5. 左轮组两轮同速、右轮组两轮同速

参数：`vehicle.actuators.motor = {tau_s, max_accel_mps2, max_speed_mps}`

**注意**：用户算法自行负责控速闭环；模拟器只做上述开环模型，无内置 PID。

### 6.4 IMU

- Webots 设备：`Gyro` + `Accelerometer`（`InertialUnit` 仅供内部求航向/pose）；设备节点旋转使 local 轴与车体一致
- 每仿真步（100Hz）采样最新值 → 加噪声/偏置 → 写 IMU 快照
- 噪声/偏置（`vehicle.sensors.imu`）：`accel_noise_sigma`、`gyro_noise_sigma`（高斯白噪，每步独立，**RNG 固定种子**保证可复现）、`bias[6]`（固定偏置，顺序 `ax,ay,az,gx,gy,gz`，直接相加）
- 单位：accel m/s²、gyro rad/s；轴系按 §5.3 转换到契约车体系（含重力 `+9.81` 沿上轴）
- Webots 事实：Accelerometer 含重力、父节点需 Physics；`coordinateSystem="EUN"` 下静止车的方向由 P0 实测并用单测锁定

### 6.5 相机

- Webots `Camera` 挂在车头，安装位姿由 `vehicle.sensors.camera.mount {x_m, y_m, z_m, pitch_deg}` 给出（z 从地面起算，pitch 抬头为正；yaw 默认沿车头，不配）
- 参数 `vehicle.sensors.camera`：`{width: 640, height: 480, fov_deg: 60, fps: 30, mount:{...}}`
- **采样按仿真步对齐**：`sample_steps = max(1, round(1000 / (fps · basicTimeStep_ms)))`；默认 fps=30 → 3 步 → 实际 33.3fps（`capture_ns` 为实际时刻；`scene.txt`/日志写 `sample_steps` 与实际 fps）；fps 校验 `(0, 100]`
- 尺寸约束：`width*height*3 + 24 ≤ 4 MiB`
- Webots 事实：buffer BGRA、top→bottom；水平 FOV（vFOV 用公式推导）；每步取图后**立即复制**再转换

### 6.6 白雾与 OSD

- **白雾**：`fog_polygons` **仅支持凸多边形**（校验强制）；判定点 = **摄像头地面位置**（车体原点 + mount 的 xy 偏移按 yaw 旋转）∈ 任一多边形（边界算内，奇偶测试）→ 整帧填 `(255,255,255)`；无渐变。**只作用于相机视角**（FB 与 cam.mjpg），freecam 视角不白。
- **OSD（P3）**：
  - 扇面：从**车体原点**（车头朝向为中心）发出 `scan_angles` 条射线（=条数），张角 = 相机水平 FOV，最远 `range_m`
  - 障碍视为**无限高**：2D 判定 —— `barrel` = 圆（半径 `diameter_m/2`）、`box` = 旋转矩形（`size_m[0]×size_m[1]` + `yaw_rad`）；每条射线取最近命中
  - 画点：取"障碍竖直面上与摄像头同高的点" `(x_hit, y_hit, z_cam)`，用相机内参（hFOV、w/h、vFOV 公式）与相机位姿（车 pose + mount）透视投影到像素，画 3×3 红点（`osd.color_rgb`）
  - 采样：随相机帧更新（与 processed 帧同一时刻、同一 pose）；命中点出画不画
  - **绘制顺序**：原始帧 → 白雾填充 → OSD（**OSD 画在白之上**）
  - P0 用已知世界坐标的障碍物校准投影（单测/记录参数）

## 7. World 与 Vehicle 文件格式（解耦）

**环境（World）与车辆（Vehicle）拆成两个互不引用的独立文件；会话启动时自由组合（world 目录 + vehicle 文件）。**

| 概念 | 内容 | 存放位置 |
|---|---|---|
| **World** | 环境：赛道图、场地尺寸、起点位姿、雾区（凸多边形）、静态障碍 | `/data/worlds/<name>/{world.json, track.png}` |
| **Vehicle** | 车辆：几何 + 物理参数 + 舵机标定表 + 执行器模型 + 传感器/相机（含安装位姿）+ OSD | `/data/vehicles/<name>.json` |

### 7.1 目录与获得方式

- **World**：共享目录 `/data/worlds/<name>/`，组成 `world.json` + `track.png`；编辑 = 直接编辑文件（bind mount 下即宿主机 `./data/worlds/`）；portal `/worlds` 页提供上传表单（name + track.png + world.json + overwrite）
- **Vehicle**：共享目录 `/data/vehicles/<name>.json`（单文件）；直接编辑文件；portal `/vehicles` 页提供上传表单（name + vehicle.json + overwrite）；新建会话表单里下拉选择
- **会话 = world × vehicle 组合**：同一 world 可配不同 vehicle，反之亦然；**启动时 portal 将 world.json / vehicle.json / track.png 复制进会话目录做快照**，之后编辑共享文件不影响运行中会话

### 7.2 world.json 完整 schema（示例即规范，只含环境）

```json
{
  "schema_version": 1,
  "id": "corridor_01",
  "track": {
    "image": "track.png",
    "width_m": 6.0,
    "height_m": 4.0,
    "start": { "x": 0.5, "y": 2.0, "yaw_rad": 0.0 },
    "finish": { "x": 5.5, "y": 2.0, "radius_m": 0.3 },
    "fog_polygons": [ [ [3.0,1.0], [5.0,1.0], [5.0,3.0], [3.0,3.0] ] ]
  },
  "obstacles": [
    { "id": "b1", "type": "barrel", "x": 2.35, "y": 1.55, "diameter_m": 0.30, "height_m": 0.50 },
    { "id": "box1", "type": "box", "x": 4.1, "y": 2.6, "size_m": [0.4, 0.4, 0.5], "yaw_rad": 0.0 }
  ]
}
```

**字段说明（world.json 只含环境，不含任何车辆参数）**：

| 字段 | 必填 | 说明 |
|---|---|---|
| `schema_version` | ✓ | 固定 1 |
| `id` | ✓ | 世界名（必须与目录名/上传 name 一致） |
| `track.image` | ✓ | 赛道图文件名（同目录；上传时固定为 `track.png`） |
| `track.width_m/height_m` | ✓ | 真实世界尺寸（米） |
| `track.start.{x,y,yaw_rad}` | ✓ | 起点位姿（2D 世界坐标 + 朝向） |
| `track.finish` | 可选 | 终点（当前只存不用） |
| `track.fog_polygons` | 可选 | 雾区**凸多边形**列表（顶点 ≥ 3；校验凸性；无则无雾） |
| `obstacles[]` | 可选 | 静态障碍：`barrel`（`diameter_m`、`height_m`）/ `box`（`size_m:[x,y,z]`、`yaw_rad`）；位置 `x,y`；OSD 仅用 2D 轮廓（圆/旋转矩形），高度只用于 3D 渲染与物理 |

**world 校验规则**（启动会话与上传时执行，失败给明确原因）：

- 所有数为有限数；`width_m/height_m > 0`；障碍/`start` 在场地界内；`start` 不与障碍重叠
- `fog_polygons` 每个 ≥ 3 点、**凸**（同向叉积且面积>0）；顶点数 ≤ 256
- `id` 与目录名一致；`track.image` 文件存在且可被 OpenCV 读取；上传时仅接受 `track.png` 文件名
- 上传 name 匹配 `^[A-Za-z0-9_.-]{1,64}$`（禁 `..`、`/`）；同名需 `overwrite=1` 才允许覆盖

### 7.3 track.png 语义与坐标映射

- 灰度图（彩色→转灰度）；`像素值 ≥ 128` 视为"路面/可行驶"（当前无对外反馈，留作越界判定扩展）
- **2D 世界坐标**（单位米，原点=图片左下角，x 向右、y 向上）：
  - `x_m = px / img_w * width_m`
  - `y_m = (img_h − py) / img_h * height_m`（py 从图像顶部数）
- world.json 中所有坐标（start/finish/fog/obstacles）都用此 2D 世界坐标系
- Webots 场景映射（worldgen）：2D `(x, y)` → Webots `(x, 0, −y)`（Webots 为 Y-up 右手系）；world `yaw_rad=0` → Webots 车头朝 +X；`yaw_rad` → 绕 Webots +Y 的旋转（→ 正 yaw 朝 2D +y）。**写单测固化，不靠感觉**（P0 复核，含纹理 U/V 朝向）

### 7.4 障碍

- `barrel`：圆柱；`box`：长方体 + yaw
- 世界生成：Webots `Solid` + `Shape`/`boundingObject`（Cylinder/Box）+ `Physics { density -1 }`（静止物理障碍，车会撞到）
- OSD 射线目标直接来自会话 `world.json`（2D 轮廓，不需要渲染回读）

### 7.5 vehicle.json 完整 schema（示例即规范，车辆 + 物理 + "API 特性"）

```json
{
  "schema_version": 1,
  "id": "demo_car",
  "vehicle": {
    "wheelbase_m": 0.4,
    "track_width_m": 0.25,
    "wheel_radius_m": 0.05,
    "servo_calibration": [ [-45.0, -0.50], [0.0, 0.0], [45.0, 0.50] ],
    "physics": {
      "mass_kg": 1.5,
      "body_size_m": [0.50, 0.35, 0.18],
      "ground_clearance_m": 0.01,
      "tire_friction": 1.0,
      "steering_limit_rad": 0.50,
      "self_collision": false
    }
  },
  "actuators": {
    "servo": { "tau_s": 0.08, "max_rate_deg_s": 300.0, "deadband_deg": 1.0, "latency_s": 0.0 },
    "motor": { "tau_s": 0.15, "max_accel_mps2": 2.0, "max_speed_mps": 3.0 }
  },
  "sensors": {
    "camera": {
      "width": 640, "height": 480, "fov_deg": 60.0, "fps": 30,
      "mount": { "x_m": 0.20, "y_m": 0.0, "z_m": 0.15, "pitch_deg": 0.0 }
    },
    "imu": { "accel_noise_sigma": 0.02, "gyro_noise_sigma": 0.005, "bias": [0,0,0,0,0,0] }
  },
  "osd": { "enabled": false, "range_m": 1.5, "scan_angles": 60, "color_rgb": [255,0,0] }
}
```

**字段说明**：

| 字段 | 必填 | 说明 |
|---|---|---|
| `schema_version` | ✓ | 固定 1 |
| `id` | ✓ | 车辆名（与文件名一致） |
| `vehicle.*` | ✓ | 几何 + `servo_calibration`（`[[servo_deg, wheel_rad], ...]`）+ `physics` |
| `vehicle.physics.*` | ✓（`self_collision` 可选） | `mass_kg>0`；`body_size_m` 3 正数（x 长 / y 宽 / z 高，米）；`ground_clearance_m≥0`（默认 0.01）；`tire_friction>0`；`steering_limit_rad>0`（默认取标定表 wheel_rad 最大绝对值）；`self_collision`（默认 false） |
| `actuators.servo/motor` | ✓ | §6.2 / §6.3 模型参数 |
| `sensors.camera.*` | ✓ | 帧尺寸/FOV/fps + `mount{x_m,y_m,z_m,pitch_deg}`（相对车体地面原点，z 从地面起） |
| `sensors.imu.*` | ✓ | 噪声/偏置 |
| `osd.*` | 可选 | P3 OSD 参数；`scan_angles`=射线数（1..720），`range_m>0`，`color_rgb` 3×0..255 |

**vehicle 校验规则**：

- 几何三项 > 0；`servo_calibration` ≥ 2 点、`servo_deg` 严格递增、`wheel_rad` 单调
- `physics` 数值有限且满足上述范围；`body_size_m` 各项 > 0
- `camera.width/height/fps` 为正整数、`fps ∈ (0,100]`、`width*height*3+24 ≤ 4 MiB`、`fov_deg ∈ (0,180)`、mount 有限
- `osd.enabled=true` 时 `range_m>0`、`scan_angles ∈ [1,720]`

## 8. Portal（Web 平台）详细规格

### 8.1 认证

- **只有一个团队共享密码**（无用户名）；`FOGSIM_PASSWORD`（未设默认 `fogsim` + 启动警告）
- `POST /login`（表单 password）→ 校验 → 签名 cookie（Starlette SessionMiddleware，`FOGSIM_SECRET` 未设则启动随机生成）；失败 401 + 提示
- 除 `/login`、`/static/*` 外所有路由要求已登录（含 `/s/<token>/*` 与上传）

### 8.2 页面与路由

| 路由 | 方法 | 功能 |
|---|---|---|
| `/login` | GET/POST | 密码登录 |
| `/` | GET | 主页：会话列表（token、world、vehicle、状态、`API host:31000`、时长）、**启动表单（world 下拉 + vehicle 下拉 + token 输入框）**、worlds/vehicles 入口 |
| `/sessions/new` | POST | 校验字段（含 token 格式）；**若 token 有活跃会话 → 303 `/s/<token>`**；否则校验 world+vehicle → 建快照/目录/DB `starting` → spawn worker → 303 `/s/<token>` |
| `/s/<token>` | GET | 会话页：自由视角（大图）+ 相机视角（小图，均为 MJPEG `<img>`）、状态条（htmx 1s 轮询 `/status`）、按钮（Pause/Resume/Reset/Stop）、`API: <host>:31000`、token 显示、world/vehicle 名、会话文件链接 |
| `/s/<token>/status` | GET | HTML 片段（htmx 轮询）：状态、sim 时间、速度因子、错误 message |
| `/s/<token>/pause` `/resume` `/reset` `/stop` | POST | 写 state.bin 命令计数器 / 触发生命周期停止 |
| `/s/<token>/view` | POST | 自由相机指令 `{op: orbit|pan|zoom, dx, dy}` → 写 cam 槽（节流合并，latest-wins） |
| `/s/<token>/cam.mjpg` | GET | **MJPEG 拉流**（processed 相机帧；无新帧不发数据） |
| `/s/<token>/free.mjpg` | GET | MJPEG 拉流（freecam 帧） |
| `/s/<token>/session.json` | GET | `{host, api_port, token, world, vehicle, status}`（host 取 `FOGSIM_PUBLIC_HOST` 或请求 Host） |
| `/worlds` | GET | 世界列表：id、校验状态（✓/✗原因）、缩略图、障碍数、起点/雾区摘要；上传表单 |
| `/worlds/upload` | POST | multipart：name + track.png + world.json + overwrite → 校验 → 写 `/data/worlds/<name>/` |
| `/vehicles` | GET | 车辆列表：id、校验状态、摘要（cam/physics）；上传表单 |
| `/vehicles/upload` | POST | multipart：name + vehicle.json + overwrite → 校验 → 写 `/data/vehicles/<name>.json` |
| `/static/*` | GET | css/js |
| TCP `:31000` | — | API 网关（§5、§8.5），非 HTTP |

- 页面标签 ASCII 英文（避免容器字体问题）；样式极简手写 CSS；htmx 轮询状态，不引 WS。

### 8.3 会话管理（核心逻辑）

- 状态机：`starting → running ⇄ paused → stopping → stopped | failed`；所有转换由 portal 做（DB 条件 UPDATE + 进程内 asyncio 锁，单写者）。
- 线程/并发：uvicorn 单进程单事件循环；阻塞操作（校验读文件）用 `asyncio.to_thread`；spawn 用非阻塞 `Popen`；DB 用单线程/单连接 + 锁（或短事务）。
- **token**：用户提供；`^[A-Za-z0-9_.-]{1,64}$`；活跃会话唯一（部分唯一索引）；`stopped/failed` 释放；`/s/<token>` 仅活跃可访问；同 token 重复启动 → 303 进入现有会话（可重入）；token 无活跃会话 → 404。
- 会话记录（SQLite，**WAL**）：

```sql
CREATE TABLE sessions(
  id TEXT PRIMARY KEY,          -- sid（内部随机 8 hex；目录名/缓冲区名；不对外）
  token TEXT NOT NULL,          -- 用户提供，对外句柄
  world TEXT,
  vehicle TEXT,
  status TEXT NOT NULL,         -- starting|running|paused|stopping|stopped|failed
  pgid INTEGER,                 -- worker 进程组 = worker pid
  worker_pid INTEGER,
  created_at TEXT,
  started_at TEXT,
  stopped_at TEXT,
  message TEXT
);
CREATE UNIQUE INDEX idx_active_token ON sessions(token)
  WHERE status NOT IN ('stopped','failed');
```

- 启动：见 §9.6（异步：Popen 后立即 303，页面轮询）。
- 监视：见 §9.6（单个后台任务 0.5s tick 遍历所有非终态会话，不阻塞请求）。
- 停止：见 §9.6；`POST …/stop` 立即 `stopping`，幂等（已停止返回 2xx）。
- 重置/暂停/恢复：POST 写 state.bin 的 `cmd_reset_ctr` / `cmd_pause_ctr` / `cmd_resume_ctr`（仅 `running/paused` 允许）。
- 容器重启/父进程退出：启动时 reconcile（见 §9.6）。

### 8.4 前端（5 页面）

- `login.html`：一个密码框
- `index.html`：会话表 + 启动表单（world/vehicle 下拉 + token 输入）+ 入口；htmx 2s 轮询刷新列表
- `session.html`：上 = 自由视角 `<img src="/s/<token>/free.mjpg">`，下/右 = 相机视角 `<img src="/s/<token>/cam.mjpg">` + 状态条（htmx 轮询 `/status`）+ 按钮 + `API: host:31000` + token + world/vehicle
  - **自由视角鼠标交互（纯自由相机）**：左键拖动 = orbit、右键拖动 = pan、滚轮 = zoom；前端 POST `/s/<token>/view` → portal 写 `cam_*` 槽（latest-wins，合并高频）→ freecam 应用。拖拽期间用 rAF 节流/合并
  - `<img>` 由浏览器自动重连 MJPEG；关闭页面不影响会话
- `worlds.html` / `vehicles.html`：列表 + 校验状态 + 上传表单（+ overwrite 勾选）
- 样式：极简手写 CSS；标签 ASCII 英文

### 8.5 数据面（portal 侧）

- **token→会话解析**：DB 查活跃记录 → 打开/复用该会话 `state.bin` 的 mmap（LRU 缓存；会话停止时 unmap）。
- **MJPEG**：每请求一个异步循环：按 `seq` 等新帧（poll 10–20ms）→ 无新帧不发；有新帧取 JPEG（进程内按 `(sid, view, seq)` 缓存，多人观看共享）→ 写 multipart。帧率 ≤ 相机实际 fps；连接关闭即退出。
- **TCP 网关**：asyncio `start_server` on `0.0.0.0:31000`；每连接：5s 内读 HELLO → 解析帧（缓冲累积）→ token 校验（DB + 状态）→ 绑定会话对象 → 循环处理 C→S 帧；GET 从 processed/IMU 槽拷贝构造回复；SET 写输入槽（seqlock）；连接关闭/会话停止时断开。单连接/token 用集合判重。
- **CPU**：JPEG 编码、BGRA 转换不在事件循环（线程池）；大帧拷贝 memcpy 在事件循环可接受（0.9MB ≈ <0.1ms）。

## 9. Worker 与 Webots 集成（实现细节）

### 9.1 会话目录布局

```
/data/sessions/<sid>/
├─ world.json / vehicle.json / track.png   # 启动时快照（来自共享目录）
├─ world.wbt                               # worldgen 生成
├─ scene.txt                               # worldgen 合并导出的扁平配置（C++ 与 worker 均读）
├─ state.bin                               # mmap 共享状态缓冲区（§4.4）
├─ session.json                            # {api_port, token, world, vehicle}
├─ controllers/
│  ├─ car_bridge/car_bridge                # worldgen 时从镜像复制
│  └─ freecam/freecam
├─ webots.log
└─ worker.log
```

- 控制器通过 `controllerArgs ["/data/sessions/<sid>"]` 得到绝对路径（不依赖 cwd）；`state.bin`/`scene.txt` 都在该目录。
- 会话快照保证：启动后编辑/覆盖共享 world/vehicle 不影响运行中会话。

### 9.2 worldgen（world + vehicle + track.png → world.wbt + scene.txt）

输入：会话内的 `world.json` + `vehicle.json` + `track.png`；输出 `world.wbt` + `scene.txt`。纯 Python 模板生成 `.wbt`：

- `WorldInfo { basicTimeStep 10 coordinateSystem "EUN" randomSeed 1 }`；`DirectionalLight`；`Background`；`Viewpoint`
- **地面**：static `Solid`（`boundingObject` 用 `Plane` 或 Box（有限尺寸，可选围墙））+ 视觉 `Shape`（`PBRAppearance { baseColorMap ImageTexture { url "track.png" } }`，`Plane { size W H }`）；位置/朝向按 §7.3 映射（`2D (x,y) → Webots (x,0,−y)`；纹理 U/V/翻转 P0 复核并单测）
- **车**：`DEF CAR Robot { controller "car_bridge" controllerArgs ["<sid_dir>"] ... }`，children：
  - `Camera { name "cam" width H height V fieldOfView hfov_rad near 0.01 far 60 }`，相对车体按 `mount{x_m,y_m,z_m,pitch_deg}` 放置（z 从地面起）
  - `Gyro { name "gyro" }`、`Accelerometer { name "accel" }`、`InertialUnit { name "imu_t" }`、`GPS { name "gps" }`（均内部用；轴与车体对齐）
  - 转向：两前轮 `HingeJoint`（axis Y，含 `JointParameters{minStop=-limit,maxStop=+limit}`）+ `RotationalMotor { name "steer_l"/"steer_r" maxVelocity>=max_rate_rad*1.5 controlPID 100 0 0 }`（位置控制；P0 调参使内环近似瞬时）
  - 驱动：4 轮 `HingeJoint`（axis X）+ `RotationalMotor { name "wheel_fl"/"fr"/"rl"/"rr" maxVelocity = max_speed/wheel_radius*1.2 maxTorque 10 }`（速度控制）
  - 车体 `boundingObject`/`shape`/`Physics { mass = mass_kg }`（箱体 `body_size_m`）、轮胎 `ContactProperties`（`coulombFriction tire_friction`）、`selfCollision`
  - 几何放置见 §6.1；轮 Cylinder 朝向/贴地由单测/目视 P0 校验
- **障碍**：`Solid` + 视觉/`boundingObject`（Cylinder/Box）+ `Physics { density -1 }`；坐标来自会话 `world.json`
- **自由相机**：`DEF FREECAM Robot { supervisor TRUE controller "freecam" controllerArgs ["<sid_dir>"] children [ Camera { name "viewcam" width 640 height 360 fieldOfView 1.047 } ] }`（分辨率/采样步数默认 640×360 / 每 3 步；env 可配）
- 生成后复制 `controllers/car_bridge/car_bridge`、`controllers/freecam/freecam`（镜像内已编译的二进制；或符号链接）
- scene.txt 与 world.wbt 由同一份合并配置生成，避免两处不一致

### 9.3 Controllers（C++，两个；**零网络 I/O**，只读写 state.bin / scene.txt）

#### 9.3.1 car_bridge（普通 Robot controller）

职责：采样传感器 → 写缓冲区；读输入槽 → 执行器模型 → 关节；采样/模型状态管理。**不监听端口、不推流、不写文件（除退出日志）**。

1. `wb_robot_init()`；取设备 camera/gyro/accel/gps/inertial_unit；取 motor 引用（steer_l/steer_r/wheel_fl/fr/rl/rr）；`wb_camera_enable(cam, sample_steps*10)`、gyro/accel/gps/inertial 每步（10ms）
2. 映射 `state.bin`（magic/version/偏移自检；失败打印并退出）；`car_ready=1`
3. 每个 `wb_robot_step(basicTimeStep)`：
   - `dt=0.01`；读输入槽（seqlock）：`servo_deg`、`left_mps`、`right_mps` → 模型状态机（§6.2/6.3）→ 写转向关节目标（rad）与 4 轮 `wb_motor_set_velocity(v/r)`
   - 读 `cmd_reset_ctr`：若变化 → 清输入槽为 0、模型内部状态归零（servo_cur=v=0）、`baseline = wb_robot_get_time()`、`api_seq=0`、清 snapshot（GET→NO_FRAME 直到新帧）；关节目标与速度在下一步生效
   - 到相机采样步：`wb_camera_get_image` **立即复制** BGRA；读 GPS/InertialUnit（EUN）求车 pose（x,y,yaw，2D 世界系）；把 `{seq, capture_ns = sim_time−baseline, pose, BGRA}` 写 raw 帧槽（seqlock/双缓冲）
   - 每步：采样 gyro/accel → 加噪声（固定 RNG seed）+ bias → 换算契约车体系 → 写 IMU 快照（ts_ns = sim_time−baseline）
   - 更新 `sim_step_ctr`、`sim_time_ns`
4. 退出：`wb_robot_step` 返回 -1 或 SIGTERM → 清理返回

（`sim_time` = `wb_robot_get_time()`，秒(double)；ns 转换用 `llround(t*1e9)`，相对 baseline）

#### 9.3.2 freecam（Supervisor controller）

职责：**纯自由视角相机 + pause/resume/reset 执行**。零网络 I/O。

1. `wb_robot_init()`；Camera "viewcam"；`self = wb_supervisor_node_get_self()`；`car = wb_supervisor_node_get_from_def("CAR")`；`wb_camera_enable(viewcam, sample_steps*10)`；映射 state.bin；`freecam_ready=1`
2. 相机状态（自己维护）：`target`（观察点世界系）、`distance`、`azimuth`、`elevation`（球坐标）；初始：target=场地中心、distance=覆盖全场地（由 track 尺寸 + fov）、azimuth/elevation=45°/35°
3. 每步：
   - 读 `cam_seq`（新则应用 `cam orbit/pan/zoom`，elevation 钳位 [5°,85°]，distance 钳位 [0.3,50]m，pan 沿相机右/上方向）
   - 读 `cmd_pause_ctr` / `cmd_resume_ctr` / `cmd_reset_ctr`：
     - pause → `wb_supervisor_simulation_set_mode(WB_SUPERVISOR_SIMULATION_MODE_PAUSE)`；写 `sim_state=paused`；**进入暂停轮询循环**：反复 `wb_robot_step(0)` + sleep ~10ms，继续处理 cam/reset/resume 命令并写 sim_state，直到 resume
     - resume → `set_mode(REALTIME)`（env `WEBOTS_MODE=fast` 时 `FAST`）；写 `sim_state=running`；回到正常 step
     - reset → 写 CAR `translation=(start.x,0,−start.y)`、`rotation=(0,1,0,start.yaw_rad)`（Supervisor axis-angle 4 元组）+ `wb_supervisor_node_reset_physics(car)`；写 `sim_state=running`（若暂停中仅复位位姿，恢复后由 car_bridge 清状态/基线）
   - 计算相机位姿（由 target/distance/azimuth/elevation）→ 写 self 的 translation/rotation 字段（look-at 旋转）→ 相机渲染
   - 每 `sample_steps` 步：读 viewcam 图 → 转 RGB888 → 写 freecam 帧槽（seq/ts）→ 更新 `sim_state`（running）
4. `wb_robot_step` 返回 -1 → 退出

（buffer 中 `cmd_reset_ctr` 同时被 car_bridge 与 freecam 观察：freecam 立即复位位姿；car_bridge 在下一次正常运行步清模型/基线/seq —— 统一为"reset 生效于下一条仿真步；暂停中则恢复后第一步"）

### 9.4 scene.txt（world + vehicle 合并导出的 C++ 可读扁平格式，示意）

```
start 0.5 2.0 0.0
size 6.0 4.0
servo_calib 3 -45.0 -0.50 | 0.0 0.0 | 45.0 0.50
servo tau 0.08 max_rate 300.0 deadband 1.0 latency 0.0
motor tau 0.15 max_accel 2.0 max_speed 3.0 wheel_radius 0.05
camera 640 480 60.0 3            # w h fov_deg sample_steps
camera_mount 0.20 0.0 0.15 0.0   # x y z pitch_deg
imu_noise 0.02 0.005 0 0 0 0 0 0 # accel sigma, gyro sigma, bias[6]
fogpoly 4 3.0 1.0 5.0 1.0 5.0 3.0 3.0 3.0
obstacle barrel 2.35 1.55 0.30 0.50
obstacle box 4.1 2.6 0.4 0.4 0.5 0.0
osd 0 1.5 60 255 0 0
```

（具体行格式实现时自定；目的：给 C++ 与 Python 同一个零依赖配置输入。worker 可解析 scene.txt 或直接读会话 JSON；两者必须由同一合并结果生成）

### 9.5 worker 子进程（Python，`python -m worker.session <sid_dir>`）

1. 读会话内 `world.json`/`vehicle.json`（校验已由 portal 做，仍解析用于尺寸）；建 `state.bin`（大小按相机/自由视角分辨率 + 控制块；写 magic/version/偏移表）；写 `session.json`
2. worldgen（§9.2）→ 生成 `world.wbt` + `scene.txt` + 复制 controllers 二进制
3. 起 `Xvfb -displayfd <fd> -screen 0 1280x800x24 +extension GLX +render`（读 fd 得 display 号），等就绪
4. env：`DISPLAY=:<n>`、`WEBOTS_HOME=/usr/local/webots`、`LIBGL_ALWAYS_SOFTWARE=1`（默认）、`WEBOTS_MODE`（默认 `realtime`，测试 `fast`）；起 `webots --batch --mode=<mode> --stdout --stderr <world.wbt>`（stdout/stderr → `webots.log`），进程继承 worker 的 pgid
5. 后处理线程：轮询 raw 相机槽 `seq`（变化即处理）：复制 BGRA → RGB888 → 凸多边形白雾判定（摄像头地面点）→ OSD（P3，`enabled` 时）→ 写 processed 槽（`api_seq`/`capture_ns`/w/h/bytes）并清空"无帧"状态；reset 后 api_seq 从 0 重新计数（以 car_bridge 的重置信号为准）
6. 主循环（每 0.1–0.2s）：更新 `worker_heartbeat_wall_ns`；检查 `stop_flag`（→ 有序停：SIGTERM webots，等 ≤3s，SIGKILL；停 Xvfb；退出 0）；检查 webots 退出码（非 0 或意外退出 → 写 failed 原因到 `worker.log`、退出码非 0）；检查启动超时（controller ready 位 60s 未齐 → 失败退出）
7. 不监听任何端口、不写除日志外的 IPC 文件

### 9.6 生命周期管理（portal 侧）

**进程树**：portal(PID1/uvicorn) → worker（`start_new_session=True` 成为 pgid 领队）→ Xvfb + webots（+ controllers）。所有子进程继承 worker 的 pgid → `os.killpg(pgid, …)` 一次清干净。

**启动（不阻塞请求）**：

1. `POST /sessions/new`：校验 token 格式 → 若活跃会话已占用该 token → 303 `/s/<token>`；否则校验 world+vehicle → `sid = 8 hex`（撞已有目录则重抽）→ 建目录 → 复制快照三件 → DB 插 `starting`（token, world, vehicle, created_at）→ `Popen([sys.executable,"-m","worker.session",sid_dir], start_new_session=True, stdout/stderr→worker.log, env{FOGSIM_SID, WEBOTS_MODE, ...})` → 记 `pgid=pid` → 303 `/s/<token>`。
2. 后台监听任务（0.5s tick，覆盖所有非终态会话）读 state.bin + 轮询 worker 进程：
   - worker 提前退出 → `failed`（message=worker.log/webots.log 最后若干行；`killpg` 兜底清残留）
   - `starting` 内：controller ready 位齐 + processed 帧出现 → `running`；超过 `START_TIMEOUT`（默认 45s）→ `failed` 并 killpg
   - `running`：`worker_heartbeat` 超时（默认 5s）或 `sim_step_ctr` 在非 paused 状态长时间不前进（默认 5s，fast/realtime 都适用）→ `failed`；`sim_state=paused` 时 step 停住是正常的
   - 状态回执（paused/running）→ 同步 DB

**运行期命令**：

- pause/resume/reset：portal 写 command 计数器（仅 `running/paused` 接受，其他 400/409 无操作）
- cam：portal 写 `cam_*`（最新覆盖）；高频拖动在 portal 设节流/合并（例如每连接每 16–30ms 合并一次）
- stop：`POST /s/<token>/stop` → DB `stopping` → 写 `stop_flag=1` → worker 有序停（≤3s webots + Xvfb）→ portal 等 worker 退出 ≤8s；超时 → `killpg(SIGTERM)` → 3s → `killpg(SIGKILL)` → DB `stopped`、`stopped_at`、释放 token、unmap 缓冲区、删 `state.bin`（日志按保留策略）

**幂等/重入**：

- 所有状态转换用 `UPDATE sessions SET status=? WHERE id=? AND status IN (...)`；终端状态再发命令 → no-op 返回 2xx
- 每次启动都是全新 sid 目录/缓冲区/进程组；同 token 在旧会话 stopped/failed 后可再次启动（新 sid）；无限实例不依赖槽位/计数器
- 停止后重复 stop 无副作用；同时点多次启动且 token 相同 → 第一个建会话，其余 303 进去

**崩溃 / 容器重启 reconcile（portal 启动时）**：

1. 遍历 DB 非终态行 → `pgid`/`worker_pid` 若仍存在且 `/proc/<pid>/environ` 含 `FOGSIM_SID=<sid>` → `killpg(SIGTERM)`→3s→`SIGKILL`（**必须用 env 标记校验，避免在共享 PID 场景误杀**）→ 行改 `failed`（message="portal restarted"）
2. 清理 `/data/sessions/*/state.bin`（无活跃会话的）；Xvfb 用 `-displayfd`，无固定锁名冲突
3. 若 31000 端口 bind 失败 → portal 启动 fail-fast（明确日志）
4. 优雅退出：uvicorn shutdown hook → 对所有非终态会话执行 stop 流程；compose 配 `stop_grace_period: 30s`

**保留/清理**：终态会话目录默认保留最近 50 个或 7 天（可配）；`state.bin` 终态即删；`session.json`/日志随目录保留；定期清理任务（portal 后台每小时）。

## 10. 客户端 SDK

### 10.1 `client/fogsim_client.h`（单头 C99，header-only、POSIX、零依赖，目标板可直接用）

```c
#ifndef FOGSIM_CLIENT_H
#define FOGSIM_CLIENT_H
#include <stdint.h>
#include <stddef.h>

typedef struct { int fd; } fogsim_client;

typedef struct {
    uint32_t seq;
    uint16_t width, height;
    uint8_t  format;          /* 0=RGB888 */
    uint64_t capture_ns;
    uint32_t bytes;
} fogsim_fb_meta;

typedef struct {
    float ax, ay, az;         /* m/s^2（含重力） */
    float gx, gy, gz;         /* rad/s */
    uint64_t ts_ns;
} fogsim_imu;

/* 连接 + HELLO(token) 握手；0=ok, <0=-errno 或 -1000-错误码（BAD_TOKEN/NOT_READY/BUSY 等） */
int  fogsim_connect(fogsim_client* c, const char* host, uint16_t port, const char* token);
void fogsim_close(fogsim_client* c);
int  fogsim_set_servo(fogsim_client* c, float servo_deg);
int  fogsim_set_motorspeed(fogsim_client* c, float left_mps, float right_mps);
int  fogsim_get_framebuffer(fogsim_client* c, uint8_t* rgb, size_t cap, fogsim_fb_meta* meta);
int  fogsim_get_imu(fogsim_client* c, fogsim_imu* imu);
#endif
```

实现要点：帧头 LE 打包/解包；`send_all`/`recv_all`；**TCP_NODELAY**；`fogsim_connect` 设 `SO_RCVTIMEO`/`SO_SNDTIMEO`（默认 2s，可后续提供 setter）并发 HELLO 等 HELLO_OK（ERROR 文本转错误码）；`fogsim_get_framebuffer` 先读 24 字节头：`cap < bytes` 时**丢弃剩余 bytes 保持流同步**并返回负值（如 -EMSGSIZE）；读到 ERROR（如 NO_FRAME）返回对应负值；超时时如处于帧中间 → 返回 -ETIMEDOUT 并标记连接损坏（下次调用失败，需 `fogsim_close` 重连）；不内建线程；header-only 用 `static inline` 避免多 TU 重定义。

- token 来源：调用方在启动算法前从会话页 / `session.json` 取得并传入（示例 `./line_follow <host> 31000 <token>` 或 `--session session.json`）；固定端口下无需为每个会话重编译。

### 10.2 `client/fogsim_client.py`

镜像同接口的 class（标准库 `socket`+`struct`），`connect(host, port, token)`，供测试/桌面联调。

### 10.3 示例

- `client/examples/line_follow.c`：连接（host/port/token）→ 循环：`get_framebuffer` → 取图像下半部灰度 → 阈值二值化 → 质心列与图像中心误差 → 比例映射 `servo_deg`；`set_motorspeed(0.5, 0.5)` 常速；`usleep` ~30Hz；Ctrl-C 发停车指令（servo=0, motorspeed=0）
- `client/examples/line_follow.py`：同上 Python
- `client/README.md`：编译 `gcc -O2 -o line_follow line_follow.c`；用法 `./line_follow <host> <port> <token>`

## 11. Docker 与部署

### 11.1 Dockerfile 要点（单镜像）

```dockerfile
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb libgl1-mesa-dri libglx-mesa0 libglu1-mesa libxi6 libxmu6 libxrender1 libxrandr2 \
    python3 python3-pip python3-venv build-essential ca-certificates wget bzip2 \
    && rm -rf /var/lib/apt/lists/*

# Webots R2025a（固定版本；tarball 方式，离线可控）
RUN wget -q https://github.com/cyberbotics/webots/releases/download/R2025a/webots-R2025a-x86-64.tar.bz2 \
    && tar -xjf webots-R2025a-x86-64.tar.bz2 -C /usr/local \
    && mv /usr/local/webots-* /usr/local/webots && rm webots-*.tar.bz2
ENV WEBOTS_HOME=/usr/local/webots
ENV PATH=$PATH:/usr/local/webots

# 预置 Webots 离线资产缓存（推荐）
COPY webots-assets/ /root/.cache/Cyberbotics/Webots/assets/

RUN pip3 install --break-system-packages \
    fastapi "uvicorn[standard]" jinja2 python-multipart opencv-python-headless itsdangerous \
    pytest httpx

COPY . /app
WORKDIR /app
RUN bash /app/docker/build_controllers.sh

CMD ["uvicorn", "portal.app:app", "--host", "0.0.0.0", "--port", "8000"]
```

- controller 编译：`g++ -std=c++17 -O2 -I$WEBOTS_HOME/include/controller/c -L$WEBOTS_HOME/lib/controller -lController ...`（Supervisor 同库）；输出到 `/app/controllers/car_bridge/car_bridge`、`/app/controllers/freecam/freecam`（worldgen 复制进会话目录）
- Webots tarball 依赖以 P0 在容器里实测为准（可能补 `libxkbcommon`、`libgl1` 等）
- 镜像内带 `worlds_sample/`、`vehicles_sample/`；首次启动若 `/data/worlds`、`/data/vehicles` 为空则复制过去
- **测试依赖（pytest/httpx）装在镜像里**，`docker compose exec fogsim pytest` 一条命令跑全部

### 11.2 compose.yaml

```yaml
services:
  fogsim:
    build: .
    ports:
      - "8000:8000"        # Web / MJPEG
      - "31000:31000"      # TCP API 网关（固定入口，token 分发）
    volumes:
      - ./data:/data       # bind mount：worlds/vehicles 直接编辑；会话目录/DB 在 ./data 下
    environment:
      FOGSIM_PASSWORD: "team-password"
      FOGSIM_API_PORT: "31000"
      WEBOTS_MODE: "realtime"
      # FOGSIM_PUBLIC_HOST: "192.168.1.10"   # 可选，session.json 里展示的 host
      # MAX_SESSIONS: "0"                    # 可选软上限（0=不限）
    shm_size: "1g"
    stop_grace_period: 30s
    # devices: ["/dev/dri:/dev/dri"]   # 可选：iGPU 硬件 GL
```

- 只需两个固定端口；**不需要 host 网络、不需要端口段**；`FOGSIM_API_PORT` 改端口时同步改 compose 映射。
- `/data` 用 bind mount（`./data/` 与镜像内的 samples 首次启动自动初始化）；备份 = 复制 `./data/worlds`、`./data/vehicles`。

### 11.3 运行

```bash
docker compose up -d --build
# 打开 http://<host>:8000 → 输密码 → 主页选 world/vehicle/填 token → 点启动
# 会话页显示 API: <host>:31000 与 token；算法端 ./line_follow <host> 31000 <token>
# 日志：docker compose logs -f；会话日志 ./data/sessions/<sid>/{worker,webots}.log
```

## 12. 测试与验收

### 12.1 测试层次（全部 headless，`WEBOTS_MODE=fast`）

| 层 | 内容 |
|---|---|
| unit | 协议编解码（Python + C 头文件编译冒烟；含 HELLO/ERROR/边界）；world/vehicle 校验器（凸性、4MiB、fps、physics）；worldgen 输出关键节点字符串；坐标/投影映射（2D↔Webots、IMU 轴转换、OSD 透视投影）；**state.bin ABI parity（C++ 偏移常量 vs Python 常量 + 头字段）**；seqlock 读写单测（C++/Python 各自） |
| integration | 容器内：起会话（worker 或 portal API）→ 用 token 连接 31000 发 HELLO → `get_fb` 尺寸/格式正确（像素非全零）、`get_imu` 数值有限；`set_servo`/`set_motorspeed` 后读 **state.bin**（`worker/state.py` reader）观测 pose/sim 变化；`pause` 后两次 `get_fb` 的 seq/ts 相同、恢复后继续；`reset` 后 pose 回 start、ts 归零、TCP 未断；token 错误 → BAD_TOKEN/NO_FRAME/BUSY；两个不同 token 并发两会话互不干扰；stop → 进程组清空、token 释放 |
| e2e（手动） | 浏览器登录 → 启动（world+vehicle+token）→ 看双视角 MJPEG → 暂停/重置/停止 → 上传 world/vehicle → 同 token 再启动（可重入）→ 多次并发启动 |

- pytest fixture：会话启动器（直接调 portal API 或 worker_main），带超时保护；每个会话 `state.bin` reader 提供观测（pose/seq/ts/sim_step/state）。
- CI 友好：不需要 GPU/显示器，`docker compose exec fogsim pytest` 一条命令；`--no-rendering` 是否可与 Camera 共存保留为 P0 验证（不行则测试也不带该开关）。
- 协议边界测试：NO_FRAME（首帧前）、BAD_LEN 断开、未知 type 保持连接、payload>4MiB 断开、第二次连接 BUSY。

### 12.2 验收标准（每阶段 DoD）

- **P0**：容器内 headless webots 可跑；`state.bin` 骨架 + ABI 自检；HELLO(token) + 4 消息往返 + `get_fb`/`get_imu` 拿到真实数据；单会话 steps/s 与多会话并发 CPU/内存/帧率记录进 `docs/BENCH.md`；OSD 投影用已知障碍校准；`wb_robot_step(0)` 暂停轮询与恢复实测
- **P1**：示例巡线算法（C 客户端，带 token）连 31000 驱动车沿默认赛道行驶；舵机/电机响应模型可观察；worldgen 支持全部字段（地面碰撞/coordinateSystem/电机参数/凸雾）
- **P2**：Web 全流程可用（token 启动/可重入）；MJPEG 双视角；暂停/重置/停止 + 生命周期（超时/崩溃 reconcile/清理）；world+vehicle 上传/列表/校验；多会话并发（≥2，无硬上限）
- **P3**：白雾整帧白（凸多边形）；OSD 向帧上画障碍点（白之上）；文档补齐

## 13. 目录结构（最终）

```
fogsim/
├─ compose.yaml
├─ docker/
│  ├─ Dockerfile
│  ├─ build_controllers.sh
│  └─ webots-assets/            # 离线资产缓存（可选）
├─ portal/
│  ├─ __init__.py
│  ├─ app.py                    # FastAPI app + 路由
│  ├─ auth.py                   # 共享密码 + cookie
│  ├─ sessions.py               # 生命周期：DB/状态机/spawn/监视/清理
│  ├─ gateway.py                # 固定 31000 TCP 网关：HELLO(token)/4 API/state.bin 读写
│  ├─ buffers.py                # state.bin mmap 封装（C++ ABI 的 Python 镜像、seqlock 读取）
│  ├─ worlds.py                 # world 校验 + 上传（凸性等）
│  ├─ vehicles.py               # vehicle 校验 + 上传
│  ├─ templates/{login,index,session,worlds,vehicles}.html
│  └─ static/{app.js, style.css}
├─ worker/
│  ├─ __init__.py
│  ├─ session.py                # worker_main：worldgen/Xvfb/webots/监督/stop
│  ├─ worldgen.py               # world.json+vehicle.json+track.png → world.wbt + scene.txt
│  ├─ postproc.py               # BGRA→RGB888、白雾（凸多边形）、OSD、processed 槽
│  └─ state.py                  # state.bin Python 镜像（读写、ABI 常量、测试 reader）
├─ controllers/
│  ├─ car_bridge/main.cpp       # 采样/执行器模型/raw 帧/IMU/pose/reset（零网络）
│  ├─ freecam/main.cpp          # Supervisor 自由相机 + pause/resume/reset（零网络）
│  └─ common/{state_buffer.h, scene_text.hpp, models.hpp, protocol.h}
├─ client/
│  ├─ fogsim_client.h           # 单头 C99 header-only（含 HELLO(token)）
│  ├─ fogsim_client.py
│  ├─ examples/{line_follow.c, line_follow.py}
│  └─ README.md
├─ worlds_sample/
│  └─ demo/{world.json, track.png}
├─ vehicles_sample/
│  └─ demo_car.json
├─ tests/
│  ├─ conftest.py
│  ├─ test_protocol.py          # 含 HELLO/ERROR/边界
│  ├─ test_buffer_abi.py        # C++/Python ABI parity + seqlock
│  ├─ test_validators.py        # world/vehicle（凸性/4MiB/fps/physics）
│  ├─ test_worldgen.py          # 关键节点 + 坐标映射
│  ├─ test_osd_projection.py    # 投影单测
│  └─ test_integration.py       # 起会话 + token + 4 API + 生命周期
└─ docs/
   ├─ DESIGN.md                 # 本文档
   └─ BENCH.md                  # P0 基准测试记录
```

## 14. 里程碑与任务清单

### P0 探针（先证明技术可行，1–2 天）

- [ ] 0.1 Dockerfile 能从零构建（含 pytest/httpx）；容器内 `webots --version` 正常
- [ ] 0.2 Xvfb `-displayfd` 起 display；headless 加载最小 `.wbt`；验证 `--mode=fast` / `--mode=realtime`；`--no-rendering` 与 Camera 并存
- [ ] 0.3 相机 buffer 复核（BGRA/行序/时间戳）；记录进 `common` 注释
- [ ] 0.4 Q1 骨架：`state_buffer.h` + `worker/state.py`（magic/version/偏移表、seqlock、双缓冲、ABI 自检 + parity 测试）
- [ ] 0.5 car proto + world 模板（含地面碰撞体、`coordinateSystem "EUN"`、电机 maxVelocity/controlPID）；车能站立/被 set velocity 走
- [ ] 0.6 Supervisor API：读 CAR 位姿、设 FREECAM 自身位姿、`simulation_set_mode(PAUSE)`、`node_reset_physics`；**`wb_robot_step(0)` 暂停轮询与恢复实测**
- [ ] 0.7 car_bridge + freecam 通过 state.bin 跑通（raw 帧/IMU/pose ↔ 输入槽）；worker 后处理最小版；Python 小脚本直读 state.bin 读 FB/IMU
- [ ] 0.8 OSD 投影用已知坐标障碍物校准（离屏截图对照）；记录相机安装→像素的公式
- [ ] 0.9 benchmark：单会话 steps/s、多会话（4/8）CPU/内存、llvmpipe 实际 fps → 填 `docs/BENCH.md`

**DoD**：headless webots + state.bin 链路可跑；FB/IMU 字节正确；舵机/电机指令在 fast 模式可观测车动；暂停/恢复可用。

### P1 API 闭环（2–3 天）

- [ ] 1.1 舵机标定插值 + 死区/限速/一阶（servo_deg 域→最后标定）；电机双通道模型
- [ ] 1.2 IMU 噪声/偏置（固定 seed）+ 契约轴转换；世界/车辆快照 + scene.txt 生成
- [ ] 1.3 portal TCP 网关：HELLO(token)/4 API/ERROR/单连接/BUSY/NO_FRAME；`state.bin` 路由
- [ ] 1.4 单头 C 客户端（token 握手/TCP_NODELAY/流同步）+ Python 客户端
- [ ] 1.5 line_follow 示例；默认 demo 世界 + 默认车辆（track.png + world.json + vehicle.json）
- [ ] 1.6 fast 模式集成测试（含"读取 state.bin 观测位姿变化"）

**DoD**：示例算法带 token 连 31000 驱动车在赛道行驶；进雾区 fb 变白（凸多边形）。

### P2 平台化（3–4 天）

- [ ] 2.1 portal 登录/主页/启动表单（world+vehicle+token）/DB/状态机/token 规则（活跃唯一、303 重入）
- [ ] 2.2 生命周期：spawn worker、监视线程、超时、stop/cleanup、reconcile、保留策略
- [ ] 2.3 观看页：MJPEG 双视角（cam/free）、鼠标 orbit/pan/zoom、暂停/重置/停止
- [ ] 2.4 world/vehicle 列表/校验/上传（含 overwrite、凸性、4MiB）
- [ ] 2.5 compose（8000+31000、bind mount、stop_grace_period）；两会话并发 + 同 token 重入
- [ ] 2.6 会话页 session.json、API 地址展示

**DoD**：§12.1 e2e 手动清单全过。

### P3 增强

- [ ] 3.1 OSD 射线扫描 + 投影 + 叠加（白雾之上）
- [ ] 3.2 调优项（相机帧延迟、JPEG 质量、fps 降级档、freecam 帧率）
- [ ] 3.3 文档/BENCH/示例完善

## 15. 默认参数汇总（可改，集中在 world.json / vehicle.json / env）

| 项 | 默认 |
|---|---|
| framebuffer | 640×480 RGB888，fps 目标 30 → `sample_steps=3`（实际 33.3fps），FOV 60°（水平） |
| basicTimeStep | 10 ms（100 Hz）；IMU 快照 100 Hz |
| 会话模式 | realtime（测试 fast） |
| 自由视角 | 初始自动框住全场地；鼠标：左键 orbit / 右键 pan / 滚轮 zoom；俯仰 5°–85°；距离 0.3–50m；分辨率 640×360；每 3 步采样 |
| servo | tau 0.08 s、max_rate 300°/s、deadband 1°、latency 0 |
| motor | tau 0.15 s、max_accel 2 m/s²、max_speed 3 m/s |
| 标定默认 | `[-45°, -0.5rad] [0, 0] [45°, +0.5rad]` 线性 |
| 车辆物理默认 | mass 1.5 kg、body 0.50×0.35×0.18 m、ground_clearance 0.01 m、tire_friction 1.0、steering_limit 0.50 rad、self_collision false |
| 相机安装默认 | mount x=0.20 y=0.0 z=0.15 m，pitch 0° |
| IMU 噪声 | accel σ 0.02、gyro σ 0.005、bias 全 0；RNG 固定 seed（`randomSeed=1`） |
| OSD | 默认关闭；range 1.5 m；scan_angles 60（条）；color (255,0,0) |
| 端口 | HTTP/MJPEG 8000；TCP API 网关 31000（`FOGSIM_API_PORT`） |
| token | 用户输入；`^[A-Za-z0-9_.-]{1,64}$`；活跃会话唯一；结束释放 |
| 生命周期超时 | 握手 5s；启动 45s；worker 心跳 5s；sim 停滞 5s；stop 等 worker 8s；TERM→KILL 3s |
| 会话保留 | 最近 50 个 / 7 天（`state.bin` 终态即删） |
| MAX_SESSIONS | 0 = 不限（可选软上限） |
| 密码 | env `FOGSIM_PASSWORD`（未设默认 `fogsim` + 警告） |
| JPEG 质量 | 80（视图流） |
| 缓冲区 | `state.bin`（mmap，双缓冲 + seqlock；~6.5MB/会话） |

## 16. 风险与 P0 必验项

1. **Webots 无头 OpenGL**：Xvfb + llvmpipe 是否支持 Webots 所需 OpenGL 3.3+；备选：挂 `/dev/dri`；`--no-rendering` 是否影响 Camera 渲染（`--no-rendering` 只关主视口，Camera 仍需 offscreen 渲染，需实测）
2. **相机/纹理细节**：BGRA/top-left 已确认，但 Plane 纹理 U/V 朝向与图片翻转、`wb_camera_get_image` 生命周期（每步复制）需 P0 复核
3. **IMU 轴/重力**：`coordinateSystem="EUN"` 下 Accelerometer/Gyro/InertialUnit 的返回值与契约车体系（x前 y左 z上）映射——写单测固化
4. **Supervisor 与暂停**：`simulation_set_mode(PAUSE)` 后 freecam 的 `wb_robot_step(0)` 轮询/恢复实测；`node_reset_physics`；写自身/他人 translation/rotation 字段；暂停中 reset 的生效顺序（"恢复后第一步"）
5. **软重置协同**：reset 计数器同时被两 controller 消费；car_bridge 的 baseline/seq 归零与 worker processed 槽的一致性；暂停/恢复边界
6. **资源消耗**：llvmpipe 下帧率；多会话（4/8）并发的 CPU/内存/稳定性；**无实例上限**下的退化行为与软上限建议值
7. **Webots 离线资产缓存**：无网环境仍能加载
8. **state.bin ABI/seqlock**：C++ 写、Python 读的内存序（x86_64 假设）；双缓冲 + 版本复核避免撕裂；ABI parity 测试必须在 P0 通过
9. **电机内环**：worldgen 的 `maxVelocity`/`controlPID` 调参能否让舵机/速度响应贴近 §6 模型（位置环滞后、扭矩/打滑）；`maxTorque` 确认
10. **坐标映射**：2D ↔ Webots XZ 与 yaw 符号；转向 +Y 左转 vs 契约"标定表定符号"；OSD 投影与真实相机成像对齐（用已知障碍校准）
11. **网关/MJPEG 稳定性**：单端口多会话；慢客户端/断线重连；高负载下事件循环不阻塞（大帧拷贝/编码移线程池）
12. **`--stdout/--stderr`**：controller 输出重定向格式与日志采集
13. **生命周期边界**：容器重启 reconcile 的 killpg 安全（env 标记校验）；Xvfb `-displayfd` 在容器 PID 空间内可用性

## 17. 待确认的默认值（可后改）

- 工程名 `fogsim`；Webots 版本 `R2025a`（以构建时最新稳定版替换亦可）
- 会话默认 `realtime`；`fast` 仅测试用
- 会话保留数量/天数、超时数值、缓冲区大小等见 §15
- 仅凸多边形雾区、OSD 画点为 3×3 红点、投影取"摄像头同高竖直面点"
- token 规则（用户输入、活跃唯一、303 重入）
- 其余见 §15 默认参数表

已定（v1.2）：主机被动 + mmap 状态缓冲区；固定 31000 网关 + HELLO(token)；用户提供 token（活跃唯一/可重入）；MJPEG 拉流；无实例上限、无槽位；生命周期管理（状态机/超时/pgid/reconcile）；采样按仿真步对齐；`vehicle.json` 含物理/相机安装/OSD；vehicle 上传；world 凸雾区；`coordinateSystem "EUN"`；地面碰撞体。
