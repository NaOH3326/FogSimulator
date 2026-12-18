# docker/ — 镜像与部署

这个目录包含 Webots 环境的 Dockerfile、入口脚本、SDK 预编译脚本、控制器编译脚本和离线资源缓存。镜像内同时提供 GCC/G++、Make、CMake、Ninja、nsjail、bubblewrap 和 FFmpeg；用户 SDK 预编译到 `/opt/fogsim/{include,lib,python}`。

## 启动

```bash
docker compose up -d --build
# 核显硬件渲染
docker compose -f compose.yaml -f compose.gpu.yaml up -d --build
# 强制软件渲染
FOGSIM_RENDERER=software docker compose up -d
# 修改宿主机端口
FOGSIM_WEB_PORT=18000 docker compose up -d
```

容器里的网页服务监听 8000；会话内部程序使用每个会话一个 Unix socket `/dev/shm/fogsim/<sid>/api.sock`，同时恢复外部 TCP API 监听 31000（compose 映射 `${FOGSIM_API_HOST_PORT:-31000}:31000`）。外部板卡用会话页显示的 `API` 地址和 `Token` 连接；`FOGSIM_TCP_API=0` 可以关闭 TCP，只保留内部 Unix socket。compose 给 `/dev/shm` 分配了 4 GB，单个会话的共享内存大约占 24 MB。

入口脚本会先把 `data/`、`/home/fogsim`、`/tmp/fogsim` 的属主改成 `FOGSIM_UID:FOGSIM_GID`，然后降权运行服务。如果宿主机用户不是 1000，可以用：

```bash
UID=$(id -u) GID=$(id -g) docker compose up -d
```

## 环境变量

| 变量 | 用途 | 默认值 |
| --- | --- | --- |
| `FOGSIM_PASSWORD` | 网页登录密码 | `team-password` |
| `FOGSIM_WEB_PORT` | 宿主机映射到容器 8000 的端口 | `8000` |
| `FOGSIM_PUBLIC_HOST` | 会话信息里展示的主机名 | 空 |
| `WEBOTS_MODE` | `realtime` 或 `fast` | `realtime` |
| `MAX_SESSIONS` | 同时运行的会话上限，0 表示不限 | `0` |
| `FOGSIM_START_TIMEOUT` | 会话启动超时，单位秒 | `120` |
| `FOGSIM_UID` / `FOGSIM_GID` | 容器运行身份和 `data/` 属主 | `1000` |
| `FOGSIM_RENDERER` | `auto`、`hardware` 或 `software` | `auto` |
| `FOGSIM_MJPEG_QUALITY` | 网页 MJPEG 质量 | `88` |
| `FOGSIM_ALGO_TIMEOUT_MS` | Algo View 多久没有新帧显示 NO SIGNAL | `1000` |
| `FOGSIM_SEED_SAMPLES` | 启动时补全内置样例，设为 0 可关闭 | `1` |
| `FOGSIM_TCP_API` | 是否启用外部 TCP API，`0` 关闭 | `1` |
| `FOGSIM_API_HOST` | 外部 TCP API 监听地址 | `0.0.0.0` |
| `FOGSIM_API_PORT` | 容器内外部 TCP API 端口 | `31000` |
| `FOGSIM_API_HOST_PORT` | 宿主机映射到 31000 的端口 | `31000` |
| `FOGSIM_API_KEY` | agent headless API / shell 的 Bearer key；空则仅网页登录态可用 | 空 |
| `FOGSIM_RUN_TIMEOUT` | 用户程序运行超时（秒） | `120` |
| `FOGSIM_RUN_MEMORY_MB` | 用户程序虚拟内存上限（OpenCV 等库需要较大地址空间） | `8192` |
| `FOGSIM_HARDWARE_START_TIMEOUT` | 硬件渲染无画面时自动回退软件渲染的等待秒数 | `5` |
| `FOGSIM_KEEP_NVIDIA_DRI` | 设为 `1` 时保留 NVIDIA DRM 节点（需自备 NVIDIA 用户态驱动） | `0` |
| `FOGSIM_MAX_HEADLESS_JOBS` | 同时运行的 headless 任务上限 | `2` |
| `FOGSIM_JOB_TTL` | headless 任务结果保留时间（秒） | `3600` |
| `FOGSIM_HEADLESS_RATE_LIMIT` | 每身份每分钟提交任务上限 | `60` |
| `FOGSIM_RECORDING_FPS` | Camera View 录像帧率 | `15` |
| `FOGSIM_RECORDING_MAX_DURATION` | 单次录像最长秒数 | `120` |
| `FOGSIM_RECORDING_MAX_BYTES` | 单个录像文件大小上限 | `209715200` |
| `FOGSIM_COOKIE_SECURE` | HTTPS 反向代理后设为 `1`，Cookie 仅走 HTTPS | `0` |
| `FOGSIM_LOGIN_RATE_LIMIT` | 单 IP 登录失败次数上限（窗口 300 秒） | `10` |
| `FOGSIM_SDK_DIR` | 预编译 SDK 的安装前缀 | `/opt/fogsim` |
| `FOGSIM_SANDBOX` | 编译沙箱后端：`auto`、`nsjail`、`bwrap` 或 `local`（仅开发/测试） | `auto` |
| `FOGSIM_COMPILE_TIMEOUT` | 编译墙钟超时（秒） | `30` |
| `FOGSIM_COMPILE_LOG_BYTES` | `compile.log` 最大保留字节数 | `524288` |
| `FOGSIM_MAX_UPLOAD_BYTES` / `FOGSIM_MAX_EXTRACTED_BYTES` | 上传压缩包与解压后大小上限 | `50MiB` / `200MiB` |
| `FOGSIM_MAX_WORKSPACE_FILES` | workspace 最大文件数量 | `2000` |

## 编译沙箱

`docker/build_sdk.sh` 在镜像构建时把 `c_api.h`、`sim_api.h`、C API 头文件和 `libfogsim_c_api.a`、`libsim_api.{a,so}` 安装到 `/opt/fogsim`，并复制 Python `py_api` 包装层。用户源码上传后写入 `data/sessions/<sid>/workspace/`，编译时挂载到沙箱的 `/workspace`，SDK 以只读方式挂载到 `/opt/fogsim`，不会挂载 `/data` 或会话 `api.sock`/`state.bin`。运行用户程序时 `/workspace` 改为只读，且只把当前会话的 `api.sock` 挂载到沙箱内 `/run/fogsim/api.sock`；`/data`、`/dev/shm`、`state.bin` 均不可见。

Docker 默认 seccomp 会阻止 `unshare()`，因此 `compose.yaml` 为服务设置了 `seccomp:unconfined`，让 nsjail/bubblewrap 能在用户命名空间中运行；公网只暴露 portal 的 HTTPS，不暴露沙箱端口或进程。`FOGSIM_SANDBOX=auto` 会依次探测 nsjail 和 bubblewrap；如果目标内核不允许命名空间，可以临时改为 `local` 仅做开发调试，不要用于公网。容器入口降权到 `FOGSIM_UID:FOGSIM_GID` 后运行，确保沙箱内编译产物与宿主 `data/` 权限一致。

## HTTPS 反向代理

公网部署时只暴露反向代理的 443，`fogsim` 的 8000 不要直接映射到公网；外部 TCP 31000 只开放给受控板卡网络/防火墙。仓库提供 `docker/Caddyfile.example`，Caddy 将 HTTPS 转发到 `fogsim:8000`。启用 HTTPS 后设置 `FOGSIM_COOKIE_SECURE=1`，并按需调整 `FOGSIM_PUBLIC_HOST` 与 `FOGSIM_PASSWORD`（强密码）。

## 硬件渲染

`compose.gpu.yaml` 会映射 `/dev/dri`。worker 在 `auto` 或 `hardware` 模式下检查 `vglrun` 和可写的 `/dev/dri/renderD*`，条件满足就通过 VirtualGL 和 EGL 运行 Webots，否则回退软件渲染。实际使用的渲染器和原因会写进会话的 `session.json` 与 `worker.log`。

注意：**OpenGL 不是只有显卡才能提供**。没有可用 GPU 时，Mesa 的 llvmpipe 仍提供完整的软件 OpenGL，Webots 仍能运行，只是渲染慢；这种回退不代表系统没有 OpenGL。反过来，机器有核显但容器启动时没有叠加 `compose.gpu.yaml`，容器里就没有 `/dev/dri`，worker 也会自动走软件渲染。

当前这台机器实测同时有：

- Intel Raptor Lake-S UHD Graphics 核显：`/dev/dri/renderD128`（i915）
- NVIDIA RTX 5070 Ti Mobile 独显：`/dev/dri/renderD129`

之前是软件渲染，就是因为启动命令少写了 `-f compose.gpu.yaml`，`ls /dev/dri` 在容器里不存在。叠加 GPU 覆盖后实测 `renderer=hardware (auto hardware (/dev/dri/renderD128))`，Webots 通过 `vglrun -d egl` 使用 Intel 核显。启动命令：

```bash
FOGSIM_WEB_PORT=18000 docker compose -f compose.yaml -f compose.gpu.yaml up -d --build
```

直接使用 NVIDIA 硬解需要 nvidia-container-toolkit 以及宿主机 NVIDIA 用户态驱动库；当前镜像默认走 Intel/AMD Mesa + VirtualGL 路径，入口脚本会隐藏 NVIDIA DRM 节点（`FOGSIM_KEEP_NVIDIA_DRI=1` 可保留），避免 VirtualGL 误选无驱动节点。若硬件 Webots 在 `FOGSIM_HARDWARE_START_TIMEOUT` 内没有产出视频帧，worker 会自动杀进程组并回退软件渲染。

镜像里已预置 Webots 离线资源缓存（`docker/webots-assets/` → `/home/fogsim/.cache/Cyberbotics/Webots/assets/`），因此断网/未开 VPN 时加载世界也不会尝试下载纹理或电机音效而卡在 `Loading world`。

如果 render node 对容器内用户不可读，可以在 compose 覆盖文件里给容器加上宿主机的 render 或 video 用户组。

## 维护与排查

重新构建镜像用 `docker compose up -d --build`。在容器里跑全部测试用 `docker compose exec -T fogsim pytest -q`。想清空运行记录，先停止容器，再删除 `data/sessions/*` 和 `data/fogsim.db*`，自定义的 world、vehicle、envconfig 文件会留在 `data/` 里。

常见情况：

- 客户端收到 `NOT_READY`，说明会话还在启动，重试连接即可。
- 收到 `BUSY`，说明当前会话已经有别的程序连接，断开旧连接再重连。
- 收到 `NO_FRAME`，可能是后处理还没产出画面，或者刚调用过 `CAM_INIT`，稍等再取。
- 页面一直跳回登录，通常是容器重启后旧会话失效，重新登录并新建会话即可。
- 画面黑或卡，可以查看 `data/sessions/<sid>/webots.log` 和 `worker.log`；软件渲染启动比较慢，可以适当调大 `FOGSIM_START_TIMEOUT`。
- 硬件渲染没有生效时，看 `session.json` 里的 `renderer` 和 `renderer_note`，确认 `/dev/dri` 权限，或者先切回 `software`。
- 端口冲突时修改 `FOGSIM_WEB_PORT`。
- 编译失败时先看 `data/sessions/<sid>/compile.log`；如果出现 `no usable sandbox backend`，确认 compose 的 `security_opt: seccomp:unconfined` 生效，或在容器内运行 `nsjail -Mo --disable_proc --chroot / -- /bin/true` / `bwrap --ro-bind / / --unshare-all -- /bin/true` 检查命名空间权限。
