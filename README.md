# FogSim v2

FogSim 是基于 Webots 的智能车仿真平台。浏览器中可以创建会话、查看 Free View 与 Camera View、控制小车并查看下位机回传图像；用户程序通过会话内 Unix socket 或外部 TCP 读取相机 JPEG 与 IMU，并可推回调试图像。环境与传感器扰动由 envconfig 配置。仓库内置 `national2025` 赛道及 Python / C99 示例。

支持agent协同开发及自动化测试,大部分功能可headless

> designed by 钠的水溶液

## 快速开始

需要 Docker 与 Docker Compose。`compose.yaml` 映射 `/dev/dri` 使用硬件渲染。

```bash
docker compose up -d --build
```

浏览器打开 `http://localhost:8000`。登录密码由 `compose.yaml` 中的 `FOGSIM_PASSWORD` 设置（默认 `team-password`）；宿主机端口可用 `FOGSIM_WEB_PORT`、`FOGSIM_API_HOST_PORT` 修改。

基本流程：

1. 在首页选择 World、Vehicle 和可选 Envconfig，点击 Start。
2. 会话状态为 `running` 后，会话页显示会话 ID、API 地址、Token、视图和日志入口。
3. 在“代码上传与编译”面板上传源码或 zip/tar，点击“编译”，再点击“运行程序”。“停止程序”只停止用户程序。
4. 页面提供 Pause、Resume、Reset、Stop 与 Start/Stop Recording。

示例：`user/examples/py/lap_demo.py`、`user/examples/py/upload_verify.py`、`user/examples/lap_demo_c_upload.zip`。headless 接口见 [docs/HEADLESS_AGENT.md](docs/HEADLESS_AGENT.md)。

## 页面入口

- `/`：会话列表与新建会话。
- `/worlds`：管理、上传、生成 World；生成路线并下载路线头文件。
- `/vehicles`：管理、上传或生成 Vehicle。
- `/envconfigs`：编辑、上传 Envconfig。
- `/s/<sid>`：单个会话的视图、控制、录像、代码上传/编译与日志。

生成和上传面板默认收起。

## 模块文档

| 目录 | 说明 | 文档 |
| --- | --- | --- |
| `core/` | portal 与 worker 共用的纯库：state/frames/envconfig/defaults/routegen/geom/skybox/qr | — |
| `portal/` | Web 门户、数据管理、会话生命周期、TCP 网关 | [portal/README.md](portal/README.md) |
| `worker/` | World 生成、相机后处理、会话进程 | [worker/README.md](worker/README.md) |
| `controllers/` | `car_bridge` 与 `freecam` 控制器 | [controllers/README.md](controllers/README.md) |
| `user/` | 下位机 SDK、协议说明与示例程序 | [user/README.md](user/README.md) |
| `samples/` | 内置赛道、车辆与扰动预设 | [samples/README.md](samples/README.md) |
| `docker/` | 镜像构建、环境变量、硬件渲染与排查 | [docker/README.md](docker/README.md) |
| `docs/HEADLESS_AGENT.md` | agent headless HTTP 提交、取消、实时日志与配置管理 | [docs/HEADLESS_AGENT.md](docs/HEADLESS_AGENT.md) |

## 常用命令

```bash
make -C user/api/sim_api all

docker compose exec -it fogsim bash
python3 user/examples/py/lap_demo.py

gcc -O2 -std=c99 -Wall -Wextra -DC_API_BACKEND_SIM \
    -Iuser/api/c_api -Iuser/api/sim_api \
    user/examples/c/lap_demo.c user/api/c_api/sim/c_api_sim.c \
    user/api/sim_api/sim_api.c -pthread -o lap_demo -lm
FOGSIM_API_SOCK=/dev/shm/fogsim/<sid>/api.sock ./lap_demo --speed 2.0 --timeout 45
```

外部板卡连接 `<host>:31000`；示例程序也支持传入 `tcp://<host>:31000 <token>`。

清空运行记录：停止容器后删除 `data/sessions/*` 和 `data/fogsim.db*`，自定义的 world、vehicle、envconfig 文件保留。

## 开发

坐标约定：赛道 2D 坐标 `(x, y)` 对应 Webots `(x, 0, -y)`；车辆使用 FLU 坐标系，`yaw=0` 朝向 `+X`，正 yaw 左转，`servo_deg > 0` 左转。

测试与生成脚本见 [tests/README.md](tests/README.md) 和 [tools/README.md](tools/README.md)。

---

FogSim · designed by 钠的水溶液
