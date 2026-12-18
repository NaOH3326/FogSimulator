# FogSim v2 详细工作文档

> 文档版本：v1.5（2026-12-18）· 状态：v2.1 增补已实现
> 用途：换到主力机开发的自包含工作文档。实现时以本文档为权威；与旧仓库 FogRescueSimulator 无任何依赖关系。
> 工作名：`fogsim`（可改）
> v1.4 相对 v1.3 的变更摘要（冲突处以 **§18** 为准）：
> - **协议 v2**：HELLO proto_ver=2；GET_FB 仅返回真实相机 JPEG（不再传 RGB888，`format=1,mode,quality`）；新增 `CAM_INIT/CAM_INIT_OK`、可选 `PUT_PROC` 回传 + NO SIGNAL；`user/` 独立 SDK（C99/Python）。
> - **真实相机原则**：`fog_polygons` 整帧涂白与 OSD 不再进入相机/API/Web Camera View；环境光照由 envconfig 生成 Webots `Background`/`DirectionalLight`，雾由 worker 相机后处理按深度施加（仅车载相机，Free View 不受影响）。
> - **state.bin ABI v2 (`FOGSBUF2`)**：raw/camera-fullres/free/fb(JPEG)/user(JPEG)；`cam_init` 请求/应用配置块；默认渲染 1280×720。
> - **envconfig**：环境/传感器扰动独立 JSON（fog/lighting/camera/imu），默认 ideal，Web 管理/会话选择/快照；car_bridge IMU 扰动。
> - **平台运维**：会话删除（终态 Delete / 活跃 Stop & Delete / Clear finished）；容器 entrypoint 按 UID/GID 修复 `./data` 并降权；MJPEG q88 + 缓存；VirtualGL/EGL 硬件渲染 + 自动回退。
> v1.3 相对 v1.2 的变更摘要：
> - 明确三套帧（契约 FLU / Webots local / `coordinateSystem="EUN"` 传感器）及逐设备转换（`frames` 模块 + P0 数值单测）；修正驱动关节轴为横向 Z；IMU 改为「先转契约系再加 bias/噪声」，加 `imu_seed`。
> - 状态缓冲移入 tmpfs：`/dev/shm/fogsim/<sid>/state.bin`；compose `shm_size: 2g`（约 250 会话预算）；不再写宿主磁盘。
> - 命令模型改为 level + epoch：`desired_paused`(u8) 与 `reset_epoch`(u64)，删除三个命令计数器；输入槽/自由相机状态**单一写者=portal**；新增 raw/processed/IMU 的 `epoch/valid`，worker 后处理靠 epoch 刷新；reset 清零输入由 portal 完成。
> - 明确 reset-while-paused：freecam 立即复位位姿、`sim_state` 保持 paused（不触发停滞误判）；API 侧生效推迟到恢复后第一步；`/s/<token>/pause|resume|reset` 幂等。
> - 车体改为可见实体模型（底盘盒 + 4 轮 Cylinder + 相机小盒 + 简单配色）；默认几何/相机安装/ground_clearance 调整使轮与相机在底盘盒外；新增 `wheel_width_m`/`wheel_mass_kg`；声明**物理精度非目标**（用户侧轮速闭环负责一致性）。
> - Webots 会话布局改为 `<sid>/worlds/world.wbt` + `<sid>/controllers/`，webots `cwd=<sid>`，纹理绝对路径；`scene.txt` 含 `state_path/imu_seed` 等。
> - 名称/token 正则收紧为 `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`（禁前导点，天然排除 `.`/`..`）；补校验上限、原子上传、缺失路由、host 拆端口、htmx 本地化。
> - 协议澄清（HELLO 校验/重复 HELLO/stopping、SET 无 ack 与 ERROR 顺序、packed FB 头、SO_KEEPALIVE、错误码表）；保留 `format=1`(JPEG) 占位并标注 RGB888 带宽风险。
> - 启动超时统一 45s；字段级唯一写者；优雅退出加 `--timeout-graceful-shutdown 5`、并行停会话；reconcile 按 pgrp+FOGSIM_SID 清理残留；补 `.dockerignore`/锁版本 requirements；测试补 lifecycle/semantics/C++ 单测；白雾归 P1、OSD 归 P3。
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
| 22 | token | 启动会话时由用户输入；`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`（禁前导点，天然排除 `.`/`..`）；活跃会话内唯一；结束后释放可复用；同 token 重复启动 → 进入现有会话 |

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
| 容量 | **不设硬上限**（`MAX_SESSIONS` 为可选软上限，默认 0 = 不限），实际受 CPU/RAM 约束；参考：每会话 ~2–3 线程 / ~1.5GB RAM（P0 实测）；`state.bin` 占 tmpfs ~6.5MB/会话（`shm_size` 预算，compose 默认 2g ≈ 250 会话） |
| 固定端口 | Web/流：`8000`；TCP API 网关：`31000`（env `FOGSIM_API_PORT`）；compose 只映射这两个端口 |
| 会话资源命名 | 目录 `/data/sessions/<sid>/`；状态缓冲 `/dev/shm/fogsim/<sid>/state.bin`；display 由 `Xvfb -displayfd` 自动分配；无固定端口/显示号 |

## 3. 技术选型与复用清单

| 能力 | 选型 | 说明 |
|---|---|---|
| **仿真引擎** | **Webots R2025a**（Apache-2.0，构建时固定版本） | 物理（ODE）、Camera、Gyro、Accelerometer、InertialUnit、HingeJoint/RotationalMotor、world/PROTO、C/C++ controller API、Supervisor API、无头运行（`--batch --mode=fast/realtime`、`--stdout --stderr`、`--no-rendering`） |
| Web 后端 | Python 3.12 + FastAPI + Uvicorn（单进程） | portal：HTTP + MJPEG + asyncio TCP API 网关（31000）+ 会话编排 |
| 前端 | Jinja2 + htmx（本地 `/static/htmx.min.js`，离线可用）+ 原生 JS | 仅 5 个页面；视图用 `<img src=...mjpg>` 拉流；不引入 SPA 构建链 |
| 数据库 | SQLite（`/data/fogsim.db`，WAL） | 会话元数据与 token |
| 图像处理 | opencv-python-headless | 读 PNG、BGRA→RGB、JPEG 编码（视图流） |
| 跨进程状态 | mmap 共享缓冲区（`/dev/shm/fogsim/<sid>/state.bin`，tmpfs，seqlock + 双缓冲 + epoch/valid） | 会话内唯一数据交换通道；无 Queue/Pipe/socket |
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
- Motor：`maxVelocity` 默认 10 rad/s 且是硬上限（必须按最大车速设置）；`acceleration` 默认 -1（不限）；`minPosition=maxPosition=0` 表示不启用软限位；位置控制 PID 默认 `10 0 0`；`maxTorque` 默认 10 N·m（粗刚体小车过大会翻车，P0 实测定为 0.5 N·m）；**速度控制需先 `wb_motor_set_position(tag, INFINITY)` 再 `wb_motor_set_velocity`**。
- WorldInfo：`coordinateSystem` 默认 `"ENU"`（本项目显式设 `"EUN"`，物理竖直轴为 Y）；`gpsCoordinateSystem "local"` 是 **WorldInfo** 的字段（R2025a 的 GPS 节点没有该字段），返回 Webots 笛卡尔坐标。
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
│   · /s/<token>/{pause,resume,reset,stop}：写 desired_paused/reset_epoch / 走生命周期                 │
│        │ 每次"启动"：snapshot world+vehicle → /data/sessions/<sid>/ → Popen(worker, own session)    │
│        ▼  (全部进程在同一 pgid；停止/异常用 killpg)                                                 │
│  worker 子进程（每会话一个；无监听端口、无推流）                                                     │
│   · 会话快照：world.json / vehicle.json / track.png 复制进会话目录                                  │
│   · worldgen：worlds/world.wbt + scene.txt + controllers/ 复制（webots cwd=<sid>）                   │
│   · 建 /dev/shm/fogsim/<sid>/state.bin（tmpfs；magic/version/ABI 自检；帧槽/输入/epoch/心跳）      │
│   · Xvfb -displayfd；webots --batch --mode=realtime --stdout --stderr worlds/world.wbt             │
│   · 后处理线程：读 raw 相机帧（BGRA+pose+ts）→ RGB888 → 白雾（凸多边形）→ OSD → 写 processed 槽      │
│   · 监督：webots 退出码 / 启动超时 / stop_flag / 心跳                                               │
│        │ spawn（同一进程组）                                                                        │
│        ▼                                                                                          │
│  webots-bin 进程（加载 worlds/world.wbt）                                                          │
│   ├─ car_bridge 控制器（普通 Robot，零网络 I/O）：采样 Camera/Gyro/Accel/GPS/InertialUnit → 写缓冲； │
│   │    读输入槽 + reset_epoch → 舵机/电机模型 → 关节；重置 → 清状态/seq/baseline/valid             │
│   └─ freecam 控制器（Supervisor，零网络 I/O）：自由相机（读绝对相机状态）；follow desired_paused     │
│        （暂停时 wb_robot_step(0) 轮询）；reset_epoch（写 CAR 位姿 + reset_physics）；写 sim_state     │
│                                                                                                  │
│  state.bin = /dev/shm/fogsim/<sid>/state.bin（tmpfs mmap，seqlock + 双缓冲，latest-wins）            │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
   算法端（PC/目标板） ──TCP :31000 + HELLO(token)──▶ portal 网关 ──▶ 会话 state.bin
   浏览器 ──HTTP :8000（cookie + /s/<token>/…）──▶ portal ──▶ MJPEG 拉流 / 控制
```

### 4.2 进程模型

- 单容器；portal 主进程（uvicorn workers=1）+ 每会话 spawn 一个 worker 子进程（`subprocess.Popen(..., start_new_session=True)`；不用 fork，避免与 uvicorn 线程冲突）。
- 每会话资源四件套：worker 进程（pgid 领队）、Xvfb 进程、webots 进程（内含两个 controller 子进程）、`/dev/shm/fogsim/<sid>/state.bin`（tmpfs 文件，mmap）。**无固定端口/显示号/槽位**。
- 停止：portal 置 `stop_flag` → worker 依序终止 webots（SIGTERM→SIGKILL）与 Xvfb → 退出；portal 超时后用 `killpg` 兜底。
- 容器/portal 重启：启动时 reconcile（见 §9.6）。

### 4.3 资源分配表

| 资源 | 规则 |
|---|---|
| HTTP/流/MJPEG | `0.0.0.0:8000`（compose 映射） |
| TCP API 网关 | `0.0.0.0:31000`（`FOGSIM_API_PORT`；compose 映射）；所有会话共用，token 分发 |
| X display | `Xvfb -displayfd <fd>` 自动选择空闲 display（无需命名规则） |
| 会话目录 | `/data/sessions/<sid>/`（停止后按保留策略清理，默认保留最近 50 个 / 7 天） |
| 状态缓冲区 | `/dev/shm/fogsim/<sid>/state.bin`（tmpfs；~6.5MB/会话；终止即删；`shm_size: 2g`） |
| 世界目录 | `/data/worlds/<name>/{world.json, track.png}`（共享、持久） |
| 车辆目录 | `/data/vehicles/<name>.json`（共享、持久） |
| 状态库 | `/data/fogsim.db`（SQLite WAL） |
| 会话快照 | `/data/sessions/<sid>/{world.json, vehicle.json, track.png}`（启动时复制，隔离后续编辑） |

### 4.4 IPC 一览（全部经 state.bin）

状态缓冲区：`/dev/shm/fogsim/<sid>/state.bin`（tmpfs 文件，mmap）。**除本表声明的唯一写者外，任何进程不得写对应字段**；`reset_epoch` 是唯一的跨进程 reset 命令，所有 reset 动作由它驱动。

| 内容 | 写者（唯一） | 读者 | 同步 |
|---|---|---|---|
| 相机 raw 帧（BGRA）+ `epoch`/`seq`/`capture_ns`/`pose`/`valid` | car_bridge | worker 后处理 | 双缓冲 + seqlock（latest-wins） |
| 相机 processed 帧（RGB888，白雾+OSD 已叠）+ `epoch`/`seq`/`capture_ns`/`valid` | worker 后处理 | portal（API 网关、cam.mjpg） | 双缓冲 + seqlock |
| IMU 快照（6f + `ts_ns` + `epoch`/`valid`） | car_bridge | portal（API 网关） | seqlock |
| freecam 帧（RGB888）+ `seq`/`ts`/`valid` | freecam | portal（free.mjpg） | 双缓冲 + seqlock |
| 输入槽：`servo_deg` / `left_mps` / `right_mps` + `input_seq` | **portal 网关（唯一写者）**；reset 清零也由 portal 写（写 0 并 ++`input_seq`） | car_bridge | seq 标记 + seqlock；latest-wins |
| `desired_paused`（u8：0=running，1=paused） | portal | freecam（每步比较并跟随，天然幂等/可重入） | 原子字节 |
| `reset_epoch`（u64，portal 每次 reset ++） | portal | car_bridge / freecam / worker 后处理 | 原子 64-bit；各自维护 `last_applied_epoch` |
| 自由相机期望状态（`target[3]`、`distance`、`azimuth`、`elevation` + `cam_seq`） | worker 写入初值；之后就绪后**仅 portal** 写 | freecam | seqlock；绝对量 latest-wins（不丢最终状态） |
| `sim_state`（running/paused） | **freecam（唯一写者）** | portal / worker | 原子字节 |
| `sim_step_ctr`、`sim_time_ns` | **car_bridge（唯一写者）** | portal / worker | 原子写（对齐 64-bit，单调） |
| `car_ready` / `freecam_ready` / `worker_ready` | 各自进程本身 | portal | 原子字节 |
| `worker_heartbeat_wall_ns`、`stop_flag` | worker | portal / worker | 原子写 |

- 大小（默认 640×480 相机 / 640×360 自由视角）：raw 2×(1.23MB)+processed 2×(0.92MB)+free 2×(0.69MB)+控制块 ≈ **6.5MB/会话**（tmpfs 内，不写宿主磁盘；compose 默认 `shm_size: 2g` → 约 250 会话预算，`MAX_SESSIONS` 可软限制）。
- 同步：帧槽 = 双缓冲 + seqlock（写者先写 inactive 槽，发布后原子切换 active index 与版本；读者读 active index，复制后复核版本，被覆盖则重读重试）；小字段 = seq/计数器。**任何写者都不等待读者**（passive host）。
- **reset 语义（唯一命令路径）**：portal 收到 reset → ① 写输入槽为 0 并 ++`input_seq` → ② ++`reset_epoch`。各读者比较 `reset_epoch` 与本地 `last_applied_epoch`：
  - `car_bridge`：模型状态归零（servo_cur=v=0）、`baseline=wb_robot_get_time()`、`seq=0`、清 raw/IMU 的 `valid` 并采用新 epoch；在下一次正常运行步执行（暂停中则恢复后第一步）。**car_bridge 永不写输入槽**。
  - `freecam`：立即写 CAR 位姿 + `wb_supervisor_node_reset_physics(car)`（暂停中也可做）；`sim_state` 保持不变（暂停仍是 paused）。
  - `worker 后处理`：发现 raw epoch 变化（或 raw `valid=0`）→ 写 processed 槽 `valid=0`、`epoch=新`、`seq=0`；新 epoch 的 raw 帧到来后重新发布。暂停中 API 仍返回旧快照（reset 尚未在 car_bridge 生效）；恢复后第一步起 GET 返回 `NO_FRAME` 直到新帧。
- **命令排序**：pause/resume 用 level（`desired_paused`）而非事件计数，快速连点/重入天然幂等，最终状态以最后一次为准；reset 用单调 `reset_epoch`，多次快速 reset 合并为最终一次（对结果无影响）。
- ABI 单一真源：`controllers/common/state_buffer.h`（C++ 结构、固定偏移常量、`static_assert`）与 `worker/state.py` 的 Python 常量镜像；文件头写 magic(`FOGSBUF1`)/version/size/偏移表；worker 映射时自检，不一致立即 failed。单测校验 parity。
- **内存序**：C++ 侧 seq/epoch/valid 必须用 `std::atomic`（acquire/release）或显式 fence，不得用普通读写（编译器会重排）；Python 侧（CPython + x86_64 TSO）写侧先写字段再写版本、读侧先读版本后复核。帧内字段按 packed 布局逐字段 `memcpy`/解码，禁止直接结构体强转（`capture_ns` 等在 packed 头内非自然对齐）。

### 4.5 会话生命周期（概要，细节见 §9.6）

1. 用户填 world + vehicle + token 点"启动" → portal 校验（schema + 文件）→ [若该 token 有活跃会话 → 303 `/s/<token>?existing=1` 进入现有会话] → 分配 `sid`、建会话目录与快照、DB 插 `starting` → spawn worker → 303 `/s/<token>`（页面轮询 starting）。
2. worker：建 `/dev/shm/fogsim/<sid>/state.bin` + 初始化自由相机初值 → worldgen（`worlds/world.wbt` + `scene.txt`）→ Xvfb → webots → 两 controller 置 ready → worker 置 ready；portal 监视线程置 `running`。
3. 浏览器经 `/s/<token>/…` 观看/控制；算法连 `host:31000` 发 `HELLO(token)` 后用 4 API。
4. Stop → `stopping` → worker 清理子进程 → 退出 → `stopped`，释放 token（可复用），删除 tmpfs 状态缓冲。
5. 任意阶段异常 / 超时 / 容器重启 → `failed`（message=日志尾部）并清理进程组与缓冲区；token 释放。
6. pause/resume = portal 写 `desired_paused`（level）；reset = portal 写输入槽 0 + ++`reset_epoch`（细节见 §4.4/§9.6）。

## 5. 对外 API 规格（核心契约，实现必须严格遵守）

### 5.1 传输层

- **TCP，固定入口端口 `31000`**（`FOGSIM_API_PORT`）；所有会话共用，靠 token 分发；会话页显示 `API: <host>:31000`。
- 全部**小端（little-endian）**；帧格式：`[u8 type][u8 rsv×3][u32 payload_len][payload]`（帧头 8 字节）。
- **握手**：连接后 5s 内客户端必须发送 `HELLO`；失败/超时 → 断开。HELLO_OK 之前只接受 HELLO，其他 type → `ERROR BAD_STATE` 并断开。HELLO 校验：`payload_len == 2 + token_len`、`token_len ∈ [1,64]` 且 token 匹配正则（§1.3 #22）、`proto_ver == 1`；否则分别回 `BAD_LEN` / `BAD_TOKEN` / `BAD_VERSION` 并断开。
- 握手成功后：`0x00`（重复 HELLO）等握手专用 type → `ERROR BAD_STATE` 并断开；未列出的未知 type → `ERROR UNKNOWN_TYPE` 并保持连接；`payload_len > 4 MiB` → `ERROR BAD_LEN` 并断开；已知 type 但 payload_len 不符 → `ERROR BAD_LEN` 并断开（无法安全重同步）。
- **单客户端（每个 token 同时 1 条连接）**：同 token 第二个连接 → `ERROR BUSY` 并关闭；断开后可重连，仿真不中断。服务端与客户端均设 `SO_KEEPALIVE`（半开连接可被回收）；网关在会话停止/失败时主动关闭连接。
- 握手只按会话 DB 状态判定：`running/paused` 成功；`starting` → `ERROR NOT_READY`；`stopping/stopped/failed` 或 token 无活跃会话 → `ERROR BAD_TOKEN`；`proto_ver≠1` → `ERROR BAD_VERSION`。失败均断开；SDK 遇到 `NOT_READY` 返回负码由调用方重试（不内部重试）。
- **请求-响应规则**：`SET_SERVO` / `SET_MOTORSPEED` 无成功回包；`GET_FB` / `GET_IMU` 按请求顺序各回一帧；`ERROR` 帧可能出现在任意位置（例如 SET 参数违规后、紧跟着的下一次 GET 之前），客户端必须按 `type` 分流，不能假设下一条一定是 GET 的应答。不引入 request id（单连接串行使用）。**客户端与网关都设 `TCP_NODELAY`**。
- 建议算法端循环节拍：`get_fb`（按 `seq` 判断是否新帧）→ 计算 → `set_servo` / `set_motorspeed` → 下一轮（频率由算法自定）。**带宽提示**：FB 为 RGB888 640×480 ≈ 0.92MB/帧，按 33.3fps 计约 30.7MB/s（~246Mbps）；目标板链路为百兆/无线时须控制轮询节拍或降低 fps/分辨率（`format=1` JPEG 为预留项）。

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

> FB/IMU payload 为 **packed 布局**：`capture_ns` 位于 FB 头偏移 12（非 8 字节对齐），C 客户端必须逐字段解包（`memcpy`/移位），禁止直接结构体强转。

**IMU（0x82）payload 布局（32 字节）**：

```
f32 ax, ay, az   // 加速度 m/s²（含重力）
f32 gx, gy, gz   // 角速度 rad/s
u64 ts_ns        // 采样时刻的仿真时间 ns
```

### 5.3 语义约定

- **latest-wins**：SET 立即覆盖目标值（不排队）；GET 立即返回最新快照（**不阻塞等待新帧**；没新帧返回上一帧/上一采样，`seq` 不变）。客户端应比较 `seq` 决定是否处理新帧，并按自身周期节流（重复 GET 会重发 ~0.92MB 整帧）。
- **首帧前/重置后**：尚无有效快照时 `GET_FB`/`GET_IMU` 立即回 `ERROR NO_FRAME`（客户端自行重试）。reset 生效时刻见下。
- 时间戳均为**仿真时间 ns**，会话开始（或 reset 生效后）为 0 起；暂停时冻结。`capture_ns` = car_bridge 调用 `wb_camera_get_image` 所在步的 `sim_time − baseline`（P0 校验与实际渲染步偏差）。
- 单位与坐标系约定：

| 量 | 单位 | 约定 |
|---|---|---|
| `servo_deg` | 度 | 相对中位，可正可负；正方向由 vehicle 标定表定义（标定表给出 deg→wheel_rad，符号即翻转）；标定后 `wheel_rad > 0` 约定为**左转**（绕 Webots +Y 正向；P0 单测） |
| `left_mps` / `right_mps` | m/s | 正 = 前进；分别对应左轮组、右轮组 |
| 契约车体系 | — | **x 前、y 左、z 上（右手系 FLU）**；所有对外数值一律契约系 |
| Webots 内部几何 / `GPS.local` | — | 车头朝 +X、Y 上时右手系决定 +Z 指向车体**右侧**（内部局部系 x 前 y 上 z 右）。内部向量 → 契约：`(x, -z, y)`；2D pose：`x_2d = X_gps`、`y_2d = -Z_gps` |
| `coordinateSystem="EUN"` 传感器读数（R2025a P0 实测） | — | 实测 Accelerometer/Gyro 分量仍在 Webots 局部系（x 前、y 上、z 右），因此与 local 相同映射：`(x, -z, y)`（静止重力 `(0,9.81,0)`→契约 z +9.81；前进加速 +X；左转 gyro 沿 +Y）。**InertialUnit 航向是返回数组第 2 分量 `rpy[1]`**（绕 +Y/上，左转为正；`rpy[2]` 不是 yaw）。已写入 `controllers/common/frames.hpp` + 单测锁定；业务代码禁止另写轴变换 |
| 加速度 | m/s² | 原始值，**含重力**（Webots Accelerometer 语义；静止 ~9.81 沿车体上轴；契约 z 轴 ≈ +9.81） |
| 角速度 | rad/s | 原始值 |
| framebuffer | — | RGB888，w×h 由 `vehicle.sensors.camera` 决定（默认 640×480）；processed 帧已叠白雾/OSD |

- **越界**：`servo_deg` 与目标速度按 vehicle 配置**钳位**（不报错）；**非有限数（NaN/Inf）的 SET 直接忽略**。
- **暂停**：GET 返回冻结快照（seq/ts 不变）；SET 只写输入槽（恢复后按模型生效）；连接保持；自由视角保持最后一帧（cam 指令仍写入，恢复后生效；若 P0 证实暂停中 `wb_robot_step(0)` 可渲染则允许刷新）。
- **重置**：软重置。portal 写输入槽 0 并 ++`input_seq`，随后 ++`reset_epoch`（§4.4）。**运行中**：生效于下一条仿真步——seq/ts 归零、输入槽 0、模型内部状态清零、车体位姿回 start；生效后至新帧产生前 GET 回 `NO_FRAME`；TCP 连接不中断。**暂停中**：freecam 立即复位车体位姿与物理速度，`sim_state` 保持 `paused`（DB 仍 paused，不触发 sim 停滞检查）；API 侧生效（基线/seq/输入/模型/NO_FRAME）推迟到恢复后的第一步。
- **错误处理默认值**：已知 type 但 payload_len 不符 → `ERROR BAD_LEN` 并断开（无法安全重同步）；`payload_len > 4MiB` → `ERROR BAD_LEN` 并断开；未知 type → `ERROR UNKNOWN_TYPE` 并保持连接；握手超时/非法 → 断开。错误码见 §10.1 枚举。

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
- **实体/可视化模型（worldgen 生成，给人类 GUI 看）**：简单刚体外观 —— 底盘 `Box`（`body_size_m`，居中于 `ground_clearance + body_size_m[2]/2`）+ 4 个 `Cylinder` 车轮（`wheel_radius_m` × `wheel_width_m`，轴沿横向 z，轮心 `x=±wheelbase/2, y=±track_width/2, z=wheel_radius_m`）+ 挂在 `mount` 处的相机小盒；用简单 `PBRAppearance` 颜色区分（底盘/轮/相机）。**几何约束（校验强制）**：轮子在底盘两侧可见（`body_size_m[1]/2 ≤ track_width_m/2 − wheel_width_m/2`）、相机安装点在底盘盒外、`ground_clearance_m` 默认 0.03 以避免托底；`selfCollision false`。
- 几何放置参数：`wheelbase_m`、`track_width_m`、`wheel_radius_m`、`wheel_width_m`（默认 0.027）、`body_size_m`、`ground_clearance_m`（默认 0.020）；相机安装位姿见 `sensors.camera.mount`（以地面原点计，默认 C1 车前端上方 `(0.085, 0, 0.20)`，俯仰 `-5°`）。
- 参数（`vehicle.vehicle`）：`wheelbase_m`、`track_width_m`、`wheel_radius_m`、`wheel_width_m`、`servo_calibration[]`、`physics{...}`（§7.5）
- **物理精度声明**：Webots ODE 只提供“可驾驶、可碰撞”的粗刚体（底盘 + 4 轮质量块、摩擦接触）；**不追求精确动力学/轮胎模型/惯量标定**。真实速度一致性由**用户算法侧的车轮闭环**负责（模拟器只做 §6.2/§6.3 的开环 API 特性模型）；轮质量/惯量用简单默认值（`wheel_mass_kg` 默认 0.03，总质量近似 `mass_kg + 4·wheel_mass_kg`），不在此处调参。默认 `demo_car` 按逐飞 C1 车模尺寸：总长 200 mm、总宽 180 mm、高 80 mm，轮径 64 mm、轮宽 27 mm，轴距 132 mm、轮距 153 mm，质量 0.65 kg，驱动电机扭矩按质量缩放。
- 初始位姿 = `track.start`；运动学/动力学由 **Webots ODE 物理**驱动（不自己写积分）

### 6.2 舵机模型（servoangle）

输入：`servo_deg`（度，相对中位）。**全部滤波在 servo_deg 域完成后，最后用标定表映射到前轮转角**：

1. 钳位到标定表 `servo_deg` 端点范围；标定后的 `wheel_rad` 再由 `steering_limit_rad` 截断（校验保证 `steering_limit_rad ≥ max|calib|`）
2. 死区：`|servo_target − servo_cur| ≤ deadband_deg` → 保持（`servo_cur` 停住；注意这会产生最多 deadband 的稳态静差）
3. 角速率限制：`max_rate_deg_s`（servo 域增量限幅）
4. 一阶收敛（`tau_s`）：`cur += (target − cur) * (1 − exp(−dt/tau))`（dt=basicTimeStep=10ms；tau→0 视为直接跟随）
5. `latency_s`：**预留**（当前校验只接受 0；非 0 视为无效配置，P3 再实现时间戳环形缓冲）
6. 输出：`wheel_rad = calib(servo_cur)`（分段线性插值）→ 转向关节目标角（rad；axis +Y，正 = 左转，P0 单测）

参数：`vehicle.actuators.servo = {tau_s, max_rate_deg_s, deadband_deg, latency_s}`

### 6.3 电机模型（motorspeed）

输入：`left_mps` / `right_mps`（目标轮线速度）

1. 钳位到 ±`max_speed_mps`
2. 加速度限制：`|Δv|/dt ≤ max_accel_mps2`
3. 一阶滞后 `tau_s`：`v += (target − v) * (1 − exp(−dt/tau))`
4. 轮角速度（Webots 驱动轴 +z 横向，前进为负角速度）：`ω_z = −v / wheel_radius_m` → `wb_motor_set_velocity`（worldgen 必须把每个轮电机 `maxVelocity` 设为 `max_speed_mps/wheel_radius_m × 1.2`，否则 Webots 默认 10 rad/s 会截断；方向由单测/P0 锁定）
5. 左轮组两轮同速、右轮组两轮同速

参数：`vehicle.actuators.motor = {tau_s, max_accel_mps2, max_speed_mps}`

**注意**：用户算法自行负责控速闭环；模拟器只做上述开环模型，无内置 PID。

### 6.4 IMU

- Webots 设备：`Gyro` + `Accelerometer`（`InertialUnit` 仅供内部求航向/pose）；设备节点旋转使 local 轴与车体一致
- 每仿真步（100Hz）采样最新值 → **先按 §5.3 的帧映射转换到契约车体系 → 再加噪声/偏置** → 写 IMU 快照
- 噪声/偏置（`vehicle.sensors.imu`）：`accel_noise_sigma`、`gyro_noise_sigma`（高斯白噪，每步独立，**固定种子 = `scene.txt` 的 `imu_seed`（默认 12345）**，reset 不重播种，保证可复现）、`bias[6]`（固定偏置，**契约系**，顺序 `ax,ay,az,gx,gy,gz`，转换后直接相加）
- 单位：accel m/s²、gyro rad/s（含重力：契约 z 轴静止 ≈ +9.81）
- Webots 事实：Accelerometer 含重力、父节点需 Physics；`coordinateSystem="EUN"` 与 `GPS.local` 的轴/符号差异按 §5.3 表由 P0 实测并用单测锁定

### 6.5 相机

- Webots `Camera` 挂在车头，安装位姿由 `vehicle.sensors.camera.mount {x_m, y_m, z_m, pitch_deg}` 给出（相对地面原点；z 从地面起算，pitch 抬头为正；yaw 默认沿车头，不配）。**安装点必须在底盘盒外**（默认 C1 车前端上方 `(0.085, 0, 0.20)`、俯仰 `-5°`、水平 FOV 120°；`near 0.01 far 60`）——校验/P0 检查不遮挡。
- **相机节点朝向（P0 实测）**：Webots Camera 设备局部轴为 `+X 光轴前、+Y 图像左、+Z 图像上`。在本项目 EUN（Y 上、2D 左 = Webots −Z）世界中，相机节点必须带 `Rx(-90°)` 基准旋转（`+Y→−Z`、`+Z→+Y`），再叠加绕相机左轴的 pitch；worldgen 用 `frames.camera_mount_axis_angle(pitch)` 生成旋转矩阵→轴角并写单测。freecam 的 look-at 旋转同样按列 `[forward, left, up]`，`left = up×f`、`up = f×left`（不可再用 `+Y=up` 的旧写法，否则画面滚转 90°）。
- 参数 `vehicle.sensors.camera`：`{width: 640, height: 480, fov_deg: 60, fps: 30, mount:{...}}`
- **采样按仿真步对齐**：`sample_steps = clamp(round(1000 / (fps · basicTimeStep_ms)), 1, 100)`，`actual_fps = 100 / sample_steps`（basicTimeStep=10ms）。默认 fps=30 → 3 步 → 33.3fps；注意 round 可能高于请求 fps（如 75 → 1 步 → 100fps；精确值请取 100/n 档），`scene.txt`/日志/会话页显示 `sample_steps` 与 `actual_fps`；fps 校验 `(0, 100]`
- `capture_ns` = 调用 `wb_camera_get_image` 所在仿真步的 `sim_time − baseline`（P0 复核与实际渲染步偏差，若滞后则在采集处按实测修正并单测）
- 尺寸约束：`width*height*3 + 24 ≤ 4 MiB`；`width,height` 正整数
- Webots 事实：buffer BGRA、top→bottom；水平 FOV（vFOV 用公式推导）；每步取图后**立即复制**再转换

### 6.6 白雾与 OSD

- **白雾**：`fog_polygons` **仅支持凸多边形**（校验强制）；判定点 = **摄像头地面位置**（车体原点 + mount 的 xy 偏移按 yaw 旋转）∈ 任一多边形（边界算内，奇偶测试）→ 整帧填 `(255,255,255)`；无渐变。**只作用于相机视角**（FB 与 cam.mjpg），freecam 视角不白。
- **OSD（P3）**：
  - 扇面：从**车体原点**（车头朝向为中心）发出 `scan_angles` 条射线（=条数；含 ±hFOV/2 两个端点，N=1 时仅中心 1 条，步进 = hFOV/(N−1)），张角 = 相机水平 FOV，最远 `range_m`
  - 障碍视为**无限高**：2D 判定 —— `barrel` = 圆（半径 `diameter_m/2`）、`box` = 旋转矩形（`size_m[0]×size_m[1]` + `yaw_rad`）；每条射线取最近命中
  - 画点：取"障碍竖直面上与摄像头同高的点" `(x_hit, y_hit, z_cam)`，用相机内参（hFOV、w/h、vFOV 公式）与相机位姿（车 pose + mount）透视投影到像素，画 3×3 红点（`osd.color_rgb`）
  - 采样：随相机帧更新（与 processed 帧同一时刻、同一 pose；暂停/无新帧时不更新）；命中点出画不画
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
  "background": "stars",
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
    { "id": "box1", "type": "box", "x": 4.1, "y": 2.6, "size_m": [0.4, 0.4, 0.5], "yaw_rad": 0.0 },
    { "id": "ped1", "type": "pedestrian", "x": 1.0, "y": 1.0, "diameter_m": 0.4, "height_m": 1.65,
      "mass_kg": 0.5,
      "motion": { "mode": "loop", "speed_mps": 0.8, "waypoints": [[1.0,1.0], [3.0,1.0], [3.0,3.0]] } }
  ],
  "qr_codes": [
    { "id": "qr1", "content": "lap-01", "x": 4.5, "y": 1.5, "size_m": 0.25, "height_m": 0.25, "yaw_rad": 0.0 }
  ]
}
```

**字段说明（world.json 只含环境，不含任何车辆参数）**：

| 字段 | 必填 | 说明 |
|---|---|---|
| `schema_version` | ✓ | 固定 1 |
| `id` | ✓ | 世界名（必须与目录名/上传 name 一致） |
| `track.image` | ✓ | 赛道图文件名（同目录；**必须等于 `track.png`**） |
| `track.width_m/height_m` | ✓ | 真实世界尺寸（米） |
| `track.start.{x,y,yaw_rad}` | ✓ | 起点位姿（2D 世界坐标 + 朝向） |
| `track.finish` | 可选 | 终点（当前只存不用） |
| `background` | 可选 | 天空背景主题：`default`（缺省，envconfig `sky_color` 渐变）/ `stars` / `solar_system` |
| `track.fog_polygons` | 可选 | 雾区**凸多边形**列表（顶点 ≥ 3；校验凸性；无则无雾）；相机地面点落入即整帧纯白（能见度 0） |
| `obstacles[]` | 可选 | 障碍：`barrel`（`diameter_m`、`height_m`）/ `box`（`size_m:[x,y,z]`、`yaw_rad`）/ `pedestrian`（`id` 必填、`diameter_m`、`height_m`、`mass_kg` 默认 0.5，可选 `motion`）；位置 `x,y`；障碍 `id` 需唯一 |
| `obstacles[].motion` | 可选（仅 pedestrian） | `{mode: loop\|patrol, speed_mps ∈ (0,2], waypoints: [[x,y],…] (2..64 个且在场内)}`；行走/碰撞逻辑由 freecam Supervisor 驱动 |
| `qr_codes[]` | 可选 | 二维码标牌：`id`（唯一）、`content`（非空、≤300 字节）、`x/y`（场内）、`size_m`（0.02..2）、`height_m`（0.02..5，牌中心离地）、`yaw_rad`；最多 64 个 |

**world 校验规则**（启动会话与上传时执行，失败给明确原因）：

- 所有数为有限数；`width_m/height_m ∈ (0, 200]`（米）；`start` 点在场地界内且不在任何障碍 2D 轮廓内；障碍 2D 轮廓（圆 / 旋转矩形全部顶点）在场地界内；障碍数 ≤ 200
- **会话启动时**再用所选 vehicle 的 2D 占位（底盘矩形 + 4 轮）检查整车不与障碍重叠（world 单独校验时无 vehicle，只查 `start` 点）
- `fog_polygons` 每个 ≥ 3 点、**凸**（同向叉积且面积>0）；单个顶点数 ≤ 256；多边形数 ≤ 64
- `background` 若存在必须属于 `default/stars/solar_system`；`qr_codes` 校验 id 唯一/content 长度/尺寸/场内；pedestrian 需唯一 `id`，`mass_kg ∈ (0,20]`，`motion` 仅 pedestrian 允许且符合 mode/speed/waypoints 约束
- `id` 与目录名一致；`track.image == "track.png"` 且文件存在、可被 OpenCV 读取（`img_w,img_h ∈ [1,4096]`）
- 上传 name 匹配 `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`（无前导点，故不可能为 `.`/`..`；正则不含 `/`）；同名需 `overwrite=1` 才允许覆盖；**写临时目录后原子 rename**；单文件 ≤ 10MiB

### 7.3 track.png 语义与坐标映射

- 灰度图（彩色→转灰度）；`像素值 ≥ 128` 视为"路面/可行驶"（当前无对外反馈，留作越界判定扩展）
- **2D 世界坐标**（单位米，原点=图片左下角，x 向右、y 向上）：
  - `x_m = px / img_w * width_m`
  - `y_m = (img_h − py) / img_h * height_m`（py 从图像顶部数）
- world.json 中所有坐标（start/finish/fog/obstacles）都用此 2D 世界坐标系
- Webots 场景映射（worldgen）：2D `(x, y)` → Webots `(x, 0, −y)`（Webots 内部几何 Y-up 右手系，车头朝 +X；帧定义见 §5.3）；world `yaw_rad=0` → Webots 车头朝 +X；`yaw_rad` → 绕 Webots +Y 的旋转（→ 正 yaw 朝 2D +y，即左转）。**写单测固化，不靠感觉**（P0 已实测：地面 Plane 加 `Rx(-90°)` 后纹理方向与 2D 一致，图像顶=2D +y、右=2D +x）

### 7.4 障碍

- `barrel`：圆柱；`box`：长方体 + yaw
- 世界生成：Webots 静态 `Solid` + `Shape`/`boundingObject`（Cylinder/Box，**不**加 Physics；静止障碍，车会撞到）
- OSD 射线目标直接来自会话 `world.json`（2D 轮廓，不需要渲染回读）

### 7.5 vehicle.json 完整 schema（示例即规范，车辆 + 物理 + "API 特性"）

```json
{
  "schema_version": 1,
  "id": "demo_car",
  "vehicle": {
    "wheelbase_m": 0.132,
    "track_width_m": 0.153,
    "wheel_radius_m": 0.032,
    "wheel_width_m": 0.027,
    "wheel_mass_kg": 0.03,
    "servo_calibration": [ [-45.0, -0.45], [0.0, 0.0], [45.0, 0.45] ],
    "physics": {
      "mass_kg": 0.65,
      "body_size_m": [0.160, 0.120, 0.060],
      "ground_clearance_m": 0.020,
      "tire_friction": 1.0,
      "steering_limit_rad": 0.60,
      "self_collision": false
    }
  },
  "actuators": {
    "servo": { "tau_s": 0.0, "max_rate_deg_s": 300.0, "deadband_deg": 0.0, "latency_s": 0.0 },
    "motor": { "tau_s": 0.08, "max_accel_mps2": 2.0, "max_speed_mps": 2.0 }
  },
  "sensors": {
    "camera": {
      "width": 1280, "height": 720, "fov_deg": 120.0, "fps": 50,
      "mount": { "x_m": 0.085, "y_m": 0.0, "z_m": 0.20, "pitch_deg": -5.0 }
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
| `vehicle.*` | ✓ | 几何 + `wheel_width_m`（可选，默认 0.027）+ `wheel_mass_kg`（可选，默认 0.03，粗刚体用）+ `servo_calibration`（`[[servo_deg, wheel_rad], ...]`）+ `physics` |
| `vehicle.physics.*` | ✓（`self_collision` 可选） | `mass_kg>0`（底盘质量；总质量 ≈ mass+4×wheel_mass，物理精度非目标）；`body_size_m` 3 正数（x 长 / y 宽 / z 高，米）；`ground_clearance_m≥0`（默认 0.03）；`tire_friction>0`；`steering_limit_rad>0`（默认取标定表 wheel_rad 最大绝对值；校验必须 ≥ max_abs(calib)）；`self_collision`（默认 false） |
| `actuators.servo/motor` | ✓ | §6.2 / §6.3 模型参数；`servo.latency_s` 当前只接受 0（预留） |
| `sensors.camera.*` | ✓ | 帧尺寸/FOV/fps + `mount{x_m,y_m,z_m,pitch_deg}`（相对车体地面原点，z 从地面起）；**安装点必须在底盘盒外** |
| `sensors.imu.*` | ✓ | 噪声/偏置（`bias` 为契约系；`imu_seed` 在 scene.txt，默认 12345） |
| `osd.*` | 可选 | P3 OSD 参数；`scan_angles`=射线数（1..720），`range_m>0`，`color_rgb` 3×0..255 |

**vehicle 校验规则**：

- 几何三项 > 0；`wheel_width_m > 0`、`wheel_mass_kg ≥ 0`；**轮可见**：`body_size_m[1]/2 ≤ track_width_m/2 − wheel_width_m/2`；**相机在底盘盒外**：不满足 `|x|≤body_x/2 且 |y|≤body_y/2 且 ground_clearance ≤ z ≤ ground_clearance+body_z`；`servo_calibration` ≥ 2 点、`servo_deg` 严格递增、`wheel_rad` **严格单调**（允许递增或递减＝符号翻转，相邻不可相等）；`steering_limit_rad ≥ max|wheel_rad|`
- `physics` 数值有限且满足上述范围；`body_size_m` 各项 > 0
- `camera.width/height/fps` 为正整数、`fps ∈ (0,100]`、`width*height*3+24 ≤ 4 MiB`、`fov_deg ∈ (0,180)`、mount 有限
- `osd.enabled=true` 时 `range_m>0`、`scan_angles ∈ [1,720]`、`color_rgb` 各项 ∈ [0,255]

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
| `/sessions/new` | POST | 校验字段（含 token 格式）；**若 token 有活跃会话 → 303 `/s/<token>?existing=1`**（页面提示已存在）；若 `MAX_SESSIONS>0` 且已达上限 → 409 页面提示；否则校验 world+vehicle（含整车占位）→ 建快照/目录/DB `starting` → spawn worker → 303 `/s/<token>` |
| `/s/<token>` | GET | 会话页：自由视角（大图）+ 相机视角（小图，均为 MJPEG `<img>`）、状态条（htmx 1s 轮询 `/status`）、按钮（Pause/Resume/Reset/Stop）、`API: <host>:31000`、token 显示、world/vehicle 名、日志下载链接 |
| `/s/<token>/status` | GET | HTML 片段（htmx 轮询）：状态、sim 时间、速度因子、错误 message、actual fps |
| `/s/<token>/pause` `/resume` `/reset` `/stop` | POST | 写 `desired_paused` / 写输入槽 0 + `reset_epoch` / 触发生命周期停止（仅 running/paused，否则 409；幂等） |
| `/s/<token>/view` | POST | 自由相机指令 `{op: orbit/pan/zoom, dx, dy, dz}`（像素单位）→ 更新 portal 相机期望状态镜像 → 写缓冲（latest-wins；见 §8.4 缩放系数） |
| `/s/<token>/cam.mjpg` | GET | **MJPEG 拉流**（processed 相机帧；无新帧/暂停不发数据） |
| `/s/<token>/free.mjpg` | GET | MJPEG 拉流（freecam 帧） |
| `/s/<token>/session.json` | GET | `{host, api_port, token, world, vehicle, status}`；`host` = `FOGSIM_PUBLIC_HOST`（仅主机名）或请求 `Host` **去掉 `:port`** 部分；`api_port` 单列 |
| `/s/<token>/logs/<name>` | GET | 下载 `worker.log` / `webots.log` / `events.log`（白名单 name；需登录，活跃会话或保留期内可读） |
| `/worlds` | GET | 世界列表（缩略图/尺寸/障碍数/QR 数/背景下拉/删除）；折叠的「生成 World」（图像底图+画布编辑器、快速形状）、「上传 World」面板 |
| `/worlds/upload` | POST | multipart：name + track.png + world.json + overwrite → 校验 → 写临时目录原子 rename 到 `/data/worlds/<name>/` |
| `/worlds/generate` | POST | `mode=image`：multipart 底图图片 + width_m/height_m/background/world_meta(JSON: start/obstacles/fog_polygons/qr_codes) → 图片规范化（≤4096）→ `upload_world`；`mode=shape`：name/width_m/height_m/shape/lane_width_m/background → 程序化生成 oval/stadium 赛道 + world.json |
| `/worlds/{name}/background` | POST | 表单 `background` → 原子更新已有 `world.json` 的 background 主题 |
| `/worlds/<name>/track.png` | GET | 世界赛道缩略图（需登录） |
| `/vehicles` | GET | 车辆列表（cam/physics 摘要/删除）；折叠的「生成 Vehicle」（几何/物理/执行器/相机参数）、「上传 Vehicle」面板 |
| `/vehicles/upload` | POST | multipart：name + vehicle.json + overwrite → 校验 → 写临时文件原子 rename 到 `/data/vehicles/<name>.json` |
| `/vehicles/generate` | POST | 表单参数（预填 demo_car 默认值）→ 组装 vehicle.json → `validate_vehicle_data` → `upload_vehicle` |
| `/static/*` | GET | css/js（含本地 `htmx.min.js`） |
| TCP `:31000` | — | API 网关（§5、§8.5），非 HTTP |

- 页面标签 ASCII 英文（避免容器字体问题）；样式极简手写 CSS；htmx 轮询状态，不引 WS；**htmx 本地 `/static/htmx.min.js`（不走 CDN，离线可用）**。

### 8.3 会话管理（核心逻辑）

- 状态机：`starting → running ⇄ paused → stopping → stopped | failed`；所有转换由 portal 做（DB 条件 UPDATE + 进程内 asyncio 锁，单写者）。
- 线程/并发：uvicorn 单进程单事件循环；阻塞操作（校验读文件）用 `asyncio.to_thread`；spawn 用非阻塞 `Popen`；DB 用单线程/单连接 + 锁（或短事务）。
- **token**：用户提供；`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`；活跃会话唯一（部分唯一索引；并发同 token 插入靠捕获 UNIQUE 冲突 → 303 现有会话）；`stopped/failed` 释放；`/s/<token>` 仅活跃可访问；同 token 重复启动 → 303 `/s/<token>?existing=1`（可重入，忽略本次所选 world/vehicle 并在页面提示）；token 无活跃会话 → 404。
- **MAX_SESSIONS**（>0 时）：超过软上限的新建请求 → 409（不建会话）；默认 0 不限。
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
- 暂停/恢复/重置：POST 写 `desired_paused`（level）或「输入槽 0 + `reset_epoch`++」（§4.4）；仅 `running/paused` 允许，其他状态 409；重复点击幂等。暂停中 `sim_state` 保持 `paused`。
- 容器重启/父进程退出：启动时 reconcile（见 §9.6）。

### 8.4 前端（5 页面）

- `login.html`：一个密码框
- `index.html`：会话表 + 启动表单（world/vehicle 下拉 + token 输入）+ 入口；htmx 本地 2s 轮询刷新列表
- `session.html`：上 = 自由视角 `<img src="/s/<token>/free.mjpg">`，下/右 = 相机视角 `<img src="/s/<token>/cam.mjpg">` + 状态条（htmx 轮询 `/status`）+ 按钮 + `API: host:31000` + token + world/vehicle + 日志链接
  - **自由视角鼠标交互（纯自由相机，绝对状态语义）**：左键拖动 = orbit（`azimuth -= dx·0.005` rad、`elevation = clamp(elevation + dy·0.005, 5°, 85°)`）；右键拖动 = pan（target 沿相机右向 `-dx·0.0015·distance`、沿相机上向 `+dy·0.0015·distance`）；滚轮 = zoom（`distance *= exp(dz·0.0012)`，dz>0 拉远，clamp [0.3, 50]）。dx/dy 为指针 CSS 像素、dz 为 wheel deltaY；前端 rAF 合并、≤30Hz POST `/s/<token>/view` → portal 在内存镜像上应用并写缓冲（latest-wins）→ freecam 每个仿真步应用最新绝对状态。拖拽期间用 rAF 节流/合并
  - `<img>` 由浏览器自动重连 MJPEG；关闭页面不影响会话
- `worlds.html` / `vehicles.html`：列表 + 校验状态 + 上传表单（+ overwrite 勾选）
- 样式：极简手写 CSS；标签 ASCII 英文

### 8.5 数据面（portal 侧）

- **token→会话解析**：DB 查活跃记录 → 打开/复用该会话 `/dev/shm/fogsim/<sid>/state.bin` 的 mmap（LRU 缓存，容量有上限；会话停止时 unmap）。
- **MJPEG**：每请求一个异步循环：按 `seq`/`valid` 等新帧（poll 10–20ms）→ 无新帧/暂停不发；有新帧取 JPEG（进程内按 `(sid, view, seq)` 缓存，多人观看共享；LRU 有界）→ 写 multipart。帧率 ≤ 实际 fps；连接关闭即退出；shutdown 时被取消。
- **TCP 网关**：asyncio `start_server` on `0.0.0.0:31000`；每连接：5s 内读 HELLO（校验规则见 §5.1）→ 解析帧（缓冲累积）→ token 校验（DB + 状态）→ 绑定会话对象 → 循环处理 C→S 帧；GET 读 processed/IMU 槽（检查 `valid`，无效也回 NO_FRAME；读 seqlock 保护区）；SET 写输入槽（portal 唯一写者，seqlock）；错误按 §5.1；连接关闭/会话停止时断开。单连接/token 用集合判重；accepted socket 设 `SO_KEEPALIVE` + `TCP_NODELAY`。
- **自由相机镜像**：portal 启动会话后从缓冲读取 worker 写入的相机初值，之后只由 portal 在 `/view` 上更新内存镜像（绝对 target/distance/azimuth/elevation）并写缓冲（seqlock latest-wins）；因此高频覆盖不会丢最终状态。
- **CPU**：JPEG 编码、BGRA 转换不在事件循环（线程池）；大帧拷贝 memcpy 在事件循环可接受（0.9MB ≈ <0.1ms）。
- **shutdown**：所有 MJPEG/gateway 任务注册到取消集合；lifespan shutdown 先取消并关闭连接，再并行停会话（配合 `--timeout-graceful-shutdown 5`）。

## 9. Worker 与 Webots 集成（实现细节）

### 9.1 会话目录布局

```
/data/sessions/<sid>/                     # 会话目录（/data bind mount，日志按保留策略清理）
├─ world.json / vehicle.json / track.png  # 启动时快照（来自共享目录）
├─ worlds/world.wbt                       # worldgen 生成（Webots 项目结构：worlds/ + controllers/）
├─ scene.txt                              # worldgen 合并导出的扁平配置（C++ 与 worker 均读；含 state_path/imu_seed）
├─ session.json                           # {sid, api_port, token, world, vehicle, state_path}
├─ controllers/
│  ├─ car_bridge/car_bridge               # worldgen 时从镜像复制
│  └─ freecam/freecam
├─ webots.log
└─ worker.log

/dev/shm/fogsim/<sid>/state.bin           # mmap 共享状态缓冲区（§4.4，tmpfs；终止即删）
```

- 控制器通过 `controllerArgs ["/data/sessions/<sid>"]` 得到会话目录绝对路径（不依赖 cwd）；`state.bin` 路径由 `scene.txt` 的 `state_path` 行给出（绝对路径 `/dev/shm/fogsim/<sid>/state.bin`）。
- webots 启动时 `cwd=<sid>`，参数 `worlds/world.wbt`；`worldgen` 生成的纹理（`track.png`）与 controllers 使用绝对路径或相对 `worlds/` 明确解析（P0 核对 Webots 项目目录规则）。
- 会话快照保证：启动后编辑/覆盖共享 world/vehicle 不影响运行中会话。

### 9.2 worldgen（world + vehicle + track.png → worlds/world.wbt + scene.txt）

输入：会话内的 `world.json` + `vehicle.json` + `track.png`；输出 `<sid>/worlds/world.wbt` + `<sid>/scene.txt`（含 `state_path`/`imu_seed`/轮宽/轮质量等 C++ 所需全部量）。纯 Python 模板生成 `.wbt`：

- `WorldInfo { basicTimeStep 10 coordinateSystem "EUN" gpsCoordinateSystem "local" randomSeed 1 }` + `contactProperties [ ContactProperties { material1 "tire" material2 "default" coulombFriction=tire_friction softCFM 0.001 } ]`（R2025a 字段为 `material1/material2`；无 `staticFriction`；轮子 `contactMaterial "tire"`，地面/障碍默认 `"default"`）；`DirectionalLight`；`Background`；`Viewpoint`
- **地面**：视觉 `Solid { translation (W/2, 0, −H/2) rotation 1 0 0 -1.5708 }` + `Shape`（`PBRAppearance { baseColorMap ImageTexture { url "<sid>/track.png 绝对路径" } }`，`Plane { size W H }`）。**Webots `Plane` 位于局部 XY 平面、法线为局部 +Z**；EUN 世界 Y 向上，故必须 `Rx(-90°)` 把法线转向 +Y，否则 Plane 竖直穿过车体把车切开。+ **独立静态碰撞体** `Solid { boundingObject Box { size W 0.1 H } }`（P0 实测 `Plane` 作 boundingObject 不产生接触，改为 Box 碰撞体；顶面在 y=0）；纹理方向 P0 已验证与 §7.3 一致
- **车（可见实体模型，§6.1）**：`DEF CAR Robot { name "car" controller "car_bridge" controllerArgs ["<sid_dir>"] ... physics Physics { density -1 mass = mass_kg } }`。**Physics 是 Robot/Solid 的字段（不是 children 节点）**；`boundingObject Pose { translation ... children [ Box ] }`（R2025a 用 `Pose` 承载偏移碰撞体）：
  - 底盘视觉 `Transform` + `Shape`（`Box { size body_size_m 映射到 Webots 轴 }`，位置 `y=ground_clearance+body_z/2`，简单 `PBRAppearance`）
  - `Camera { name "cam" width H height V fieldOfView hfov_rad near 0.01 far 60 }`，相对车体按 `mount{x_m,y_m,z_m,pitch_deg}` 放置（z 从地面起；必须在底盘盒外），旋转为 `Rx(-90°)` 基准叠加 pitch（`frames.camera_mount_axis_angle`）；另放一个相机小盒（视觉，无碰撞/无 Physics）
  - `Gyro { name "gyro" }`、`Accelerometer { name "accel" }`、`InertialUnit { name "imu_t" }`、`GPS { name "gps" }`（R2025a GPS 节点无 gpsCoordinateSystem 字段；均内部用，转换见 §5.3/frames）
  - 前轮：**`Hinge2Joint`**（`jointParameters HingeJointParameters { axis 0 1 0 anchor 轮心 minStop -limit maxStop +limit }` + `jointParameters2 JointParameters { axis 0 0 1 }`，`device [ steer_l/steer_r 位置控制 PID 100 0 0 maxTorque 0.5 ]`，`device2 [ wheel_fl/fr 速度控制 ]`；`wheel_rad>0`=左转）
  - 后轮：两 `HingeJoint`（`axis 0 0 1` 横向轴）+ `RotationalMotor wheel_rl/rr`（速度控制）
  - 4 轮端 Solid：`translation = 轮心 (anchor)`、`physics Physics { density -1 mass wheel_mass_kg }`、`boundingObject Cylinder { height wheel_width_m radius wheel_radius_m }`、视觉 `Shape Cylinder`。**Webots `Cylinder` 中轴默认就是本地 Z（无需旋转）**；`maxVelocity = max_speed/wheel_radius*1.2`，`maxTorque 0.5`（粗刚体，避免翻车）；前进目标角速度 `-v/r`
  - 几何放置见 §6.1；轮贴地/转动符号/方向由 P0 单测与实测锁定
- **障碍**：均带唯一 `DEF OBSTACLE_<id>`（`obstacle_def_names` 做安全字符与去重）；barrel/box 为静态 `Solid`（无 Physics）+ 视觉/`boundingObject`（Cylinder/Box）+ 简单颜色；barrel 的 `Cylinder` 中轴为局部 +Z，需在 Solid 上 `rotation 1 0 0 -1.5708` 立起（Box 已按 `(sx, height, sy)` 映射且 yaw 绕 +Y 无需额外旋转）。`pedestrian` 为带 `Physics { density -1 mass mass_kg }` 的动态 `Solid`：人形视觉（安全背心/头部/四肢）+ 站立 `boundingObject Pose { rotation Rx(-90°) children [ Cylinder { height h radius d/2 } ] }`；静止行人保持物理稳定，带 `motion` 的行人由 freecam 逐帧驱动（见 §9.3.2），`scene.txt` 追加 `pedestrian <DEF> <id> <diameter_m>` 与 `motion <DEF> <id> <mode> <speed> <n> x y ...` 行
- **二维码标牌**：`worldgen` 调用 `worker/qr.py`（`cv2.QRCodeEncoder_create`）在 `<sid>/worlds/qr/<id>.png` 生成 512×512 PNG（4 模块静区），在每个 `qr_codes` 位置放置竖直薄板 `Solid`（`PBRAppearance { baseColorMap ImageTexture }`，`Box { size size size 0.006 }`，`translation (x, height_m, -y)`、绕 Y yaw；下方可选细支柱）；纯视觉无 `boundingObject`
- **天空背景**：`background != default` 时调用 `worker/skybox.py::ensure_skybox` 在 `<sid>/worlds/skybox/` 生成六面 512×512 PNG（stars/solar_system 程序化确定性合成），`Background` 节点追加 `back/bottom/front/left/right/topUrl` 绝对路径；`default` 仅保留 envconfig 的 `skyColor`
- **自由相机**：`DEF FREECAM Robot { name "freecam_robot" supervisor TRUE controller "freecam" controllerArgs ["<sid_dir>"] children [ Camera { name "viewcam" width 640 height 360 fieldOfView 1.047 near 0.05 far 120 } ] }`（Robot `name` 必须与 CAR 不同，否则 Webots 拒绝第二个控制器连接；分辨率/采样步数默认 640×360 / 每 3 步）。初始/运行时朝向由 look-at 生成：列 `[f, left, up]`，`left=normalize(world_up×f)`、`up=f×left`（与 C++ `look_at_rotation`、Python `look_at_axis_angle` 单测一致）
- 生成后复制 `controllers/car_bridge/car_bridge`、`controllers/freecam/freecam`（镜像内已编译二进制；或符号链接）；webots 以 `cwd=<sid>` 启动 `worlds/world.wbt`
- scene.txt 与 worlds/world.wbt 由同一份合并配置生成，避免两处不一致

### 9.3 Controllers（C++，两个；**零网络 I/O**，只读写 state.bin / scene.txt）

#### 9.3.1 car_bridge（普通 Robot controller）

职责：采样传感器 → 写缓冲区；读输入槽/`reset_epoch` → 执行器模型 → 关节；采样/模型状态管理。**不监听端口、不推流、不写文件（除退出日志）、不写输入槽**。

1. `wb_robot_init()`；取设备 camera/gyro/accel/gps/inertial_unit；取 motor 引用（steer_l/steer_r/wheel_fl/fr/rl/rr）；`wb_camera_enable(cam, sample_steps*10)`、gyro/accel/gps/inertial 每步（10ms）
2. 映射 `state_path`（scene.txt；magic/version/偏移自检；失败打印并退出）；`car_ready=1`；初始化 `last_applied_epoch`、`baseline=wb_robot_get_time()`、`seq=0`
3. 每个 `wb_robot_step(basicTimeStep)`（10ms）：
   - 读 `reset_epoch`：若变化 → 模型状态归零（servo_cur=v=0）、`baseline=time()`、`seq=0`、raw/IMU 槽 `valid=0`/新 epoch、清本地快照；**不修改输入槽**（读最新值；portal 已写 0）→ 下一步起按新基线采样
   - 读输入槽（seqlock latest-wins）：`servo_deg`、`left_mps`、`right_mps` → 模型状态机（§6.2/6.3，dt=0.01）→ 写转向关节目标（rad；axis +Y，正=左）与 4 轮 `wb_motor_set_velocity(-v/r)`（axis +z，前进为负角速度）
   - 到相机采样步：`wb_camera_get_image` **立即复制** BGRA；读 GPS(`local`)/InertialUnit 求车 pose（2D 世界系，§5.3 映射）→ 写 raw 帧槽（`epoch`/`seq++`/`capture_ns=sim_time−baseline`/pose/BGRA/`valid=1`，seqlock/双缓冲）
   - 每步：采样 gyro/accel → **先按 frames 映射到契约车体系 → 再加噪声（`imu_seed` 固定 RNG）+ 契约系 bias** → 写 IMU 快照（`ts_ns=sim_time−baseline`/`epoch`/`valid=1`）
   - 更新 `sim_step_ctr`、`sim_time_ns`（唯一写者）
4. 退出：`wb_robot_step` 返回 -1 或 SIGTERM → 清理返回

（`sim_time` = `wb_robot_get_time()`，秒(double)；ns 转换用 `llround(t*1e9)`，相对 baseline）

#### 9.3.2 freecam（Supervisor controller）

职责：**纯自由视角相机 + pause/resume/reset 位姿执行**。零网络 I/O。`sim_state` 唯一写者。

1. `wb_robot_init()`；Camera "viewcam"；`self = wb_supervisor_node_get_self()`；`car = wb_supervisor_node_get_from_def("CAR")`；`wb_camera_enable(viewcam, sample_steps*10)`；映射 `state_path`；`freecam_ready=1`；`last_applied_epoch`
2. 相机状态：读缓冲中的**绝对期望状态** `{target, distance, azimuth, elevation, cam_seq}`（worker 启动前写入初值：target=场地中心、distance=按场地尺寸+FOV 自动框住全场地、azimuth=45°、elevation=35°；之后就绪后只由 portal 写，latest-wins；freecam 只读）
3. 每个 `wb_robot_step(basicTimeStep)`：
   - 读 `reset_epoch`（变化 → 写 CAR `translation=(start.x,0,−start.y)`、`rotation=(0,1,0,start.yaw_rad)`（Supervisor axis-angle 4 元组）+ `wb_supervisor_node_reset_physics(car)`；**`sim_state` 不变**；暂停中同样立即复位位姿）
   - 读 `desired_paused`（level）：
     - `1` 且当前 running → `wb_supervisor_simulation_set_mode(WB_SUPERVISOR_SIMULATION_MODE_PAUSE)`；写 `sim_state=paused`；**进入暂停轮询循环**：反复 `wb_robot_step(0)` + sleep ~10ms，继续处理 `desired_paused/reset_epoch/cam 状态` 并写 `sim_state`，直到 `desired_paused=0`
     - `0` 且当前 paused → `set_mode(REALTIME)`（env `WEBOTS_MODE=fast` 时 `FAST`）；写 `sim_state=running`；回到正常 step
     - 重复/连点幂等（level 语义）
   - 读相机状态（`cam_seq` 变化或首次）→ 由 target/distance/azimuth/elevation 计算 self 的 translation/rotation 字段（look-at 旋转）→ 相机渲染（elevation/distance 在 portal 镜像 clamp [5°,85°]/[0.3,50]，freecam 兜底 clamp）
   - 每 `sample_steps` 步：读 viewcam 图 → 转 RGB888 → 写 freecam 帧槽（seq/ts/valid）
4. **行人（动态障碍）**：启动时按 `scene.txt` 的 `pedestrian/motion` 解析 `DEF OBSTACLE_<id>` 节点与 waypoint 路径；每个正常运行步按 `wb_robot_get_time()` 计算弧长位置（`loop` 循环/`patrol` 往返），写 `translation=(x,y_center,−y)` 与绕 Y 朝向并 `set_velocity` 清零（暂停时仿真时间冻结自动停住）。每步用 CAR 位置/速度与行人圆（半径 = d/2 + 车体包围圆）判定碰撞：命中后给行人 `set_velocity` 冲量（车速度×1.2 + 向上 0.55 m/s + 角速度，静止时沿远离车方向小推力）、停止覆写位姿、由 Webots `Physics` 完成击倒/翻滚/滑行，并写 `<sid>/events.log`（`<ISO时间> collision obstacle=<id> car_speed=<m/s> pos=<x>,<y>`）同时打印 stderr。`reset_epoch` 复位所有行人位姿/速度/hit 标志
5. `wb_robot_step` 返回 -1 → 退出

（reset 由 `reset_epoch` 驱动：freecam 立即复位位姿与行人；car_bridge 在下一次正常运行步清模型/基线/seq/valid；worker 后处理按 raw `epoch` 刷新 processed 槽 —— 暂停中 `sim_state` 保持 paused，API 侧 reset 在恢复后第一步生效）

### 9.4 scene.txt（world + vehicle 合并导出的 C++ 可读扁平格式，示意）

```
state_path /dev/shm/fogsim/<sid>/state.bin
start 0.5 2.0 0.0
size 6.0 4.0
servo_calib 3 -45.0 -0.45 | 0.0 0.0 | 45.0 0.45
servo tau 0.0 max_rate 300.0 deadband 0.0 latency 0.0 refresh 50.0
motor tau 0.08 max_accel 2.0 max_speed 2.0 wheel_radius 0.032 wheel_width 0.027 steering_limit 0.6
camera 1280 720 120.0 2          # w h fov_deg sample_steps (actual_fps=100/sample_steps=50)
camera_mount 0.085 0.0 0.20 -5.0 # x y z pitch_deg
freecam 640 360 3                # w h sample_steps
imu_noise 0.02 0.005 0 0 0 0 0 0 # accel sigma, gyro sigma, bias[6] (contract frame)
imu_seed 12345
fogpoly 4 3.0 1.0 5.0 1.0 5.0 3.0 3.0 3.0
obstacle pedestrian 1.0 2.0 0.40 1.65
pedestrian OBSTACLE_ped1 ped1 0.40
motion OBSTACLE_ped1 ped1 loop 0.8 3 1.0 2.0 2.0 2.0 2.0 3.0
obstacle barrel 2.35 1.55 0.30 0.50
obstacle box 4.1 2.6 0.4 0.4 0.5 0.0
osd 0 1.5 60 255 0 0
```

（具体行格式实现时自定；目的：给 C++ 与 Python 同一个零依赖配置输入。worker 可解析 scene.txt 或直接读会话 JSON；两者必须由同一合并结果生成）

### 9.5 worker 子进程（Python，`python -m worker.session <sid_dir>`）

1. 读会话内 `world.json`/`vehicle.json`（校验已由 portal 做，仍解析用于尺寸）；建 `/dev/shm/fogsim/<sid>/state.bin`（`ftruncate` 后**最后**写 header/magic；写 magic/version/偏移表）；初始化自由相机期望状态初值（§9.3.2）；写 `session.json`（含 state_path）
2. worldgen（§9.2）→ 生成 `<sid>/worlds/world.wbt` + `<sid>/scene.txt`（含 state_path）+ 复制 controllers 二进制
3. 起 `Xvfb -displayfd <fd> -screen 0 1280x800x24 +extension GLX +render -nolisten tcp`（pipe 读 fd 得 display 号），等就绪
4. env：`DISPLAY=:<n>`、`WEBOTS_HOME=/usr/local/webots`、`LIBGL_ALWAYS_SOFTWARE=1`（默认；挂 /dev/dri 时关闭）、`WEBOTS_MODE`（默认 `realtime`，测试 `fast`）；`Popen([webots, "--batch", f"--mode={mode}", "--stdout", "--stderr", "worlds/world.wbt"], cwd=sid_dir, stdout/stderr→webots.log)`（与 worker 同 pgid）
5. 后处理线程：轮询 raw 相机槽：若 raw `epoch` ≠ processed `epoch` 或 raw `valid=0` → 写 processed 槽 `valid=0`/`epoch=raw.epoch`/`seq=0`（API 转 NO_FRAME）；raw `valid=1` 且更新 → 复制 BGRA → RGB888 → 凸多边形白雾判定（摄像头地面点，§7.3 映射）→ OSD（P3，`enabled` 时）→ 写 processed 槽（`epoch`/`seq=raw.seq`/`capture_ns`/w/h/bytes/`valid=1`）
6. 主循环（每 0.1–0.2s）：更新 `worker_heartbeat_wall_ns`；检查 `stop_flag`（→ 有序停：SIGTERM webots，等 ≤3s，SIGKILL；停 Xvfb；退出 0）；检查 webots 退出码（非 0 或意外退出 → 写 failed 原因到 `worker.log`、退出码非 0）；在 worldgen/Xvfb/webots 启动各阶段间也检查 `stop_flag`（避免 starting 中 stop 等满 8s）；`worker_ready` 在 webots 拉起且 state.bin 就绪后置 1（启动超时由 portal 的 45s 统一判定，见 §9.6）
7. 不监听任何端口、不写除日志与 state.bin 外的文件

### 9.6 生命周期管理（portal 侧）

**进程树**：portal(PID1/uvicorn) → worker（`start_new_session=True` 成为 pgid 领队）→ Xvfb + webots（+ controllers）。所有子进程继承 worker 的 pgid → `os.killpg(pgid, …)` 一次清干净（P0 验证 Webots 启动的 controllers 确实继承 pgid）。

**启动（不阻塞请求）**：

1. `POST /sessions/new`：校验 token 格式 → 若活跃会话已占用该 token → 303 `/s/<token>?existing=1`；若 `MAX_SESSIONS>0` 且已达上限 → 409；否则校验 world+vehicle（含整车占位）→ `sid = 8 hex`（撞已有目录/DB 则重抽）→ 建目录 → 复制快照三件 → DB 插 `starting`（token, world, vehicle, created_at）→ `Popen([sys.executable,"-m","worker.session",sid_dir], start_new_session=True, cwd="/app", stdout/stderr→worker.log, env{FOGSIM_SID, WEBOTS_MODE, ...})` → 记 `pgid=pid` → 303 `/s/<token>`。Popen 抛异常 → 行改 `failed` + 清理目录。
2. 后台监听任务（0.5s tick，覆盖所有非终态会话）读 state.bin + 轮询 worker 进程：
   - worker 提前退出 → `failed`（message=worker.log/webots.log 最后若干行；`killpg` 兜底清残留）；清理 `/dev/shm/fogsim/<sid>`
   - `starting` 内：controller ready 位齐 + processed 帧 `valid=1` → `running`；超过 `START_TIMEOUT`（默认 120s，唯一来源 env `FOGSIM_START_TIMEOUT`；worker 不再独立判 60s）→ `failed` 并 killpg
   - `running`：`worker_heartbeat` 超时（默认 5s）或 `sim_state==running` 时 `sim_step_ctr` 5s 不前进 → `failed`；`sim_state==paused` 时 step 停住是正常的（reset-while-paused 不改 `sim_state`，不会误判）
   - 状态回执（`sim_state` → DB running/paused）→ 同步 DB；`sim_state` 只由 freecam 写

**运行期命令**：

- pause/resume：portal 写 `desired_paused`（1/0，level 语义，仅 `running/paused` 接受，其他 409；重复点击幂等）
- reset：portal 写输入槽 0 + ++`input_seq` 后 ++`reset_epoch`（仅 `running/paused` 接受；暂停中语义见 §5.3）
- cam：`/s/<token>/view` 更新 portal 内的绝对相机期望状态镜像（target/distance/azimuth/elevation）并写缓冲（latest-wins；rAF/16–30ms 合并）
- stop：`POST /s/<token>/stop` → DB `stopping` → 写 `stop_flag=1` → worker 有序停（≤3s webots + Xvfb；阶段间亦检查 stop_flag）→ portal 等 worker 退出 ≤8s；超时 → `killpg(SIGTERM)` → 3s → `killpg(SIGKILL)` → DB `stopped`、`stopped_at`、释放 token、unmap 缓冲区、删 `/dev/shm/fogsim/<sid>/state.bin`（日志按保留策略）

**幂等/重入**：

- 所有状态转换用 `UPDATE sessions SET status=? WHERE id=? AND status IN (...)`；终端状态再发命令 → no-op 返回 2xx
- 每次启动都是全新 sid 目录/缓冲区/进程组；同 token 在旧会话 stopped/failed 后可再次启动（新 sid）；无限实例不依赖槽位/计数器
- 停止后重复 stop 无副作用；同时点多次启动且 token 相同 → 第一个建会话，其余捕获 UNIQUE 冲突 → 303 进去

**崩溃 / 容器重启 reconcile（portal 启动时）**：

1. 遍历 DB 非终态行 → 按记录的 `pgid`（或 `worker_pid`）清理：扫描 `/proc/*/stat` 找 `pgrp == pgid` 的进程（覆盖 worker 已死但 Xvfb/webots 仍存活的情形），且其 `/proc/<pid>/environ` 含 `FOGSIM_SID=<sid>` → `killpg(pgid, SIGTERM)`→3s→`SIGKILL`（**必须用 env 标记校验，避免在共享 PID 场景误杀**）→ 行改 `failed`（message="portal restarted"）
2. 清理 `/dev/shm/fogsim/*`（无活跃会话的 state.bin/目录）；清理属本容器 UID 且 pid 已不存在的残留 Xvfb（`.X*-lock`/`/tmp/.X11-unix` 僵尸项）
3. 若 31000 端口 bind 失败 → portal 启动 fail-fast（明确日志）
4. 优雅退出：uvicorn 以 `--timeout-graceful-shutdown 5` 运行；lifespan shutdown 时先取消所有 MJPEG/gateway 任务（关闭连接），再**并行**对所有非终态会话执行 stop 流程（总时延 ≤ compose `stop_grace_period: 30s`）

**保留/清理**：终态会话目录默认保留最近 50 个或 7 天（可配）；`state.bin` 终态即删（tmpfs）；`session.json`/日志随目录保留；定期清理任务（portal 后台每小时）。

## 10. 客户端 SDK

### 10.1 `user/fogsim_api.h`（单头 C99，header-only、POSIX、零依赖，目标板可直接用）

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

/* 负返回值：-errno，或以下协议错误码 */
enum {
    FOGSIM_ERR_BAD_TOKEN    = -1001,
    FOGSIM_ERR_BAD_VERSION  = -1002,
    FOGSIM_ERR_NOT_READY    = -1003,
    FOGSIM_ERR_BUSY         = -1004,
    FOGSIM_ERR_NO_FRAME     = -1005,
    FOGSIM_ERR_BAD_LEN      = -1006,
    FOGSIM_ERR_BAD_STATE    = -1007,
    FOGSIM_ERR_UNKNOWN_TYPE = -1008
};

/* 连接 + HELLO(token) 握手；0=ok，<0=错误码（上表或 -errno） */
int  fogsim_connect(fogsim_client* c, const char* host, uint16_t port, const char* token);
void fogsim_close(fogsim_client* c);
int  fogsim_set_servo(fogsim_client* c, float servo_deg);
int  fogsim_set_motorspeed(fogsim_client* c, float left_mps, float right_mps);
int  fogsim_get_framebuffer(fogsim_client* c, uint8_t* rgb, size_t cap, fogsim_fb_meta* meta);
int  fogsim_get_imu(fogsim_client* c, fogsim_imu* imu);
#endif
```

实现要点：帧头/头字段 LE 逐字段打包解包（**禁止结构体强转**，见 §5.2 packed 提示）；`send_all`/`recv_all`；**`TCP_NODELAY` + `SO_KEEPALIVE`**；`fogsim_connect` 设 `SO_RCVTIMEO`/`SO_SNDTIMEO`（默认 2s，可后续提供 setter）并发 HELLO 等 HELLO_OK（ERROR 文本映射到上表错误码；`NOT_READY` 返回 `FOGSIM_ERR_NOT_READY`，由调用方重试，不内部重试）；`fogsim_get_framebuffer` 先读 8 字节帧头并分流：`FB` → 读 24 字节头（packed 解包）、校验 `bytes == width*height*3` 且 `cap` 足够（否则**丢弃剩余 bytes 保持流同步**并返回 `-EMSGSIZE`）；`ERROR`（如 NO_FRAME）→ 映射为负码并**保持连接**；其他未预期 type → 协议错（标损坏）；超时时如处于帧中间 → 返回 `-ETIMEDOUT` 并标记连接损坏（后续调用失败，需 `fogsim_close` 重连）；不内建线程；header-only 用 `static inline` 避免多 TU 重定义。客户端应比较 `seq` 判断新帧，并按自身周期 sleep/节流（勿无延迟紧循环拉整帧）。

- token 来源：调用方在启动算法前从会话页 / `session.json` 取得并传入（示例 `./line_follow <host> 31000 <token>` 或 `--session session.json`）；固定端口下无需为每个会话重编译。

### 10.2 `user/fogsim_api.py`

镜像同接口的 class（标准库 `socket`+`struct`），`connect(host, port, token)`，供测试/桌面联调。

### 10.3 示例

- `user/examples/line_follow.c`：连接（host/port/token；遇 `NOT_READY` 重试连接）→ 循环（~30Hz 节拍，按 `seq` 判新帧）：`get_framebuffer` → 取图像下半部灰度 → 阈值二值化 → 质心列与图像中心误差 → 比例映射 `servo_deg`；`set_motorspeed(0.5, 0.5)` 常速；Ctrl-C 发停车指令（servo=0, motorspeed=0）
- `user/examples/line_follow.py`：同上 Python
- `user/README.md`：编译 `gcc -O2 -o line_follow line_follow.c`；用法 `./line_follow <host> <port> <token>`

## 11. Docker 与部署

### 11.1 Dockerfile 要点（单镜像）

```dockerfile
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb libgl1-mesa-dri libglx-mesa0 libglu1-mesa libxi6 libxmu6 libxrender1 libxrandr2 \
    python3 python3-pip python3-venv build-essential ca-certificates wget bzip2 \
    && rm -rf /var/lib/apt/lists/*

# Webots R2025a（固定版本；tarball 方式，离线可控；解压目录名以 P0 实测为准）
RUN wget -q https://github.com/cyberbotics/webots/releases/download/R2025a/webots-R2025a-x86-64.tar.bz2 \
    && tar -xjf webots-R2025a-x86-64.tar.bz2 -C /usr/local \
    && mv /usr/local/webots-* /usr/local/webots && rm webots-*.tar.bz2
ENV WEBOTS_HOME=/usr/local/webots
ENV PATH=$PATH:/usr/local/webots

# 预置 Webots 离线资产缓存（目录至少含 .keep，避免空 COPY 失败）
COPY webots-assets/ /root/.cache/Cyberbotics/Webots/assets/

# Python 依赖锁版本（requirements.txt 记录精确版本，构建可复现）
COPY requirements.txt /app/requirements.txt
RUN pip3 install --break-system-packages -r /app/requirements.txt

COPY . /app
WORKDIR /app
RUN bash /app/docker/build_controllers.sh

CMD ["uvicorn", "portal.app:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "5"]
```

- 仓库根加 **`.dockerignore`**：排除 `/data`、`.git`、`__pycache__`、`.venv`、`*.log`、`data/`（避免把本地数据/会话打进 build context）
- `requirements.txt` 锁定精确版本（fastapi / uvicorn[standard] / jinja2 / python-multipart / opencv-python-headless / numpy / itsdangerous / pytest / httpx）
- controller 编译：`g++ -std=c++17 -O2 -I$WEBOTS_HOME/include/controller/c -L$WEBOTS_HOME/lib/controller -lController ...`（Supervisor 同库；P0 核实运行时 `LD_LIBRARY_PATH`/rpath 或 `/usr/local/webots/lib/controller` 能找到 `libController`）；输出到 `/app/controllers/car_bridge/car_bridge`、`/app/controllers/freecam/freecam`（worldgen 复制进会话目录）
- Webots tarball 依赖以 P0 在容器里实测为准（可能补 `libxkbcommon`、`libgl1` 等）
- 镜像内带 `samples/`（worlds/vehicles/envconfigs）；首次启动把缺失的内置样例复制到 `/data`
- **测试依赖（pytest/httpx）装在镜像里**，`docker compose exec fogsim pytest` 一条命令跑全部
- 容器默认 root 会在 bind mount 上生成 root 属主文件（`./data`）；文档说明或按需配 user/umask（首版按 root 运行即可）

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
      FOGSIM_START_TIMEOUT: "120"
      WEBOTS_MODE: "realtime"
      # FOGSIM_PUBLIC_HOST: "192.168.1.10"   # 可选，仅主机名；session.json 里展示的 host
      # MAX_SESSIONS: "0"                    # 可选软上限（0=不限）
    shm_size: "2g"         # /dev/shm：state.bin ~6.5MB/会话（tmpfs）
    stop_grace_period: 30s
    # devices: ["/dev/dri:/dev/dri"]   # 可选：iGPU 硬件 GL（同时关闭 LIBGL_ALWAYS_SOFTWARE）
```

- 只需两个固定端口；**不需要 host 网络、不需要端口段**；`FOGSIM_API_PORT` 改端口时同步改 compose 映射。
- `/data` 用 bind mount（`./data/` 与镜像内的 samples 首次启动自动初始化；`.dockerignore` 排除之）；备份 = 复制 `./data/worlds`、`./data/vehicles`。`state.bin` 不落 `/data`（在 tmpfs `/dev/shm/fogsim/`）。
- `shm_size` 预算：`~6.5MB × 活跃会话数`；2g 约 250 会话；如设 `MAX_SESSIONS` 可据此估算。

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
| unit | 协议编解码（Python + C 头文件编译冒烟；HELLO 校验/ERROR/边界/错误码表）；world/vehicle 校验器（凸性、上限、可见性约束、steering_limit、4MiB、fps、physics、名字正则）；worldgen 输出关键节点字符串与 `worlds/` 布局；**帧/轴映射数值单测**（2D↔Webots、Webots local→契约、EUN 传感器→契约、bias 帧、OSD 透视投影）；**state.bin ABI parity（C++ 偏移常量 vs Python 常量 + 头字段）**；seqlock/atomic 读写单测（C++/Python 各自）；reset-epoch/valid 状态机；命令 level 幂等 |
| integration | 容器内（`WEBOTS_MODE=fast`）：起会话（portal API）→ 用 token 连接 31000 发 HELLO → `get_fb` 尺寸/格式正确（像素非全零）、`get_imu` 数值有限（静止重力/前进加速/左转方向已验证）；`set_servo`/`set_motorspeed` 后读 `/dev/shm/fogsim/<sid>/state.bin`（`worker/state.py` reader）观测 pose/sim 变化；`pause` 后两次 `get_fb` 的 seq/ts 相同、恢复后继续；运行中 `reset` 后 pose 回 start、ts/seq 归零、TCP 未断、NO_FRAME 直到新帧；**暂停中 reset**：`sim_state` 仍 paused（不被判 failed）、恢复后第一步生效；重复 pause/reset 幂等；token 错误 → BAD_TOKEN/NOT_READY/BUSY；两个不同 token 并发两会话互不干扰；stop → 进程组内无残留进程、token 释放、`/dev/shm/fogsim/<sid>` 删除 |
| e2e（手动） | 浏览器登录 → 启动（world+vehicle+token）→ 看双视角 MJPEG（自由视角能拖动/缩放）→ 暂停/重置/停止 → 上传 world/vehicle → 同 token 再启动（可重入/`?existing=1`）→ 多次并发启动 → MAX_SESSIONS/上传失败提示 |

- pytest fixture：会话启动器（直接调 portal API，带超时保护）；每个会话的 state reader 提供观测（pose/seq/ts/sim_step/state/epoch/valid）。
- CI 友好：不需要 GPU/显示器，`docker compose exec fogsim pytest` 一条命令；`--no-rendering` 是否可与 Camera 共存保留为 P0 验证（不行则测试也不带该开关）。
- 协议边界测试：NO_FRAME（首帧前）、HELLO 非法/长度不符、重复 HELLO、BAD_LEN 断开、未知 type 保持连接、payload>4MiB 断开、第二次连接 BUSY、SET 无回包与 ERROR 顺序。
- 生命周期测试（`test_lifecycle.py`）：状态机条件更新、START_TIMEOUT/心跳/sim 停滞超时（可注入假时钟/假进程）、stop 幂等与 killpg 兜底、reconcile 按 pgrp+env 误杀防护。
- C++ 单测（`tests/cpp/`）：seqlock/双缓冲/atomic 内存序、帧映射、ABI 偏移；由 pytest 调用 g++ 编译并运行（容器内 build-essential 已装）。

### 12.2 验收标准（每阶段 DoD）

- **P0**：容器内 headless webots 可跑；`worlds/world.wbt` + `controllers/` 布局可用；`state.bin`（`/dev/shm/fogsim/<sid>`）骨架 + ABI 自检；HELLO(token) + 4 消息往返 + `get_fb`/`get_imu` 拿到真实数据；**frames 数值校准 + 单测（§5.3：local/EUN/驱动轴/转向符号/重力）**；可见实体车模型被正确渲染；单会话 steps/s 与多会话并发 CPU/内存/帧率记录进 `docs/BENCH.md`；OSD 投影用已知障碍校准；`wb_robot_step(0)` 暂停轮询与恢复实测；controllers 继承 pgid 实测
- **P1**：示例巡线算法（C 客户端，带 token，30Hz/按 seq）连 31000 驱动车沿默认赛道行驶；舵机/电机响应模型可观察；worldgen 支持全部字段（地面碰撞/ContactProperties/coordinateSystem/电机参数/可见车体）；白雾整帧白（凸多边形，摄像头地面点）；reset（含暂停中）语义
- **P2**：Web 全流程可用（token 启动/可重入 `?existing=1`）；MJPEG 双视角 + 自由相机绝对状态镜像；暂停/重置/停止（level/epoch 幂等）；生命周期（45s 启动超时/心跳/停滞/reconcile 按 pgrp/清理 tmpfs/并行优雅停）；world+vehicle 上传（原子/上限）/列表/校验；htmx 本地化；多会话并发（≥2，无硬上限）
- **P3**：OSD 向帧上画障碍点（白之上）；文档补齐

## 13. 目录结构（最终）

```
fogsim/
├─ compose.yaml
├─ .dockerignore
├─ requirements.txt             # 锁精确版本
├─ docs/DESIGN.md               # 本文档
├─ docker/
│  ├─ Dockerfile
│  ├─ build_controllers.sh
│  └─ webots-assets/            # 离线资产缓存（至少含 .keep，避免空 COPY 失败）
├─ portal/
│  ├─ __init__.py
│  ├─ app.py                    # FastAPI app + 路由
│  ├─ auth.py                   # 共享密码 + cookie
│  ├─ sessions.py               # 生命周期：DB/状态机/spawn/监视/清理/reconcile
│  ├─ gateway.py                # 固定 31000 TCP 网关：HELLO(token)/4 API/state.bin 读写
│  ├─ buffers.py                # state.bin mmap 封装（C++ ABI 的 Python 镜像、seqlock、epoch/valid）
│  ├─ worlds.py                 # world 校验 + 上传 + 背景切换（凸性/上限/原子 rename/行人/QR）
│  ├─ vehicles.py               # vehicle 校验 + 上传
│  ├─ generators.py             # 图像/形状 World 生成器 + Vehicle 生成器
│  ├─ templates/{login,index,session,worlds,vehicles,envconfigs}.html
│  └─ static/{app.js, envconfig.js, worldgen.js, style.css, htmx.min.js}
├─ worker/
│  ├─ __init__.py
│  ├─ session.py                # worker_main：state.bin(dev/shm)/worldgen/Xvfb/webots/监督/stop
│  ├─ worldgen.py               # world.json+vehicle.json+track.png → worlds/world.wbt + scene.txt
│  ├─ skybox.py                 # 程序化 stars/solar_system cubemap
│  ├─ qr.py                     # cv2 QR 编码 PNG
│  ├─ postproc.py               # BGRA→RGB888、白雾区、envconfig 扰动、processed 槽（epoch/valid）
│  └─ state.py                  # state.bin Python 镜像（读写、ABI 常量、测试 reader）
├─ controllers/
│  ├─ car_bridge/main.cpp       # 采样/执行器模型/raw 帧/IMU/pose/reset_epoch（零网络）
│  ├─ freecam/main.cpp          # Supervisor 自由相机 + desired_paused/reset_epoch（零网络）
│  └─ common/{state_buffer.h, frames.hpp, scene_text.hpp, models.hpp, protocol.h}
├─ user/
│  ├─ fogsim_api.h / fogsim_api.py
│  ├─ fogsim_jpeg.h / stb_image.h
│  ├─ examples/{line_follow.c, line_follow.py, lap_demo.c, lap_demo.py, national2025_route.h}
│  └─ README.md
├─ samples/
│  ├─ worlds/national2025/{world.json, track.png, route.json}
│  ├─ vehicles/demo_car.json
│  └─ envconfigs/foggy_demo.json
├─ tests/
│  ├─ conftest.py
│  ├─ test_protocol.py          # HELLO/ERROR/边界/错误码
│  ├─ test_buffer_abi.py        # C++/Python ABI parity + seqlock/atomic
│  ├─ test_frames.py            # 帧/轴映射数值单测（§5.3）
│  ├─ test_semantics.py         # reset/暂停/level/owner/valid-epoch 语义
│  ├─ test_validators.py        # world/vehicle（凸性/上限/可见性/4MiB/fps/physics）
│  ├─ test_worldgen.py          # 关键节点 + 布局 + 坐标映射
│  ├─ test_osd_projection.py    # 投影单测
│  ├─ test_lifecycle.py         # 状态机/超时/stop/reconcile（假进程/假时钟）
│  ├─ test_integration.py       # 起会话 + token + 4 API + 生命周期
│  └─ cpp/                      # C++ 单测（seqlock/ABI/frames；由 pytest 编译运行）
└─ docs/
   └─ BENCH.md                  # P0 基准测试记录
```

## 14. 里程碑与任务清单

### P0 探针（先证明技术可行，1–2 天）

- [ ] 0.1 Dockerfile 能从零构建（含 .dockerignore/requirements 锁版本/pytest/httpx）；容器内 `webots --version` 正常
- [ ] 0.2 Xvfb `-displayfd` 起 display；headless 加载最小 `.wbt`；验证 `--mode=fast` / `--mode=realtime`；`--no-rendering` 与 Camera 并存；确认 Webots 项目布局（`<sid>/worlds/world.wbt` + `controllers/` + `cwd`）
- [ ] 0.3 相机 buffer 复核（BGRA/行序/时间戳/capture_ns 与渲染步偏差）；记录进 `common` 注释
- [ ] 0.4 Q1 骨架：`state_buffer.h` + `worker/state.py`（magic/version/偏移表、seqlock、双缓冲、epoch/valid、atomic 内存序、ABI 自检 + parity 测试）；`/dev/shm/fogsim/<sid>/state.bin`
- [ ] 0.5 car proto + world 模板（含地面碰撞体、`coordinateSystem "EUN"`、`GPS.local`、contactProperties、电机 maxVelocity/controlPID、**可见车体实体模型**）；车能站立/被 set velocity 走；确认 controllers 继承 pgid
- [ ] 0.6 Supervisor API：读 CAR 位姿、设 FREECAM 自身位姿、`simulation_set_mode(PAUSE)`、`node_reset_physics`；**`wb_robot_step(0)` 暂停轮询与恢复实测**；暂停中 reset 只改位姿不改 `sim_state`
- [ ] 0.7 car_bridge + freecam 通过 state.bin 跑通（raw 帧/IMU/pose ↔ 输入槽 + `desired_paused`/`reset_epoch`）；worker 后处理最小版（epoch/valid）；Python 小脚本直读 state.bin 读 FB/IMU
- [ ] 0.8 OSD 投影用已知坐标障碍物校准（离屏截图对照）；记录相机安装→像素的公式
- [ ] 0.9 benchmark：单会话 steps/s、多会话（4/8）CPU/内存、llvmpipe 实际 fps、tmpfs 占用 → 填 `docs/BENCH.md`
- [ ] 0.10 **frames 校准**：按 §5.3 用静止重力/前进加速/左转 gyro/GPS 轨迹锁定 local/EUN→契约映射、转向/驱动符号、yaw 符号；写入 `controllers/common/frames.hpp` + `test_frames.py`（C++/Python 双份单测）

**DoD**：headless webots + state.bin 链路可跑；FB/IMU 字节正确；frames 单测通过；可见车模型渲染正常；舵机/电机指令在 fast 模式可观测车动；暂停/恢复可用。

### P1 API 闭环（2–3 天）

- [ ] 1.1 舵机标定插值 + 死区/限速/一阶（servo_deg 域→最后标定）；电机双通道模型（含 direction sign）
- [ ] 1.2 IMU：先转契约系再加噪声/偏置（`imu_seed`）+ 契约轴单测；世界/车辆快照 + `scene.txt`（`state_path`/`imu_seed`）
- [ ] 1.3 portal TCP 网关：HELLO(token) 校验/4 API/ERROR 错误码/单连接/BUSY/NO_FRAME/请求顺序；`state.bin`（tmpfs）路由
- [ ] 1.4 单头 C 客户端（token 握手/错误码枚举/TCP_NODELAY+KEEPALIVE/packed 解包/流同步）+ Python 客户端
- [ ] 1.5 line_follow 示例（30Hz/按 seq/NOT_READY 重试）；默认 demo 世界 + 默认车辆（可见实体模型）
- [ ] 1.6 fast 模式集成测试（含"读取 state.bin 观测位姿变化"、reset 含暂停中）
- [ ] 1.7 白雾（凸多边形、摄像头地面点）在 postproc 实现

**DoD**：示例算法带 token 连 31000 驱动车在赛道行驶；进雾区 fb 变白（凸多边形）；reset 语义符合 §5.3。

### P2 平台化（3–4 天）

- [ ] 2.1 portal 登录/主页/启动表单（world+vehicle+token）/DB/状态机/token 规则（正则、活跃唯一、303 重入 `?existing=1`、MAX_SESSIONS 409）
- [ ] 2.2 生命周期：spawn worker（cwd=/app）、监视线程、45s 启动超时、心跳/停滞、desired_paused/reset_epoch、stop/cleanup（tmpfs）、reconcile 按 pgrp+env、保留策略、并行优雅停（timeout-graceful-shutdown 5）
- [ ] 2.3 观看页：MJPEG 双视角（cam/free）、自由相机绝对状态镜像 + 鼠标 orbit/pan/zoom、暂停/重置/停止（幂等）
- [ ] 2.4 world/vehicle 列表/校验/上传（含 overwrite、凸性、上限、可见性约束、4MiB、原子 rename）、缩略图/日志路由
- [ ] 2.5 compose（8000+31000、bind mount、shm_size 2g、stop_grace_period）、htmx 本地化；两会话并发 + 同 token 重入
- [ ] 2.6 会话页 session.json（host 去端口）、API 地址展示、actual fps

**DoD**：§12.1 e2e 手动清单全过。

### P3 增强

- [ ] 3.1 OSD 射线扫描 + 投影 + 叠加（白雾之上）
- [ ] 3.2 调优项（相机帧延迟、JPEG 质量/`format=1` 带宽、fps 降级档、freecam 帧率、`latency_s`）
- [ ] 3.3 文档/BENCH/示例完善

## 15. 默认参数汇总（可改，集中在 world.json / vehicle.json / env）

| 项 | 默认 |
|---|---|
| framebuffer | 车载相机源 1280×720，`demo_car` fps 50 → `sample_steps=2`（实际 50 Hz），FOV 120°（水平）；`GET_FB` 默认输出 640×360 JPEG |
| basicTimeStep | 10 ms（100 Hz）；IMU 快照 100 Hz |
| 会话模式 | realtime（测试 fast） |
| 自由视角 | 初始自动框住全场地；鼠标：左键 orbit（0.005 rad/px）/ 右键 pan（0.0015·distance m/px）/ 滚轮 zoom（exp(dz·0.0012)）；俯仰 5°–85°；距离 0.3–50m；分辨率 640×360；每 3 步采样；`viewcam near 0.05 far 120` |
| servo | 线性执行器：tau 0 s、空载 max_rate 300°/s（0.2 s/60°）、deadband 0°、50 Hz 刷新（20 ms，`car_bridge` 采样-保持，6°/tick）；WBT 转向扭矩 20 kgf·cm≈1.96 N·m；latency_s 0（预留，非 0 校验拒绝） |
| motor | tau 0.08 s、max_accel 3 m/s²、max_speed 3 m/s |
| 标定默认 | `[-45°, -0.45rad] [0, 0] [45°, +0.45rad]` 线性（`wheel_rad>0`=左转，偏保守的 C1 估计映射） |
| 车辆几何默认 | wheelbase 0.132 m、track_width 0.153 m、wheel_radius 0.032 m、wheel_width 0.027 m、wheel_mass 0.03 kg（逐飞 C1：总长 200 mm、总宽 180 mm、高 80 mm、轮径 64 mm）；可见轮/相机约束见 §7.5 |
| 车辆物理默认 | mass 0.65 kg（底盘；粗刚体，总质量≈mass+4×wheel_mass）、body 0.160×0.120×0.060 m、ground_clearance 0.020 m、tire_friction 10.0（负压抓地假设）、steering_limit 0.60 rad、self_collision false；**物理精度非目标**（用户侧轮速闭环） |
| 地面平台 | 赛道纹理按 world.json 尺寸映射，外围平台每边外延 GROUND_MARGIN_M=2.0 m（视觉 4 条共面 strip + 碰撞体） |
| 相机安装默认 | mount x=0.085 y=0.0 z=0.20 m，pitch -5°（向下 5°），水平 FOV 120°（底盘盒外前端上方） |
| IMU 噪声/种子 | accel σ 0.02、gyro σ 0.005、bias 全 0（契约系）；`imu_seed=12345`（reset 不重播种）；WorldInfo `randomSeed=1` |
| OSD | 默认关闭；range 1.5 m；scan_angles 60（含端点）；color (255,0,0) |
| 端口 | HTTP/MJPEG 8000；TCP API 网关 31000（`FOGSIM_API_PORT`） |
| token / 名称 | `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`（token/world name/vehicle name 同规则；禁前导点）；活跃会话唯一；结束释放 |
| 生命周期超时 | 握手 5s；启动 120s（`FOGSIM_START_TIMEOUT`，唯一来源；软件渲染冷启动可能超过 45s）；worker 心跳 5s；sim 停滞 5s（仅 running）；stop 等 worker 8s；TERM→KILL 3s；uvicorn graceful 5s |
| 会话保留 | 最近 50 个 / 7 天（`state.bin` 终态即删） |
| MAX_SESSIONS | 0 = 不限（可选软上限；超限 409） |
| 密码 | env `FOGSIM_PASSWORD`（未设默认 `fogsim` + 警告） |
| JPEG 质量 | 80（视图流） |
| 缓冲区 | `/dev/shm/fogsim/<sid>/state.bin`（tmpfs mmap，双缓冲 + seqlock；~6.5MB/会话；compose `shm_size: 2g`） |

## 16. 风险与 P0 必验项

1. **Webots 无头 OpenGL**：Xvfb + llvmpipe 是否支持 Webots 所需 OpenGL 3.3+；备选：挂 `/dev/dri`；`--no-rendering` 是否影响 Camera 渲染（`--no-rendering` 只关主视口，Camera 仍需 offscreen 渲染，需实测）
2. **相机/纹理细节（P0 已校准）**：BGRA/top-left、水平 FOV、每步复制已确认；Webots `Plane` 为局部 XY（法线 +Z）、`Cylinder` 轴为局部 +Z，EUN（Y 上）世界中地面 Plane 与 barrel Cylinder 必须 `Rx(-90°)`；Camera 节点基准朝向 `Rx(-90°)`（+Y 图像左→−Z、+Z 图像上→+Y）再叠加 pitch，freecam look-at 列为 `[forward,left,up]`；纹理方向与 OSD 投影已用真实障碍像素对齐验证
3. **IMU 轴/重力/frames（P0 已校准）**：R2025a `coordinateSystem="EUN"` 下 Accelerometer/Gyro 仍为本地系（x前 y上 z右）→ 契约 `(x,-z,y)`；InertialUnit 航向是 `rpy[1]`（绕上轴，左正）；GPS local 为 `x=X, y=-Z`；已写入 `frames.hpp`/`frames.py` 与单测；bias 在转换后相加
4. **Supervisor 与暂停/reset**：`simulation_set_mode(PAUSE)` 后 freecam 的 `wb_robot_step(0)` 轮询/恢复实测；`node_reset_physics`；写自身/他人 translation/rotation 字段；暂停中 reset：位姿立即复位、`sim_state` 保持 paused、恢复后第一步 car_bridge 生效；暂停中 freecam 是否可渲染（若可则允许刷新）
5. **软重置协同**：`reset_epoch` 单一命令；输入槽清零只在 portal；car_bridge 的 baseline/seq/valid 与 worker processed 槽（epoch/valid）的一致性；`desired_paused` level 幂等；暂停/恢复边界
6. **资源消耗**：llvmpipe 下帧率；多会话（4/8）并发的 CPU/内存/稳定性；**无实例上限**下的退化行为与软上限建议值；tmpfs `shm_size` 预算与 `/dev/shm` 写满时的失败表现
7. **Webots 离线资产缓存**：无网环境仍能加载
8. **state.bin ABI/seqlock**：C++ 侧必须用 atomic/fence（不能依赖 x86 TSO 的普通读写）；双缓冲 + 版本复核避免撕裂；packed 头禁止结构体强转；ABI parity 测试必须在 P0 通过
9. **粗刚体与电机内环**：worldgen 的 `maxVelocity`/`controlPID` 只要求"可驾驶、不抖动"，不做精确动力学/轮胎/惯量标定；P0 实测 `maxTorque 10` 会翻车，已降为 0.5 N·m；速度控制需 `wb_motor_set_position(tag, INFINITY)`；真实速度一致性由用户侧轮速闭环负责
10. **坐标映射**：2D ↔ Webots XZ 与 yaw 符号；转向 +Y 左转、驱动轴 +Z/前进负角速度；OSD 投影与真实相机成像对齐（用已知障碍校准）；可见车体（轮/相机在底盘盒外）渲染目视
11. **网关/MJPEG 稳定性**：单端口多会话；慢客户端/断线重连（SO_KEEPALIVE）；高负载下事件循环不阻塞（大帧拷贝/编码移线程池）；RGB888 带宽（~246Mbps@33fps）与目标板链路
12. **`--stdout/--stderr`**：controller 输出重定向格式与日志采集
13. **生命周期边界**：容器重启 reconcile 的 pgrp+env 清理（worker 已死但子进程存活）；Xvfb `-displayfd` 在容器 PID 空间内可用性/残留锁；controllers 是否继承 worker pgid
14. **Webots 项目布局**：`<sid>/worlds/world.wbt` + `<sid>/controllers/` + `cwd=<sid>` 下 controller 查找、纹理绝对路径解析；多 Webots 并发共享 HOME/config 是否冲突
15. **优雅退出**：uvicorn `--timeout-graceful-shutdown 5` + lifespan 取消 MJPEG/gateway + 并行 stop 会话在 `stop_grace_period: 30s` 内完成

## 17. 待确认的默认值（可后改）

- 工程名 `fogsim`；Webots 版本 `R2025a`（以构建时最新稳定版替换亦可）
- 会话默认 `realtime`；`fast` 仅测试用
- 会话保留数量/天数、超时数值、缓冲区大小等见 §15
- 仅凸多边形雾区、OSD 画点为 3×3 红点、投影取"摄像头同高竖直面点"
- token/名称规则 `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`（用户输入、活跃唯一、303 重入 `?existing=1`）
- 其余见 §15 默认参数表

已定（v1.3）：主机被动 + mmap 状态缓冲区（`/dev/shm/fogsim/<sid>/state.bin` tmpfs）；固定 31000 网关 + HELLO(token)；用户提供 token（活跃唯一/可重入）；MJPEG 拉流；无实例上限、无槽位；生命周期管理（状态机/45s 超时/pgid/reconcile/level+epoch 命令）；采样按仿真步对齐；`vehicle.json` 含粗刚体物理/可见实体模型/相机安装/OSD（物理精度非目标，用户侧轮速闭环）；vehicle 上传；world 凸雾区；`coordinateSystem "EUN"` + `GPS.local` 双帧经 frames 模块校准；地面碰撞体；Webots 布局 `worlds/`+`controllers/`。

历史（v1.2，已被 v1.3 更新覆盖）：主机被动 + mmap 状态缓冲区；固定 31000 网关 + HELLO(token)；用户提供 token（活跃唯一/可重入）；MJPEG 拉流；无实例上限、无槽位；生命周期管理（状态机/超时/pgid/reconcile）；采样按仿真步对齐；`vehicle.json` 含物理/相机安装/OSD；vehicle 上传；world 凸雾区；`coordinateSystem "EUN"`；地面碰撞体。

---

## 18. v2.1 实现增补（协议 v2 / envconfig / 硬件渲染 / 回传 / 平台）

> 2026-12-18 实现后增补。**与 §1–§17 冲突处（RGB888 FB、HELLO v1、640×480/640×360、白雾/OSD、root 运行、compose shm 2g 等）以本节为准。**

### 18.1 真实相机原则与视频管线

- **核心原则**：服务器不返回真实摄像头不会返回的东西。`GET_FB` 只返回真实相机 JPEG，不含 OSD 红点、pose/真值/模拟器叠层；`fog_polygons` 在 v2.2 起作为「能见度 0」白雾重新生效（相机地面点落入多边形 → 整帧纯白 `(255,255,255)`，在扰动前直接返回，Free View 不受影响）。
- 管线：
  `Webots Camera（BGRA，默认 1280×720）→ envconfig 相机/光照扰动 → 真实相机 RGB（processed 槽，Web Camera View 用，MJPEG q88 + 缓存）→ cam_init resize/灰度/JPEG（受 envconfig jpeg_quality_cap 限制）→ fb 槽（JPEG）→ GET_FB`。
- `vehicle.osd` 仍**废弃**（校验兼容旧文件但不进入相机/API/Web Camera View）；`track.fog_polygons` 语义见 §18.10（白雾生效）。envconfig 雾在 worker 相机后处理按深度施加，Webots 世界不再放全局 `Fog` 节点（避免 Free View 被雾遮挡，见 §18.9）。
- Free View 默认 1280×720，仅 Web 观战 UI 使用，不通过 API 暴露。
- Web MJPEG 质量 `FOGSIM_MJPEG_QUALITY` 默认 88（范围 1..100），相机视图再与 session envconfig 的 `camera.jpeg_quality_cap` 取较小值；有界 LRU JPEG 缓存 key=`(sid, view, epoch, seq, quality)`（最多 128 帧）；`main.wide` 最大宽度 1280px 避免放大。
- 会话页新增第三视图 **下位机回传 / Algo View**（`#algo-view`），前端每 300ms 轮询 `/s/<token>/user/state` 切换 NO SIGNAL 遮罩与状态信息。

### 18.2 state.bin ABI v2（`FOGSBUF2`，version 2）

- 布局常量：`HEADER_SIZE=512`、`CONTROL_OFF=512`、`INPUT_OFF=768`、`CAM_OFF=832`、`IMU_OFF=960`、`CAMCFG_OFF=1088`、`FIRST_SLOT_OFF=1280`；控制/输入/相机/IMU 子结构保持原语义。
- 帧槽（双缓冲 + seqlock，共 5 个）：
  - `raw`：BGRA（Webots 渲染，1280×720×4）
  - `processed`：真实相机全分辨率 RGB888（Web Camera View）
  - `free`：Free View RGB888（默认 1280×720）
  - `fb`：变长 JPEG（`GET_FB` 输出），容量 **2 MiB**，最大宽高 = 相机源宽高
  - `user`：变长 JPEG（下位机 `PUT_PROC` 回传），容量 **512 KiB**，最大宽高 = 相机源宽高
- `FrameMeta` 保持 64B packed；原 reserved 启用为 `mode`（偏移 56, u8）与 `quality`（偏移 57, u8）。
- JPEG 槽写入规则：`bytes ≤ capacity`、`width ≤ source_w`、`height ≤ source_h`、`format=FMT_JPEG`、valid 帧必须非空；不再要求占满容量。RGB 槽仍要求 valid 帧满容量且尺寸等于槽尺寸。
- `cam_init` 配置块（128B，独立双 seqlock）：
  - 请求（gateway 写）：`req_ver(0,u64)`, `req_seq(8,u64)`, `req_w(16,u16)`, `req_h(18,u16)`, `req_mode(20,u8)`, `req_quality(21,u8)`
  - 应用（postproc 写）：`app_ver(24,u64)`, `app_seq(32,u64)`, `app_w(40,u16)`, `app_h(42,u16)`, `app_mode(44,u8)`, `app_quality(45,u8)`
  - `StateBuffer.create` 初始化默认请求/应用配置（宽度≤640 等比降采样、彩色、q80）。
- 默认渲染分辨率：相机 1280×720、Free View 1280×720（`DEFAULT_RAW_W/H`、`DEFAULT_FREE_W/H`、C++ Layout 默认同步）；`shm_size` 调至 `4g`（约 24MB/会话，含 JPEG 槽）。
- ABI parity、C++/Python 探针同步更新：`controllers/common/state_buffer.h`、`worker/state.py`、`tests/cpp/state_probe.cpp`、`tests/test_buffer_abi.py`。

### 18.3 协议 v2（`portal/gateway.py`）

- `HELLO` 必须 `proto_ver=2`，否则 `BAD_VERSION` 并断开；`HELLO_OK` 仍 type `0x00` 空 payload。
- 新增/变更消息：

| type | 方向 | 名称 | payload |
|---|---|---|---|
| `0x12` | C→S | `CAM_INIT` | `<HHBBH`: u16 w, u16 h, u8 mode(0彩/1灰), u8 quality(1..100), u16 rsv（8B） |
| `0x92` | S→C | `CAM_INIT_OK` | 同 8B 生效配置 |
| `0x13` | C→S | `PUT_PROC` | 24B 头 + JPEG（无 ACK，latest-wins） |
| `0x81` | S→C | `FB` | 24B 头 + JPEG |

- **FB 头（24B packed）**：`u32 seq, u16 width, u16 height, u8 format(=1), u8 mode, u8 quality, u8 rsv, u64 capture_ns, u32 bytes`；`capture_ns` 仍在偏移 12。
- **`CAM_INIT` 校验**：宽/高为整数、偶数、`≥32`、不超过相机源分辨率；宽高比与源一致（容差 1%）；mode∈{0,1}；quality∈[1,100]；任一不满足返回 `ERROR BAD_CONFIG` **且保持连接**。合法请求写 cam cfg 请求并立即失效 `fb`（GET_FB → NO_FRAME），返回 `CAM_INIT_OK`；payload 长度≠8 沿用 `BAD_LEN` 关闭策略。postproc 应用新配置、写 applied 记录并重处理当前 raw 帧。
- **`PUT_PROC` 校验**：payload≥24B；`format=1`、`bytes` 等于实际 JPEG 长度、`0 < len ≤ 512KiB`、宽高>0 且≤相机源分辨率、mode∈{0,1}；解析 JPEG SOI/EOI 与 SOF：JPEG 尺寸必须匹配头、mode=1 时分量数=1、mode=0 时分量数=3。非法返回 `ERROR BAD_IMAGE` **且保持连接**，不写槽；成功则**服务器生成递增 seq** 写入 `user` 槽（latest-wins），记录 `time.monotonic()` 推送时刻与 2s 滑动窗口（fps 估算）。reset 清空 user 槽并清空 gateway 推送状态；TCP 断开清空推送状态（立即 NO SIGNAL）。
- **NO SIGNAL 规则**：`has_signal = connected && last_push != null && age_ms ≤ timeout_ms && user 槽有效`；`timeout_ms = FOGSIM_ALGO_TIMEOUT_MS`（默认 1000，最小 50）；未推、超时、断连均 false；恢复推流后自动 true。Web 端仅用文本/遮罩，服务端不生成占位图。
- **接口**：`GET /s/<token>/user.mjpg`（user 槽 JPEG 原样透传，按 `(epoch, seq)` 去重）；`GET /s/<token>/user/state`（JSON：`has_signal, connected, age_ms, timeout_ms, fps, seq, width, height, mode, quality`）；`cam.mjpg`/`free.mjpg` 使用缓存编码；`session.json` 追加 `envconfig`、`renderer`、`renderer_note`。
- 错误文本新增 `BAD_CONFIG`(-1009)、`BAD_IMAGE`(-1010)；客户端映射表同步。
- **SDK**：`user/fogsim_api.h`（C99 单头、POSIX、零依赖）、`user/fogsim_api.py`（标准库）、`user/stb_image.h`、`user/fogsim_jpeg.h`、`user/README.md`。示例收口在 `user/examples/`：`line_follow.c`（stb_image 解码 JPEG，`-lm`）、`line_follow.py`（cv2 解码 + 可选 PUT_PROC 二值图回传）、`lap_demo.c` / `lap_demo.py`。


### 18.4 envconfig（环境/传感器扰动，默认理想世界）

- 位置：`data/envconfigs/<name>.json`；`portal/envconfigs.py` 提供校验/原子上传/列表；Web **`/envconfigs`** 管理页；首页启动表单可选 Envconfig（空 = 内置 ideal）。会话目录写解析后的 `envconfig.json` 快照，DB/`session.json` 记录名称；`seed_samples` 会补全 `samples/envconfigs/`（含 `foggy_demo.json`）。
- 核心实现：`worker/envconfig.py`（单一真源）：`IDEAL` 默认、`validate_envconfig(data, name)` 严格校验（未知字段报错、类型/范围/长度/枚举）、`resolve_envconfig(partial)` 合并默认、`ideal_envconfig()`。
- Schema v1（全部可选，缺省=0/关闭）：
  - 根：`schema_version=1`、`id`(与文件名一致)、`description`、`seed`(int≥0)
  - `fog`：`enabled`(bool)、`visibility_m`(0.01..1000)、`color_rgb`(3×int 0..255)、`fog_type` ∈ `LINEAR/EXPONENTIAL/EXPONENTIAL2`
  - `lighting`：`exposure_ev`(-10..10)、`sky_color`(3×[0,1])、`directional_intensity`(0..5)、`directional_color`(3×[0,1])、`tint_rgb`(3×[0,4])、`flicker_hz`(0..50)、`flicker_depth`(0..1)
  - `camera`：`exposure_ev`(-10..10)、`gamma`(0.01..5)、`blur_sigma_px`(0..50)、`motion_blur_length_px`(0..200)、`motion_blur_angle_deg`(-360..360)、`noise_gaussian_sigma`(0..128)、`salt_pepper_prob`(0..1)、`jpeg_quality_cap`(int 1..100，默认 100)、`dropout_prob`(0..1)、`latency_ms`(0..10000，保留)
  - `imu`：`extra_accel_noise`/`extra_gyro_noise`(0..100)、`bias_walk_accel/gyro`(3×[0,10])、`scale_error`(6×[0.01,10]，默认 1)、`dropout_prob`(0..1)、`latency_ms`(0..10000，保留)
- 语义：envconfig 层叠加在车辆基线（IMU 噪声/偏置）之上，不覆盖；固定 `seed`；相机扰动按 `(seed, epoch, seq)` 派生确定性 RNG；reset 重置 IMU env bias-walk/RNG（car_bridge），车辆 IMU RNG 保持 reset 不重播种。`latency_ms` 已校验但延迟队列留待后续阶段（当前不施加延迟）。
- 落点：
  - **worldgen**：`lighting` 静态部分 → `Background.skyColor`、`DirectionalLight { intensity, color }`；**不生成 Webots 全局 `Fog` 节点**（否则 Free View 也被雾遮挡）。
  - **postproc**：`apply_camera_fog`（在相机扰动之前）：相机射线按 `vfov/hfov/mount pitch` 与地面求交，按 `visibility_m`/`fog_type` 计算雾因子并混入 `color_rgb`；地平线以上射线按远距全雾处理；仅在 processed/FB 槽生效，Free 槽保持干净。`apply_camera_env` 顺序：dropout(确定性跳过) → 曝光(环境+相机 EV) + flicker → tint → gamma → 高斯模糊 → 运动模糊 → 高斯噪声 → 椒盐噪声 → clip；理想配置有快速路径直接返回原图。`encode_camera_fb`：resize(INTER_AREA) → 可选灰度 → JPEG（quality=min(cam_init q, env jpeg_quality_cap)，超 2MiB 自动降质量重试）。
  - **scene.txt**：新增 `env_imu extra_accel X extra_gyro Y dropout P seed S scale s0..s5 walk w0..w5`；`scene_text.hpp` 解析为 `SceneConfig.env_*`。
  - **car_bridge**：在车辆基线噪声/偏置后叠加 `base*scale + env_bias_walk + extra_noise`；bias walk 为 `b += walk*N(0,1)*sqrt(dt)`；`dropout` 时跳过该步 IMU 发布；使用独立 `env_rng(env_seed)` 与 drift 状态，reset 时清零/重播 env RNG。
  - `fog_polygons` 白块与 OSD 废弃（见 §18.1）。

### 18.5 硬件渲染（AMD/Intel 核显）与清晰度

- 方案：**VirtualGL 3.1.2（`vglrun -d egl`）+ Mesa EGL + Xvfb**；Xvfb 提供显示但不提供硬件 GLX，GLX 调用由 VirtualGL 转发到 `/dev/dri/renderD*` 的 Mesa EGL。
- 镜像：Dockerfile 安装 `libegl-mesa0`、`libgbm1`、`mesa-utils`、`util-linux` 与 VirtualGL `.deb`；Webots 缓存迁至 `/home/fogsim/.cache/Cyberbotics/Webots/assets`。
- 部署：`compose.gpu.yaml` overlay 映射 `devices: ["/dev/dri:/dev/dri"]`；基础 `compose.yaml` 不映射，可在无 GPU 主机运行。若 render node 非全局可读，可加 `group_add: [render/video gid]`。
- Worker 选择（`worker/session.py::select_renderer`）：`FOGSIM_RENDERER=auto`（默认）在有 `vglrun` 且有可写 `/dev/dri/renderD*` 时硬件，否则软件；`hardware` 强制硬件但不可用仍回退并记录原因；`software` 强制软件。软件设 `LIBGL_ALWAYS_SOFTWARE=1`，硬件移除该变量并使用 `[vglrun, "-d", "egl"]` 前缀。实际 renderer/note 写入 `worker.log`、`session.json` 与状态栏。
- Xvfb 屏幕提升为 1920×1080×24；默认 Free/Camera 均 1280×720。
- 注：当前开发机为 Intel UHD + NVIDIA；AMD 核显路径使用同一 Mesa EGL/radeonsi 机制，需在目标 AMD 主机复测一次并确认 `/dev/dri` 权限。

### 18.6 会话删除与数据权限

- `SessionManager.delete_session(sid)`：仅 `stopped/failed` 可删；路径防穿越；清理 `_active_procs`/`_stall_track`/BufferPool、`/dev/shm/fogsim/<sid>`、`data/sessions/<sid>`、DB 行；token 立即释放可复用。活跃会话抛出 `InvalidSessionState`。
- `delete_by_token(token, stop_active=True)`：活跃会话先 `stop_sid` 再删；`delete_finished()` 批量清理终态。
- 路由/UI：`POST /sessions/{sid}/delete`（终态 Delete；活跃需 `stop=1` 的 Stop & Delete）、`POST /s/{token}/delete`、`POST /sessions/clear-finished`；首页列表 Actions 列（二次确认）与 Clear finished 按钮。
- 容器降权：`docker/entrypoint.sh` 以 root 启动时 `chown -R ${FOGSIM_UID:-1000}:${FOGSIM_GID:-1000}` 到 `/data`、`/home/fogsim`、`/tmp/fogsim`，准备 `/tmp/.X11-unix`，然后 `setpriv --reuid --regid --keep-groups` 运行 uvicorn/worker/Webots。修复历史 root 属主 `./data`；compose 传入 UID/GID 且 `shm_size: 4g`。

### 18.7 测试与验收增补

- 测试覆盖（本地 `pytest`）：会话删除/Stop&Delete/Clear finished、路径安全、envconfig 快照；协议 v2 握手/错误/CAM_INIT 合法非法（BAD_CONFIG 保持连接）/JPEG FB 头/PUT_PROC 合法非法（BAD_IMAGE 保持连接）/latest-wins；NO SIGNAL 超时/恢复/断连（实时 gateway + HTTP state）；ABI v2 新槽位/JPEG 变长写/cam cfg parity；postproc 真实相机纯净性（无 OSD/白雾）、cam_init 灰度/缩放/质量上限、envconfig 确定性/丢帧/相机深度雾（Free View 无全局 Fog）、扰动编辑器表单解析/校验；worldgen 灯光/无全局 Fog/env_imu、科技感车体与阿克曼 C++ 单测；renderer 选择与回退；客户端/C 探针/示例编译（`-lm`）；lap_demo 合成帧单元测试。
- 容器验证：重建镜像、真实 Webots 会话（软件/硬件路径）启动、`GET_FB` JPEG 解码、`CAM_INIT` 切换、`PUT_PROC` 回传、页面对应状态；`lap_demo.py` 在 national2025 回归一圈。

### 18.8 已知限制 / 后续

- `latency_ms` 仅进入 schema/校验，尚未实现真实延迟队列（相机/IMU）。
- Web Camera View 始终显示全分辨率真实相机画面（不做 `cam_init` 降采样），下位机输出格式由 `CAM_INIT` 单独决定。
- `PUT_PROC` 为最新帧覆盖、无历史缓冲、不落盘；Algo View NO SIGNAL 由前端轮询判定，MJPEG 流本身保持连接。
- 硬件渲染依赖宿主机驱动/render node 权限；VirtualGL 与个别 GPU 驱动组合需实测，可随时以 `FOGSIM_RENDERER=software` 回退。

### 18.9 v1.5 小修（自由视图雾 / 扰动编辑页 / 车辆外观与阿克曼 / Algo View 框）

- **Free View 不受雾影响**：从 WBT 移除所有 Webots `Fog` 节点；envconfig `fog` 改由 `worker/postproc.py::apply_camera_fog` 在车载相机管线施加（射线-地面深度、三种 fog_type、降低分辨率估算后插值，近地清晰/远景雾色）；`processed`/`fb` 有雾，`free` 槽保持原图。
- **`/envconfigs` 可视化扰动编辑器**：`portal/envconfigs.py::BUILDER_SECTIONS` 声明式 schema（fog/lighting/camera/imu 全部字段）；页面为每个数值字段渲染滑条 + 数字框（`portal/static/envconfig.js` 双向同步），支持载入已有 Envconfig（含内置 `foggy_demo`）、Ideal 重置、实时 JSON 预览；`POST /envconfigs/create` 解析表单（缺省字段填 ideal）、校验并原子保存，保留原 JSON 上传。当前端到端跑圈测试用例仍为 `user/examples/lap_demo.py`（national2025 + demo_car；可选 `foggy_demo` 扰动预设）。
- **科技感车体与阿克曼转向**：`worker/worldgen.py` 为新外观（金属蓝壳/玻璃座舱/青色 LED/车顶 LiDAR/尾翼/相机吊舱/金属轮辋+霓虹轮毂+辐条），仅视觉几何，不改碰撞/质量；`models.hpp::ackermann_angles` 用中心转角、轴距 `wheelbase_m`、轮距 `track_width_m` 计算左右前轮角（内轮更大，逐轮按 `steering_limit_rad` 限幅），`scene.txt` motor 行新增 `wheelbase/track`，`car_bridge` 分别驱动 `steer_l/steer_r`。
- **Algo View 视频框位**：`.algo-stage` 固定 16:9、带边框与圆角并始终占位；图像绝对定位 `object-fit: contain`；NO SIGNAL 叠层 `inset:0` 居中显示，不再因无流/图片未加载而塌陷、文字叠在一起。

### 18.10 v2.2 增补（生成器 / 天空盒 / 行人 / 二维码 / 白雾 / 折叠 UI）

- **生成器**：新增 `portal/generators.py`、`portal/static/worldgen.js`、路由 `POST /worlds/generate`、`POST /vehicles/generate`、`POST /worlds/{name}/background`。World 图像模式：上传底图 + 现实 `width_m/height_m`，前端画布放置起点/障碍/行人路径/凸雾区/二维码，提交 `world_meta` JSON；后端 `normalize_track_image`（≤4096 px、16bit/alpha 规范化、转 PNG）后复用 `upload_world`。形状模式生成 oval/stadium 灰度赛道。Vehicle 生成组装 JSON 后复用 `validate_vehicle_data`/`upload_vehicle`。
- **天空盒**：`worker/skybox.py` 程序化生成六面 512×512 cubemap；`world.json.background` 支持 `default/stars/solar_system`；`worldgen` 写 `Background.{back,bottom,front,left,right,top}Url`；Worlds 页背景下拉切换。
- **行人**：`worker/worldgen.py::_pedestrian_solid` 生成带 `Physics` 的 `DEF OBSTACLE_<id>` Solid；`scene_text.hpp` 解析 `pedestrian/motion`；`freecam` 行走 + 碰撞释放 + 冲量撞飞 + `events.log`；会话创建/worker 启动时创建空 `events.log`，portal 日志白名单与 session 页新增 `events.log` 链接。
- **二维码**：`worker/qr.py`（`cv2.QRCodeEncoder_create` + 静区 + 512px 缩放）；`worldgen` 写 `<sid>/worlds/qr/<id>.png` 并生成竖直标牌 Solid。
- **白雾**：`worker/postproc.py::process_raw_frame` 开头检测相机地面点是否在 `fog_polygons` 内，命中直接返回纯白帧（跳过全局雾/扰动，开销 O(顶点数)）；`test_osd_projection.py` 已按新语义更新。
- **折叠 UI**：`/envconfigs` Builder 与 JSON 上传、`/worlds` 生成（图像/形状）与上传、`/vehicles` 生成与上传全部包进默认收起的 `details.collapsible`；`envconfig.js` 载入预设时自动展开 Builder；错误时对应面板自动 `open`。
- **测试**：新增 `tests/test_generators.py`、`tests/test_skybox.py`；扩展 `test_worldgen.py`（行人/QR/天空盒/默认背景）、`test_validators.py`（background/pedestrian/motion/qr）、`test_app.py`（生成/换背景/折叠/events.log）、`test_lifecycle.py`（events.log 快照）。
