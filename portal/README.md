# portal/ — Web 门户与下位机网关

portal 是 FastAPI 应用，负责浏览器里的登录、页面展示、World / Vehicle / Envconfig 管理、会话管理、三个视频视图，以及会话内部 Unix socket + 外部板卡 TCP 的 API 网关。

## 目录说明

- `app.py`：路由、页面渲染、MJPEG 与回传图像流。
- `sessions.py`：会话状态、子进程启动与停止、健康检查、数据快照，状态保存在 SQLite；负责 workspace 上传与编译编排。
- `workspace.py`：上传文件/压缩包的安全解压与原子覆盖（禁止路径穿越、链接和特殊文件，限制大小与数量）。
- `compiler.py`：`fogsim.json` / `build.sh` / `run.sh` / CMake / Makefile / 单文件识别，编译后扫描可执行文件并写入 `compile.log`。
- `sandbox.py`：编译/运行沙箱命令构造与执行，优先 nsjail，其次 bubblewrap，本地开发可显式使用 `local`；超时后杀进程组。
- `recording.py`：服务端 FFmpeg 录像，点击一次同时录制 Free View、Camera View 和下位机回传三路，分别生成 3 个 mp4 供选择下载；限制帧率/时长/大小，停止会话时自动结束并清理。
- `jobs.py`：agent headless HTTP 任务管理（创建、后台运行、shell/日志/结果、并发/速率限制和 TTL 清理）。
- `buffers.py`：读取 `/dev/shm/fogsim/<sid>/state.bin`，取得视频帧、仿真状态和心跳。
- `gateway.py`：协议 v2 的 GatewayServer，按会话管理 Unix socket，并可在 `FOGSIM_TCP_API=1` 时监听外部 TCP 端口（默认 31000）；外部连接用每会话随机 `api_token` 在 HELLO 中鉴权，随后处理 `GET_FB`、`CAM_INIT`、`PUT_PROC`、控制和 IMU 请求。
- `worlds.py`、`vehicles.py`、`envconfigs.py`：三类配置的校验、存取和删除。
- `generators.py`：表单生成 World、Vehicle 和路线，以及路线预览渲染。
- `static/worldgen.js`、`static/routegen.js`、`static/envconfig.js`：World 画布编辑器、路线编辑器和 Envconfig 可视化编辑器。
- `templates/`：login、index、session、worlds、vehicles、envconfigs 六个页面。

## 页面怎么用

首页可以新建会话。选择一个 World、一个 Vehicle，可选一个 Envconfig，直接启动即可，会话标识由服务端自动生成。启动需要一点时间，软件渲染下通常几秒到几十秒，状态变成 `running` 后就能查看画面或连接会话内部 API。

Worlds 页面列出已有 World 的缩略图和基本信息，每一行可以直接切换背景主题，已经有路线的 World 还会显示路线长度、路径点数量和 `route.json` 链接。生成 World 有两种方式：

- 图像底图：上传一张图片并填写对应的真实 `width_m`、`height_m`。画布上可以点选放置起点、障碍物、行人及其移动路径、凸多边形雾区和二维码，然后提交生成。图片过大时会等比缩到 4096 像素以内，透明区域会铺白底。
- 快速形状：不传图片，直接选择 oval 或 stadium 和场地尺寸，生成一条环形赛道。

“生成路线”面板用于给已有 World 快速做一条闭合赛道线。选择 World 后，画布会显示赛道图和起点，在赛道上按行驶顺序依次点击路径点，再提交即可。服务端会沿赛道自动连接相邻路径点并闭合回第一个点，同时绕开 World 里的静态障碍，结果保存为 World 目录下的 `route.json`，可以在面板里查看长度、最小离边距离、最大曲率和预览图。已经有路线的 World 会把已有路径点载入编辑器，方便继续修改或重新生成。

有路线后，World 列表的路线列和“生成路线”面板里会出现“生成头文件”按钮，点击下载 `<world>_route.h`。头文件定义 `FOGSIM_ROUTE_NAME`、`FOGSIM_ROUTE_LENGTH_M`、`FOGSIM_ROUTE_N` 以及 `FOGSIM_ROUTE_X`、`FOGSIM_ROUTE_Y` 两个闭合路线坐标数组，用法见 [../user/README.md](../user/README.md)。

Vehicles 页面的表单已经填好 `demo_car` 的默认值，可以修改车辆几何、物理参数、执行器、相机和 IMU，再生成新的 Vehicle 配置。

Envconfigs 页面提供滑条和数字输入框，可以载入已有预设（内置 `foggy_demo`）、一键恢复理想环境、实时查看 JSON 并保存。也可以直接上传 JSON 文件。

会话页面展示 Free View、Camera View 和 Algo View，并提供 Pause、Resume、Reset、Stop 和日志链接。页面下方的“代码上传与编译”面板可以上传单个源码文件或 zip/tar 压缩包，覆盖当前会话的 `workspace/`，然后点击编译；编译输出写入 `compile.log`，构建元数据写入 `build.json`，页面和 `/s/<sid>/logs/compile.log` 都能直接查看。停止后的会话可以在列表里删除，运行中的会话使用 Stop & Delete 会先停止再清理。清理内容包括会话目录、`/dev/shm` 里的共享内存和数据库记录。

编译支持按优先级识别：`fogsim.json`、`build.sh` / `run.sh`、`CMakeLists.txt`、`Makefile`、单个 `.c`/`.cpp`/`.py` 文件。编译在沙箱中进行，默认只允许访问 `/workspace`、只读的 `/opt/fogsim` SDK、系统工具链和临时 `/tmp`，不暴露 `/data` 与会话 socket；`FOGSIM_SANDBOX` 可切换 `auto` / `nsjail` / `bwrap` / `local`（local 仅开发/测试）。

## 开发者参考

常用路由：

- 登录与页面：`GET/POST /login`、`POST /logout`、`GET /`、`GET /s/<sid>`。
- 会话控制：`POST /sessions/new`、`/s/<sid>/pause|resume|reset|stop`、`/sessions/<sid>/delete`、`/s/<sid>/delete`、`POST /sessions/clear-finished`。
- 代码与编译：`POST /s/<sid>/upload`（multipart 字段 `file`）、`POST /s/<sid>/compile`、`POST /s/<sid>/run`；上传会完全覆盖 `workspace/` 并自动编译，但不自动运行；用户点击 Run 后启动编译好的程序。编译/运行与仿真器独立，不会自动停止或 Reset 仿真；日志在 `compile.log`、`controller.log`，汇总终端文本在 `shell.log`。
- Shell/运行状态：`GET /s/<sid>/shell`、`GET /s/<sid>/run.json`、`GET /s/<sid>/logs/controller.log`；支持登录态或 `Authorization: Bearer $FOGSIM_API_KEY`。`/s/<sid>/shell` 与 `/api/v1/headless/runs/<job_id>/shell` 返回同一份 shell 文本。
- Agent headless 任务：`POST /api/v1/headless/runs`（multipart：`world`、`vehicle`、可选 `envconfig`/`mode`/`timeout_s`、`file`）、`GET /api/v1/headless/runs/<job_id>`、`/result`、`/shell`、`/logs`、`/logs/<name>`。完整示例见 [docs/HEADLESS_AGENT.md](../docs/HEADLESS_AGENT.md)。
- 录像：`POST /s/<sid>/recordings/start|stop`、`GET /s/<sid>/recordings`、`GET /s/<sid>/recordings/<name>.mp4`；一次录制同时生成 `free` / `cam` / `algo` 三个视图文件，会话页提供 Start/Stop Recording 按钮和分视图下载链接。
- 视图与数据：`/s/<sid>/cam.mjpg`、`free.mjpg`、`user.mjpg`、`user/state`、`/s/<sid>/view`、`/s/<sid>/session.json`、`/s/<sid>/logs/<name>`。日志白名单为 `worker.log`、`webots.log`、`events.log`、`compile.log`。
- 配置管理：`/worlds/upload`、`/worlds/generate`、`/worlds/{name}/background`、`/worlds/{name}/delete`；`/worlds/{name}/route`、`/worlds/{name}/route.json`、`/worlds/{name}/route.png`、`/worlds/{name}/route.h`；`/vehicles/upload`、`/vehicles/generate`、`/vehicles/{name}/delete`；`/envconfigs/create`、`/envconfigs/upload`、`/envconfigs/{name}/delete`。

相关环境变量：`FOGSIM_PASSWORD`、`MAX_SESSIONS`、`FOGSIM_START_TIMEOUT`、`FOGSIM_MJPEG_QUALITY`、`FOGSIM_ALGO_TIMEOUT_MS`、`FOGSIM_PUBLIC_HOST`、`FOGSIM_SEED_SAMPLES`；外部 TCP API 为 `FOGSIM_TCP_API`（默认 `1`，设为 `0` 关闭）、`FOGSIM_API_HOST`（默认 `0.0.0.0`）、`FOGSIM_API_PORT`（默认 `31000`）；编译相关为 `FOGSIM_SDK_DIR`（默认 `/opt/fogsim`）、`FOGSIM_SANDBOX`（默认 `auto`）、`FOGSIM_COMPILE_TIMEOUT`（默认 30s）、`FOGSIM_COMPILE_LOG_BYTES`（默认 512 KiB）、`FOGSIM_MAX_UPLOAD_BYTES`、`FOGSIM_MAX_EXTRACTED_BYTES`、`FOGSIM_MAX_WORKSPACE_FILES`；运行/任务相关为 `FOGSIM_RUN_TIMEOUT`、`FOGSIM_RUN_MEMORY_MB`、`FOGSIM_API_KEY`、`FOGSIM_MAX_HEADLESS_JOBS`、`FOGSIM_JOB_TTL`、`FOGSIM_HEADLESS_RATE_LIMIT`；录像相关为 `FOGSIM_RECORDING_FPS`、`FOGSIM_RECORDING_MAX_DURATION`、`FOGSIM_RECORDING_MAX_BYTES`；安全相关为 `FOGSIM_COOKIE_SECURE`、`FOGSIM_LOGIN_RATE_LIMIT`、`FOGSIM_LOGIN_RATE_WINDOW`。

数据都放在 `FOGSIM_DATA_DIR`（默认 `/data`）下：`worlds/<name>/`、`vehicles/<name>.json`、`envconfigs/<name>.json`、`sessions/<sid>/` 和 `fogsim.db`。上传和生成会先写临时目录，校验通过后再原子替换。

页面里的生成与上传面板都是默认收起的 `<details class="collapsible">`，提交出错时会自动展开对应面板。风格和折叠按钮样式在 `static/style.css`，Envconfig 编辑器逻辑在 `static/envconfig.js`，World 画布编辑器在 `static/worldgen.js`。

协议消息表和客户端用法见 [../user/README.md](../user/README.md)，配置字段与校验规则见 [../worker/README.md](../worker/README.md)。
