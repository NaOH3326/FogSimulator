# docker/ — 镜像与部署

目录包含 Webots 环境 Dockerfile、入口脚本、SDK 预编译脚本、控制器编译脚本和离线资源缓存。镜像内含 GCC/G++、Make、CMake、Ninja、nsjail、bubblewrap 和 FFmpeg。

## 启动

```bash
docker compose up -d --build
FOGSIM_WEB_PORT=18000 docker compose up -d
```

`compose.yaml` 映射 `/dev/dri`，需要宿主机提供硬件 OpenGL 设备（AMD/Intel 核显）；缺少 `/dev/dri` 时容器无法启动。Web 服务监听 8000；会话内部使用 Unix socket `/dev/shm/fogsim/<sid>/api.sock`；外部 TCP API 监听 31000，compose 映射 `${FOGSIM_API_HOST_PORT:-31000}:31000`。`FOGSIM_TCP_API=0` 关闭 TCP，仅保留内部 Unix socket。`/dev/shm` 分配 4 GB，单会话共享内存约 24 MB。

入口脚本把 `data/`、`/home/fogsim`、`/tmp/fogsim` 属主改为 `FOGSIM_UID:FOGSIM_GID` 后降权运行服务。宿主机用户不是 1000 时使用：

```bash
UID=$(id -u) GID=$(id -g) docker compose up -d
```

## 环境变量

| 变量 | 用途 | 默认值 |
| --- | --- | --- |
| `FOGSIM_PASSWORD` | 网页登录密码 | `team-password` |
| `FOGSIM_WEB_PORT` | 宿主机映射到容器 8000 的端口 | `8000` |
| `FOGSIM_PUBLIC_HOST` | 会话信息中展示的主机名 | 空 |
| `WEBOTS_MODE` | `realtime` 或 `fast` | `realtime` |
| `MAX_SESSIONS` | 同时运行的会话上限，0 为不限 | `0` |
| `FOGSIM_START_TIMEOUT` | 会话启动超时（秒） | `120` |
| `FOGSIM_UID` / `FOGSIM_GID` | 容器运行身份和 `data/` 属主 | `1000` |
| `FOGSIM_RENDERER` | `auto`、`hardware` 或 `software` | `auto` |
| `FOGSIM_MJPEG_QUALITY` | 网页 MJPEG 质量 | `88` |
| `FOGSIM_ALGO_TIMEOUT_MS` | Algo View 无新帧显示 NO SIGNAL 的超时（毫秒） | `1000` |
| `FOGSIM_SEED_SAMPLES` | 启动时补全内置样例，0 关闭 | `1` |
| `FOGSIM_TCP_API` | 启用外部 TCP API，0 关闭 | `1` |
| `FOGSIM_API_HOST` / `FOGSIM_API_PORT` | 外部 TCP API 监听地址与端口 | `0.0.0.0` / `31000` |
| `FOGSIM_API_HOST_PORT` | 宿主机映射到 31000 的端口 | `31000` |
| `FOGSIM_API_KEY` | headless API / shell 的 Bearer key；空时仅网页登录态 | 空 |
| `FOGSIM_RUN_TIMEOUT` | 用户程序运行超时（秒） | `120` |
| `FOGSIM_RUN_MEMORY_MB` | 用户程序虚拟内存上限 | `8192` |
| `FOGSIM_HARDWARE_START_TIMEOUT` | 硬件渲染无画面时回退软件渲染的等待秒数 | `5` |
| `FOGSIM_KEEP_NVIDIA_DRI` | 设为 `1` 保留 NVIDIA DRM 节点 | `0` |
| `FOGSIM_MAX_HEADLESS_JOBS` | 并发 headless 任务上限 | `2` |
| `FOGSIM_JOB_TTL` | headless 任务结果保留时间（秒） | `3600` |
| `FOGSIM_HEADLESS_RATE_LIMIT` | 每身份每分钟提交任务上限 | `60` |
| `FOGSIM_RECORDING_FPS` | 录像帧率 | `15` |
| `FOGSIM_RECORDING_MAX_DURATION` | 单次录像最长秒数 | `120` |
| `FOGSIM_RECORDING_MAX_BYTES` | 单个录像文件大小上限 | `209715200` |
| `FOGSIM_COOKIE_SECURE` | HTTPS 反向代理后设为 `1` | `0` |
| `FOGSIM_LOGIN_RATE_LIMIT` | 单 IP 登录失败次数上限（窗口 300 秒） | `10` |
| `FOGSIM_SDK_DIR` | 预编译 SDK 前缀 | `/opt/fogsim` |
| `FOGSIM_SANDBOX` | `auto`、`nsjail`、`bwrap` 或 `local` | `auto` |
| `FOGSIM_COMPILE_TIMEOUT` | 编译墙钟超时（秒） | `30` |
| `FOGSIM_COMPILE_LOG_BYTES` | `compile.log` 最大保留字节数 | `524288` |
| `FOGSIM_MAX_UPLOAD_BYTES` / `FOGSIM_MAX_EXTRACTED_BYTES` | 上传压缩包与解压后大小上限 | `50MiB` / `200MiB` |
| `FOGSIM_MAX_WORKSPACE_FILES` | workspace 文件数量上限 | `2000` |

## 编译沙箱

镜像构建时 `docker/build_sdk.sh` 将头文件和 `libfogsim_c_api.a`、`libsim_api.{a,so}` 安装到 `/opt/fogsim`，并复制 `py_api`。上传源码写入 `data/sessions/<sid>/workspace/`；编译时沙箱挂载 `/workspace` 与只读 `/opt/fogsim`；运行程序时 `/workspace` 只读，且只挂载当前会话的 `api.sock` 到 `/run/fogsim/api.sock`。

Docker 默认 seccomp 阻止 `unshare()`，`compose.yaml` 设置 `seccomp:unconfined` 以支持 nsjail/bubblewrap。`FOGSIM_SANDBOX=auto` 依次探测 nsjail 和 bubblewrap；`local` 仅用于开发调试。

## HTTPS 反向代理

公网部署通过反向代理暴露 443，不直接映射 `fogsim` 的 8000；外部 TCP 31000 开放给受控板卡网络。仓库提供 `docker/Caddyfile.example`。启用 HTTPS 后设置 `FOGSIM_COOKIE_SECURE=1`，并按需设置 `FOGSIM_PUBLIC_HOST` 与 `FOGSIM_PASSWORD`。

## 硬件渲染

worker 通过 VirtualGL + EGL（`vglrun -d egl`）使用 `/dev/dri/renderD*`。入口脚本默认隐藏 NVIDIA DRM 节点（`FOGSIM_KEEP_NVIDIA_DRI=1` 保留），避免 VirtualGL 误选无驱动节点；使用 NVIDIA 硬解需要 nvidia-container-toolkit 与宿主机用户态驱动。硬件 Webots 在 `FOGSIM_HARDWARE_START_TIMEOUT` 内无画面时，worker 终止进程组并回退软件渲染。

镜像预置 Webots 离线资源缓存（`docker/webots-assets/` → `/home/fogsim/.cache/Cyberbotics/Webots/assets/`），断网环境下可直接加载世界。

render node 对容器用户不可读时，可在 compose 覆盖文件中加入宿主机的 render 或 video 用户组。

## 排查

- `NOT_READY`：会话仍在启动，重试连接。
- `BUSY`：会话已有其他程序连接，断开旧连接后重连。
- `NO_FRAME`：后处理尚未产出画面，或刚调用 `CAM_INIT`，稍后重试。
- 页面跳回登录：容器重启后旧会话失效，重新登录并新建会话。
- 画面黑或卡：查看 `data/sessions/<sid>/webots.log` 与 `worker.log`，必要时调大 `FOGSIM_START_TIMEOUT`。
- 硬件渲染未生效：查看 `session.json` 的 `renderer` 与 `renderer_note`，确认 `/dev/dri` 映射与权限。
- 编译失败：查看 `data/sessions/<sid>/compile.log`；出现 `no usable sandbox backend` 时确认 `seccomp:unconfined` 生效，或运行 `nsjail -Mo --disable_proc --chroot / -- /bin/true` / `bwrap --ro-bind / / --unshare-all -- /bin/true` 检查命名空间权限。
