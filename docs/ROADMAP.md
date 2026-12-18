# FogSim 项目规划与实施路线

本文记录 FogSim 下一阶段的目标、已定方案、组件选型和分阶段任务。开发阶段不保留旧接口兼容性，方案可以直接按当前目标收敛。

## 1. 目标与边界

FogSim 是一个基于 Webots 的智能车仿真平台。下一阶段把使用方式从“用户在自己的电脑上通过公网连接 31000 控制仿真器”调整为：

```text
用户浏览器
  -> 上传代码到服务器
  -> 服务器在本地沙箱中编译
  -> 服务器本机启动用户程序
  -> 用户程序自动连接当前 session 的仿真器
  -> 用户通过网页查看画面、状态、日志和录像
```

核心目标：

- 公网只承载网页、上传、日志/录像下载和 MJPEG 观看，不承载实时控制环路；
- 控制环路完全留在服务器本机，消除公网 RTT、抖动和带宽对控制的影响；
- 用户上传已有代码库，平台只保证 `c_api` / `py_api` 调用兼容；
- 仿真在用户进入 session 后自动启动；
- 上传代码后自动编译，编译成功后自动运行；
- 编译错误或程序崩溃时杀死程序并停止仿真，但保留只读终端提示；
- 退出 session 时清理全部会话数据；
- 服务对公网开放，但只允许可信用户进入；
- 提供 agent headless HTTP 运行模式：本地什么都不用装，只通过 HTTP 上传代码并拿回仿真数据。

## 2. 已定决策

| 主题 | 决策 |
| --- | --- |
| 用户规模 | 只有少数可信用户，不做独立账号注册和管理员后台 |
| 认证 | 单一强密码登录 + HTTPS + 登录限流 + 全路由鉴权 |
| 外部接口 | 保留并恢复原二进制 TCP API（默认容器 31000，compose 映射 31000），供 MCU / 龙芯 2K0300 等外部板卡远程接入仿真器；使用每会话随机 `api_token` 鉴权，`FOGSIM_TCP_API=0` 可关闭；会话内部仍使用 Unix socket |
| 会话标识 | 自动生成 `sid`，页面使用 `/s/<sid>`，不再有用户填写的 token |
| 会话连接 | 每个 session 一个 Unix socket，程序/终端通过环境变量自动连接；外部板卡可通过 TCP 31000 + 每会话 Token 连接同一会话 |
| 仿真启动 | 进入 session 自动启动，不需要手动点 Start |
| 代码上传 | 每次上传完全覆盖 workspace，不保留历史版本，历史由用户自己管理 |
| 重新上传 | 允许，在同一 session 内覆盖代码并重新编译运行 |
| 编译失败 | 杀死编译进程，停止仿真，保留只读终端和编译日志，可重新上传 |
| 程序崩溃/超时 | 杀死程序进程组，停止仿真，保留只读终端和运行日志，可重新上传 |
| 程序正常退出 | 结束本次运行，停止仿真，保留只读终端和日志 |
| Shell | 浏览器只读终端，不允许输入命令或手动执行程序；刷新后新开 shell |
| 退出会话 | 清理仿真、代码、构建产物、日志、录像、socket、共享内存和数据库记录 |
| C/C++ | 只提供标准库 + 平台 SDK；第三方库由用户随代码自行解决 |
| Python | 预装固定包集合，运行时不联网安装 |
| 编译沙箱 | nsjail；编译和运行都隔离 |
| 浏览器终端 | ttyd（只读模式） |
| 录像 | FFmpeg 服务端录制，退出会话时清除 |
| 工具链 | GCC/G++ 13、Make、CMake、Ninja、Python 3.12 |
| 硬件 | 22GB DDR5 + AMD AI 7 H350，优先硬件渲染，初始 `MAX_SESSIONS=2` |
| 仿真模式 | 默认 `WEBOTS_MODE=realtime`；headless/参数迭代可用 `WEBOTS_MODE=fast` |
| Agent headless API | 新增纯 HTTP 的 headless 运行接口：上传源码/压缩包 -> 服务器编译并 headless 快速运行 -> agent 通过 HTTP 读取 shell/日志内容；不新增 SDK 接口，用户程序用 `printf` / `print` 自行决定输出数据 |
| 外部连接 | 不保留 |

## 3. 总体架构

```text
浏览器
  | HTTPS + 登录态
  v
portal (FastAPI)
  |-- 会话管理 / SQLite / workspace
  |-- 只读终端代理 (/s/<sid>/shell/)
  |-- MJPEG / 日志 / 录像下载
  |-- 构建任务编排
  |-- GatewayServer（每 session 一个 Unix socket）
  |
  |-- /dev/shm/fogsim/<sid>/state.bin  <--> worker / Webots / car_bridge
  |-- /dev/shm/fogsim/<sid>/api.sock   <--> 用户程序
  |
  |-- nsjail 编译沙箱 -> compile.log -> 编译产物
  |-- nsjail 运行沙箱 -> controller.log -> 自动连接 api.sock
  |-- ttyd（只读，session 级，不随仿真停止而退出）
  |-- FFmpeg（录像）
```

进程归属：

- `portal`：HTTP 服务、会话管理、GatewayServer、编译/运行编排；
- `worker`：一个 session 一个仿真 worker，管理 Webots、Xvfb、后处理和 `state.bin`；
- `ttyd`：session 级独立只读终端，simulation worker 停止时不能被一起杀掉；
- `nsjail`：编译任务和用户程序各自独立进程组；
- 所有子进程在退出 session 时统一清理。

## 4. 会话与连接

### 4.1 会话标识

- 创建 session 时自动生成 `sid`；
- 页面和内部接口统一使用 `sid`；
- 去掉 `token` 字段、token 输入、token 校验和 token 唯一索引；
- 数据库可以按开发阶段直接重建，不保留旧数据。

### 4.2 会话内部自动连接

每个 session 的 Unix socket：

```text
<FOGSIM_SHM_DIR>/<sid>/api.sock
```

默认 `<FOGSIM_SHM_DIR>` 是 `/dev/shm/fogsim`，即：

```text
/dev/shm/fogsim/<sid>/api.sock
```

自动注入环境变量：

```text
FOGSIM_SESSION=<sid>
FOGSIM_API_SOCK=/dev/shm/fogsim/<sid>/api.sock
```

`sim_api` 优先使用 `FOGSIM_API_SOCK` 连接 Unix socket，同时保留外部 TCP 接入：`socket_path` 可传 `tcp://host:31000`，`session` 传会话 `Token`；或使用 `FOGSIM_API_HOST` / `FOGSIM_API_PORT` / `FOGSIM_SESSION`（`FOGSIM_API_TOKEN` 同样可作为 Token）。协议仍使用现有帧格式；Unix socket HELLO 的会话标记仅用于一致性检查，TCP HELLO 的标记作为每会话秘密 Token 鉴权，不作为 `c_api` / `py_api` 的新增字段或函数。

socket 生命周期：

- 跟随 session 存在，不跟随 Webots worker；
- 仿真停止但 session 仍存在时，socket 可以保留并返回未就绪；
- 退出 session 时关闭 listener、删除 socket 文件和目录。

### 4.3 安全暴露

- 公网只暴露 portal 的 HTTPS；
- compose 映射 31000 作为外部板卡 TCP API，必须使用每会话 Token 鉴权并限制在可信网络/防火墙后；不需要时可移除映射并设置 `FOGSIM_TCP_API=0`；
- 不映射 ttyd 端口；
- 不暴露 Unix socket；
- 不暴露 nsjail 进程；
- 所有页面、WebSocket、上传、日志、录像接口都必须通过登录鉴权。

## 5. 编译系统

### 5.1 组件

采用以下开源组件和工具：

| 组件 | 许可证 | 用途 |
| --- | --- | --- |
| nsjail | Apache-2.0 | 编译和运行沙箱：namespaces、cgroups、rlimit、seccomp、bind mount |
| GCC / G++ 13 | GPL（工具链） | C/C++ 编译器 |
| Make / CMake / Ninja | 各自开源许可证 | 构建工具 |
| Python 3.12 | PSF | 固定预装包环境 |
| ttyd | MIT | 只读浏览器终端 |
| FFmpeg | LGPL/GPL（按发行版构建） | 服务端录像 |
| 标准库 zip/tar | Python 标准库 | 上传压缩包处理 |

不采用：

- Judge0、Piston：面向一次性 stdin/stdout 判题，不返回编译产物，不适合长时交互仿真和会话 socket；
- Compiler Explorer：面向编译结果探索，不是通用构建服务；
- 自研沙箱/PTY/视频编码器。

### 5.2 工具链与依赖边界

- C/C++：
  - 只提供标准 C/C++ 库；
  - 平台提供 `c_api` / `sim_api` 头文件和预编译库，不属于第三方库；
  - 不预装 OpenCV、Eigen、Boost 等第三方库；
  - 用户已有代码依赖的第三方库由用户随源码上传或自行静态链接；
  - 默认 C11 / C++17，可通过构建配置调整。
- Python：
  - 固定预装包，初步为 `numpy`、`opencv-python-headless`、`scipy`、`Pillow`、`PyYAML`；
  - 运行和编译阶段都不执行 `pip install`，不访问网络；
  - 不执行任意 `setup.py`，入口由构建配置或默认规则确定；
  - 第三方 Python 依赖不在平台保证范围内。

### 5.3 平台 SDK

镜像内预编译好 SDK，用户工程不需要重复编译 SDK 源码：

```text
/opt/fogsim/include/c_api.h
/opt/fogsim/include/sim_api.h
/opt/fogsim/lib/libfogsim_c_api.a
/opt/fogsim/lib/libsim_api.a
/opt/fogsim/lib/libsim_api.so
```

C/C++ 工程通过 `C_API_BACKEND_SIM` 和 include/lib 路径链接；Python 工程通过 `PYTHONPATH` 和 `SIM_API_LIB` 使用 `py_api`。

### 5.4 构建契约

- 上传单个源码文件或压缩包到 session workspace；
- 支持以下方式，优先级从高到低：
  1. `fogsim.json` manifest 指定的构建/运行命令；
  2. `build.sh` / `run.sh`；
  3. 自动识别 `CMakeLists.txt`（CMake + Ninja）或 `Makefile`；
  4. 单文件 C/C++ 自动用固定命令编译，Python 直接作为入口运行。
- manifest 至少包含语言、构建命令、运行命令，示例：

```json
{
  "language": "cpp",
  "build": [
    "cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release",
    "cmake --build build -j2"
  ],
  "run": "./build/car"
}
```

- 平台在编译命令中提供 SDK include/lib 环境，不要求用户修改自己的 API 调用；
- 构建在 nsjail 中执行：
  - 只读挂载工具链、SDK；
  - workspace/build 目录可写；
  - `/tmp` 使用 tmpfs；
  - 不挂载 `/data`，不暴露 portal 环境变量；
  - 禁用网络；
  - 限制 CPU、内存、进程数、文件大小和墙钟时间；
- 构建日志合并 stdout/stderr 写入 `compile.log`，去掉 ANSI 颜色并限制大小；
- 构建失败不启动仿真。

### 5.5 运行沙箱

用户程序在独立 nsjail 中运行：

- 只读挂载编译产物、workspace 必要数据、Python 预装环境和 SDK；
- **只挂载当前会话的 `api.sock`**，不挂载 `state.bin`，避免用户程序直接读写共享内存；
- 注入 `FOGSIM_SESSION`、`FOGSIM_API_SOCK`；
- `/tmp` 可写，其余尽量只读；
- 独立进程组，限制 CPU、内存、进程数和运行时间；
- stdout/stderr 写入 `controller.log`；
- Stop、崩溃或退出 session 时杀整个进程组。

### 5.6 资源与超时策略

针对 22GB DDR5 + AMD AI 7 H350：

- 使用 `compose.gpu.yaml` 映射 `/dev/dri`；
- `FOGSIM_RENDERER=auto`，优先 AMD iGPU 硬件渲染，失败回退软件渲染；
- `WEBOTS_MODE=realtime`；
- 初始 `MAX_SESSIONS=2`，实测后调整；
- 编译并发限制 1–2；
- 建议默认超时：
  - 仿真启动：90s；
  - 编译：30s；
  - 单次程序运行：120s；
- 编译成功后自动启动仿真和程序，避免用户手动等待；
- 编译失败直接返回，不启动 Webots；
- 重新上传时先停止旧程序/仿真，编译成功后自动重启。

## 6. 会话生命周期与错误处理

```text
创建 session / 进入 session
  -> 自动启动仿真 worker（无需手动 Start）
  -> 启动只读 ttyd 终端
  -> 等待用户上传代码

上传代码
  -> 停止当前程序与仿真
  -> 原子替换 workspace（完全覆盖，不保留历史）
  -> nsjail 编译
     -> 失败：写 compile.log，保持仿真停止，只读终端保留提示
     -> 成功：启动仿真，等待就绪，自动运行程序

程序运行中
  -> 连接 api.sock 自动控制小车
  -> 正常退出：归零控制，停止仿真，保留只读终端与日志
  -> 崩溃/信号/超时：杀程序进程组，停止仿真，保留只读终端与日志

退出 session
  -> 停止程序、编译、仿真、ttyd、录像
  -> 删除 workspace、产物、日志、录像、socket、state.bin、数据库记录
```

规则：

- 刷新页面：只重新建立只读终端连接，不清理 session，不影响正在运行的仿真；
- 刷新或重连后新开 shell，不保留旧终端状态；
- 只读 Shell 不允许键盘输入，不能手动编译或运行程序；
- 只读终端显示服务端推送的提示、编译日志、运行状态和错误信息；
- 同一 session 同时只允许一个受控用户程序连接；
- 退出 session 需要显式按钮；浏览器直接关闭页面无法可靠区分刷新与离开，可辅以心跳超时清理。

## 6.5 Agent headless HTTP 运行模式

目标：agent / 用户在本地没有任何 Webots、编译器、SDK、Unix socket 或共享内存，只需要一个 HTTP 客户端（curl、Python requests、agent 的工具调用）即可自动上传代码，并直接读取服务器上的 shell 内容拿到仿真过程和结果。

不新增仿真 SDK 接口、不新增遥测协议、不向沙箱暴露 `state.bin`。人类用户看到的是只读 shell（编译日志、程序 stdout/stderr、服务端提示），agent 通过 HTTP 读取同一份 shell/日志文本。用户程序需要什么数据，就自己用 `printf` / `print` 输出，例如每帧打印一行 JSON。

```text
本地 agent（只有 HTTP 客户端）
  -> POST /api/v1/headless/runs (multipart 源码/压缩包 + manifest + world/vehicle/env)
  -> 服务器：安全解压 -> nsjail 编译 -> headless Webots 会话 -> nsjail 运行用户程序
  -> 编译输出、程序 stdout/stderr、运行提示写入 session shell/日志
  -> 返回 job_id；轮询或等待完成
  -> GET /api/v1/headless/runs/{job_id}/result   状态、退出码、仿真摘要
  -> GET /api/v1/headless/runs/{job_id}/shell    当前/最终的 shell 文本（与人类看到的一致）
  -> GET /api/v1/headless/runs/{job_id}/logs     compile.log / controller.log 等原始日志
  -> 可选：GET /api/v1/headless/runs/{job_id}/frames  复用会话视图的帧数据
```

约定：

- 认证：可信用户使用 HTTPS + API key（`Authorization: Bearer <key>`）或登录态；API key 从服务端环境变量读取，不写入 URL；
- 前置能力：依赖阶段 2/3 的 workspace 上传、manifest、nsjail 编译/运行和 session 自动启动；
- 运行模式：默认使用 Webots `--batch` + Xvfb 的 headless 会话，不启用浏览器；批量参数迭代允许 `WEBOTS_MODE=fast`；
- 用户代码仍通过当前会话的 `api.sock` 自动连接，使用现有 `c_api` / `py_api`，不扩展最外层 API；
- shell 内容兼容人类界面和 agent：
  - 人类通过只读 ttyd 查看同一 session 终端；
  - agent 通过 HTTP 拉取文本快照或增量（也可用 SSE），不需要浏览器和 WebSocket 客户端；
  - 编译日志、程序输出、服务端状态提示都在同一可读取的文本流中；
- 数据由用户程序自行输出：
  - C/C++ 使用 `printf` + `fflush(stdout)`（运行环境可设 `stdbuf -oL`）；
  - Python 使用 `print(..., flush=True)`，运行环境设置 `PYTHONUNBUFFERED=1`；
  - 服务端只负责捕获并暴露 shell/日志，不解释用户输出格式；
- 默认结果：
  - `status`：`ok` / `compile_error` / `runtime_error` / `timeout`；
  - `result` JSON 包含元数据、编译/运行摘要、退出码和日志/ shell 下载地址；
  - 用户自定义数据通过 shell 文本返回，不做单独遥测文件；
- 快速性：
  - 源码上传、编译、Webots 启动、运行和返回数据的总延迟需要记录；
  - 初期每个 job 使用独立 headless 会话，保留后续复用/warm worker 的优化空间；
  - 编译失败或程序崩溃快速返回错误和日志，不等待完整超时；
  - 用户可通过请求参数指定最大运行时间、最大帧数、是否返回画面和相机配置；
- 结果保留：
  - job 目录保留有限时间（例如 1 小时或固定数量），供 agent 拉取；
  - 过期后清理 workspace、产物、shell/日志、临时会话和可选帧数据。

## 7. Shell 与页面

- Session 页面将只读终端与 Algo View / 回传并排放置；
- 终端使用 ttyd，运行在只读模式（不启用 `-W`），每个 session 一个 ttyd，或由服务端向只读终端注入日志；
- FastAPI 提供：
  - `/s/<sid>/shell/` 的 HTTP/WebSocket 反向代理；
  - 登录态校验；
  - 终端刷新即新开；
- 终端工作目录为 session workspace；
- 终端注入 `FOGSIM_SESSION` / `FOGSIM_API_SOCK` / SDK 环境；
- 终端不随仿真停止而退出，退出 session 时统一清理；
- 不做 tmux 持久化，不保留历史终端。

## 8. 日志

- 区分：
  - `compile.log`：编译输出；
  - `controller.log`：用户程序 stdout/stderr；
  - `worker.log` / `webots.log` / `events.log`：仿真器日志；
- 捕获要求：
  - stdout/stderr 并发持续读取，避免管道装满阻塞用户程序；
  - Python 使用 `-u` / `PYTHONUNBUFFERED=1`；
  - C/C++ 管道缓冲问题通过 `stdbuf` 或只读 PTY 方案处理；
  - 日志按纯文本转义展示，不能作为 HTML 注入；
  - 限制单文件大小，超出后截断并保留尾部；
  - 记录每次运行开始、结束、退出码和信号；
  - 退出 session 时全部删除。

## 9. 录像

- 服务端使用 FFmpeg 从共享内存帧录制；
- 首期默认录 Camera View；
- 输出到 `data/sessions/<sid>/recordings/`；
- 页面提供开始/停止录制和下载；
- 录制不阻塞控制循环，队列满丢帧；
- 限制分辨率、帧率、时长、文件大小和并发录制数；
- 程序崩溃、仿真停止或退出 session 时结束录制；
- 退出 session 时录像随会话数据一起清理，下载需在退出前完成。

## 10. 认证与公网安全

- 目标用户是少数可信用户，不做独立账号注册和管理员后台；
- 方案：单一强密码登录；
- 必须满足：
  - `FOGSIM_PASSWORD` 使用高强度随机密码；
  - 公网入口使用 HTTPS 反向代理；
  - 登录接口限流，防止暴力尝试；
  - 所有页面、API、WebSocket、文件下载、Shell 代理统一鉴权；
  - session cookie 设置 `HttpOnly`、`SameSite`，HTTPS 下设置 `Secure`；
  - 31000 外部 TCP API 默认按需开放给受控板卡网络，不外露无鉴权端口；ttyd、nsjail、Unix socket 不直接暴露；
  - 不挂载 `/data` 到沙箱，不泄漏 portal 环境变量。
- 如果以后需要区分用户，再加配置文件静态用户列表，不引入注册/管理后台。

## 11. 组件选型结论

保留：

- nsjail：编译/运行沙箱；
- GCC/G++/Make/CMake/Ninja：工具链和构建；
- ttyd：只读浏览器终端；
- FFmpeg：录像；
- xterm.js（ttyd 内置）：终端前端；
- Python 标准库 zip/tar + FastAPI UploadFile：上传处理；
- Python subprocess/asyncio：进程和日志管理，不引入大框架。

不采用：

- Judge0、Piston：一次性判题模型，不适合长时交互和产物/连接需求；
- Compiler Explorer：编译探索工具，不是通用构建服务；
- 自研 namespaces/chroot/沙箱；
- 自研终端 PTY/WebSocket 前端；
- 自研视频编码器；
- 自建账号系统和管理员后台。

## 12. 分阶段实施清单

### 阶段 0：规划文档（本文件）

- [x] 固化目标、已定决策、运行策略、组件选型；
- [x] 在 README 中增加规划文档入口。

### 阶段 1：会话标识与内部连接

- [x] 去掉用户 token 输入、数据库 token 字段/索引和相关校验；
- [x] 页面和接口统一使用自动生成的 `sid`；
- [x] 每 session 建立 Unix socket `/dev/shm/fogsim/<sid>/api.sock`；
- [x] GatewayServer 改为 UDS 监听，按 session 管理连接和清理；
- [x] `sim_api` 支持 Unix socket，优先读取 `FOGSIM_API_SOCK`；
- [x] `c_api` / `py_api` 自动使用环境变量，不再需要 host/port/token；
- [x] 移除宿主机 31000 映射、`FOGSIM_API_PORT` 和 frp 配置；
- [x] 更新示例、文档和测试。

### 阶段 2：编译系统

- [x] Dockerfile 增加 GCC/G++ 工具链、CMake、Ninja、nsjail 等；
- [x] 验证 nsjail 在当前容器权限下可用；
- [x] 预编译 SDK 库和头文件到镜像固定路径；
- [x] 增加 workspace 上传、安全解压、完全覆盖逻辑；
- [x] 实现构建配置/manifest 和构建命令识别；
- [x] 实现 nsjail 编译沙箱、超时、资源限制；
- [x] 捕获并展示 `compile.log`；
- [x] 确定 Python 预装包和固定环境。

### 阶段 3：自动运行与错误处理

- [x] 进入 session 自动启动仿真；
- [x] 上传成功后自动编译，用户手动点击 Run 运行（编译/运行与仿真器独立，不自动 Reset/Stop 仿真）；
- [x] 运行沙箱只挂载 `api.sock`；
- [x] 编译错误、程序崩溃、超时后的清理状态机（停止程序/仿真并保留日志与只读 shell，状态回到 idle 可重新上传）；
- [x] 停止仿真但保留只读终端/日志；
- [x] 重新上传覆盖 workspace 并自动重新编译/重启；
- [x] 进程组、孤儿进程和退出 session 全量清理；
- [x] `controller.log` 捕获和展示。

### 阶段 3.5：Agent headless HTTP API

- [x] 设计并实现 `/api/v1/headless/runs` 提交、状态查询和结果/shell/日志下载接口；
- [x] API key 认证（Bearer token）与速率/并发限制；
- [x] 复用阶段 2/3 的编译沙箱和运行沙箱；
- [x] headless 会话自动启动（无浏览器），支持 `mode=fast` / `WEBOTS_MODE=fast`；
- [x] 将 session shell（编译日志、用户 stdout/stderr、服务端提示）通过 HTTP 暴露给 agent；
- [x] 快速失败：编译错误/程序崩溃立即返回 shell/日志；
- [x] job 结果 TTL 和磁盘清理；
- [x] 提供 curl/Python 最小示例，并验证本地无依赖 agent 流程（`examples/headless_agent.py`；已在真实 Webots + nsjail 容器验证用户程序连接 api.sock 并通过 HTTP 读取 shell）。

### 阶段 3.6：外部板卡远程接入

- [x] 保留面向龙芯 2K0300 等外部板卡的远程仿真接入能力：板卡侧运行 C 程序读取相机/IMU、下发控制，用于能效测试；
- [x] 不改变 `c_api` / `py_api` 最外层接口，在 `sim_api` 内部恢复二进制 TCP transport；
- [x] 默认通过 compose 启用 TCP 31000，使用每会话随机 `api_token` 鉴权，支持 `FOGSIM_TCP_API=0` 关闭；后续再补限流和访问日志；
- [ ] 提供板卡侧最小接入示例并验证端到端时延与可测性。

### 阶段 4：只读 Shell 与会话页面

- [x] 输出型只读 shell：`shell.log` 记录编译日志、程序 stdout/stderr 和服务端提示；
- [x] FastAPI `GET /s/<sid>/shell` HTTP 文本接口（登录态或 Bearer API key）；
- [x] 会话页 2×2 等大窗口布局（Free View / Camera View / 只读 Shell / 下位机回传）与只读 Shell 自动刷新；
- [x] 刷新重连读取最新文本，不做持久化/不接受键盘输入；
- [ ] ttyd/PTY 接入（当前输出型 shell 已满足只读与 agent 读取需求，列为可选）。

### 阶段 5：录像

- [x] Dockerfile 增加 FFmpeg；
- [x] 一次录制同时捕获三个窗口（Free View / Camera View / 下位机回传），用户选择下载哪个；
- [x] 录像开始/停止、页面分视图下载、JSON 列表、帧率/时长/大小限制；
- [x] 停止/失败/退出 session 时结束录像，删除 session 时清理录像。

### 阶段 6：公网安全、测试与部署

- [x] 提供 Caddy 反向代理示例（`docker/Caddyfile.example`）与 HTTPS 部署说明；生产域名/证书与防火墙策略由部署者配置；
- [x] 登录失败限流（`FOGSIM_LOGIN_RATE_LIMIT` / 窗口 300s）与 `SameSite=Lax` / `HttpOnly` / `FOGSIM_COOKIE_SECURE` Cookie 选项；
- [x] 更新现有测试并增加 UDS/编译/运行/录像/日志/清理/headless 测试；
- [ ] 在目标机器上验证 H350 硬件渲染和并发会话（当前开发机已用 Intel 核显 renderD128 实测 hardware 渲染和 8.3s 跑圈 demo；H350 目标机待测）；
- [x] 更新各模块 README 和运行文档。

## 13. 待确认与风险

- nsjail 在 Docker 容器内需要 `seccomp:unconfined` 才能创建用户命名空间；容器内挂载 procfs 会被拒绝，编译沙箱已改为 `--disable_proc` + tmpfs `/proc`，并以 bubblewrap 作为自动回退（已在 Ubuntu 24.04 容器验证）；
- AMD AI 7 H350 的 iGPU 在 Webots/VirtualGL 下的实际渲染稳定性和并发数需要实测；
- 浏览器关闭页面与刷新无法可靠区分，退出清理需要显式退出按钮，必要时加空闲超时；
- 只读终端的显示内容（提示符、编译日志、运行日志如何注入）需要在实现时确定接口；
- C/C++ 用户代码只使用标准库的边界需要写入用户文档并在编译错误中提示；
- 录像的默认分辨率、帧率、编码格式和并发策略需要在实现时结合 H350 性能确定；
- 公网 HTTPS 终端/反向代理组件（Caddy 或 Nginx）和登录限流的具体实现需要落地；
- headless job 的 Webots 启动开销、`fast` 模式实际加速比、帧返回大小和结果 TTL 需要实测后定默认值；
- agent API 的鉴权建议使用独立 API key（不暴露登录密码），并限制单次 job 的最大源码大小、运行时间、输出日志和帧数量。

