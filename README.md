# FogSim v2

FogSim 是一个基于 Webots 的智能车仿真平台。在浏览器里可以创建会话、查看自由相机与车载相机画面，用户程序通过会话内部 Unix socket 读取相机 JPEG 和 IMU、控制小车，也可以回传自己的调试图像。环境与传感器扰动通过 envconfig 配置，默认是理想世界。平台支持 AMD/Intel 核显硬件渲染（使用 `compose.gpu.yaml` 映射 `/dev/dri`），没有可用 GPU 时会通过 Mesa llvmpipe 自动回退软件 OpenGL；不要漏加 GPU 覆盖文件，否则有核显也会走软件渲染。上传验证可先用 `examples/upload_verify.py`。

> designed by 钠的水溶液

仓库内置按 2025 全国大学生智能车竞赛完全模型组预赛官方图构建的 `national2025` 赛道，以及 Python / C99 两个可以直接调用的演示程序。

## 快速开始

需要 Docker 和 Docker Compose，镜像里已经包含 Webots R2025a、Xvfb、Python 依赖、GCC/G++/CMake/Ninja 编译工具链、nsjail/bubblewrap 编译沙箱和 `/opt/fogsim` 预编译 SDK。

```bash
docker compose up -d --build
# 有 AMD/Intel 核显时，可以叠加硬件渲染配置
docker compose -f compose.yaml -f compose.gpu.yaml up -d --build
# 需要强制使用软件渲染时
FOGSIM_RENDERER=software docker compose up -d
```

浏览器打开 `http://localhost:8000`，如果宿主机端口被占用，可以用 `FOGSIM_WEB_PORT` 改映射端口。会话内部程序通过 Unix socket `/dev/shm/fogsim/<sid>/api.sock` 自动连接；同时恢复外部 TCP API（容器 31000，宿主机端口可用 `FOGSIM_API_HOST_PORT` 覆盖），供 MCU / 龙芯等外部板卡连接。会话页会显示 `API: <host>:<port>` 和该会话的 `Token`，外部程序用 Token 完成 HELLO 鉴权。登录密码来自 `compose.yaml` 里的 `FOGSIM_PASSWORD`，默认是 `team-password`。

登录之后的大致流程：

1. 在首页选择 World（例如 `national2025`）、Vehicle（`demo_car`），按需选择 Envconfig，不选就是理想环境。会话标识自动生成，不需要填写 Token，直接点击 Start。
2. 等会话状态变成 `running`，会话页会显示会话标识、API 地址、API Token、所用环境、渲染器和日志入口。
3. 会话页的三个视图上下排列：Free View 是自由相机，左键环绕、右键平移、滚轮缩放，不受雾影响；Camera View 是车载相机画面，与 `GET_FB` 返回的 JPEG 同源；Algo View 显示下位机通过 `PUT_PROC` 推回的处理结果，没有数据或超时的时候显示 NO SIGNAL。
4. 页面按钮可以暂停、恢复、复位和停止会话。会话列表里可以删除已结束的记录；运行中的会话可以先 Stop & Delete，也可以用 Clear finished 清理全部已结束会话。
5. 会话页下方的“代码上传与编译”面板可以上传单个源码文件或 zip/tar 压缩包，上传会完全覆盖会话 `workspace/` 并自动编译，但不会自动运行。编译成功后点击“运行程序”启动用户代码；“停止程序”只停止当前用户程序，不停止仿真，停止后可直接重新“运行程序”。代码的编译/运行与仿真器独立，不会自动停止或 Reset 仿真，是否 Reset 由用户自行点击 Reset 决定。输出进入 `controller.log` 和只读 Shell 面板（与 agent 通过 HTTP 读取的 `/s/<sid>/shell` 相同）。
6. 会话页可以 Start Recording（一次同时录制 Free View、Camera View 和下位机回传，生成 3 个 mp4 文件供选择下载），录像保存到会话目录并在退出会话时清理；agent 可以用 `/api/v1/headless/runs` 提交代码并通过 HTTP 读取 shell/日志，说明见 [docs/HEADLESS_AGENT.md](docs/HEADLESS_AGENT.md)。上传验证可先用 `examples/upload_verify.py`；老赛道 demo 可上传 `user/examples/py/lap_demo.py`，C 版可上传 `examples/lap_demo_c_upload.zip`。

会话日志在 `data/sessions/<sid>/` 下，包括 `worker.log`、`webots.log`、行人碰撞记录 `events.log` 和编译日志 `compile.log`。运行数据统一放在 `data/`，首次启动时会从 `samples/` 补全缺失的内置样例。

## 页面入口

- `/worlds`：管理 World，可以上传已有文件、用底图或简单形状生成新 World，也可以直接切换天空背景。页面里的“生成路线”面板可以在赛道图上点击路径点，自动生成一条闭合路线，并下载可供 C 控制程序直接包含的路线头文件。
- `/vehicles`：管理 Vehicle，可以上传 JSON，或者通过表单生成并调整车辆参数。
- `/envconfigs`：管理环境与传感器扰动配置，带可视化编辑器和 JSON 预览。
- `/s/<sid>`：单个会话的实时画面、控制按钮和日志下载。

页面上的生成和上传面板默认收起，点击按钮展开。

## 模块文档

| 目录 | 说明 | 文档 |
| --- | --- | --- |
| `portal/` | Web 门户、数据管理、会话生命周期、TCP 网关 | [portal/README.md](portal/README.md) |
| `worker/` | World 生成、相机后处理、天空盒、二维码、会话进程 | [worker/README.md](worker/README.md) |
| `controllers/` | `car_bridge` 与 `freecam` 控制器 | [controllers/README.md](controllers/README.md) |
| `user/` | 下位机 SDK、协议说明与示例程序 | [user/README.md](user/README.md) |
| `samples/` | 内置赛道、车辆与扰动预设 | [samples/README.md](samples/README.md) |
| `docker/` | 镜像构建、环境变量、硬件渲染与常见问题 | [docker/README.md](docker/README.md) |
| `docs/` | 下一阶段项目规划与实施路线 | [docs/ROADMAP.md](docs/ROADMAP.md) |
| `docs/HEADLESS_AGENT.md` | agent headless HTTP 提交、shell/日志读取与示例 | [docs/HEADLESS_AGENT.md](docs/HEADLESS_AGENT.md) |

## 常用命令

```bash
# 独立跑圈示例（先在网页里创建 national2025 + demo_car 会话）
# 会话内部程序使用 FOGSIM_API_SOCK / FOGSIM_SESSION 自动连接当前会话
# 外部板卡可以连接 <host>:31000；示例程序也支持传入 tcp://<host>:31000 <token>
make -C user/api/sim_api all
docker compose exec -it fogsim bash
python3 user/examples/py/lap_demo.py
gcc -O2 -std=c99 -Wall -Wextra -DC_API_BACKEND_SIM \
    -Iuser/api/c_api -Iuser/api/sim_api \
    user/examples/c/lap_demo.c user/api/c_api/sim/c_api_sim.c \
    user/api/sim_api/sim_api.c -pthread -o lap_demo -lm
FOGSIM_API_SOCK=/dev/shm/fogsim/<sid>/api.sock ./lap_demo --speed 2.0 --timeout 45

# 重新构建镜像
docker compose up -d --build
```

清空运行记录时，先停止容器，再删除 `data/sessions/*` 和 `data/fogsim.db*`，自定义的 world、vehicle、envconfig 文件可以保留。

## 开发与维护

日常使用不需要关心测试和样例生成脚本。需要修改代码、运行回归测试或重新生成赛道时，可以查看 [tests/README.md](tests/README.md) 和 [tools/README.md](tools/README.md)。

开发中常用的坐标约定：赛道 2D 坐标 `(x, y)` 对应 Webots 的 `(x, 0, -y)`；车辆使用 FLU 坐标系，`yaw=0` 朝向 Webots `+X`，正 yaw 表示左转；`servo_deg > 0` 左转，电机输入正数表示前进。更多细节可以看各模块文档和 `user/README.md`。

部署相关的环境变量与故障排查见 [docker/README.md](docker/README.md)。

---

FogSim · designed by 钠的水溶液
