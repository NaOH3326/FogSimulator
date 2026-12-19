# portal/ — Web 门户与下位机网关

portal 是 FastAPI 应用，提供登录、World / Vehicle / Envconfig 管理、会话生命周期、视频流、录像和 Unix socket / TCP 协议网关。

## 模块

- `app.py`、`web.py`、`routes/`：应用工厂、页面上下文与路由模块（`auth`、`pages`、`sessions`、`streams`、`recordings`、`assets`、`headless`）。
- `sessions.py`、`session_store.py`、`session_program.py`、`session_errors.py`、`shell_log.py`：会话生命周期、数据库、用户程序与 shell 日志。
- `workspace.py`、`compiler.py`、`sandbox.py`：上传解压、构建配置识别与沙箱编译。
- `buffers.py`、`gateway.py`、`recording.py`、`jobs.py`：共享内存读取、会话协议网关、录像与 headless 任务。
- `worlds.py`、`vehicles.py`、`envconfigs.py`、`generators.py`、`validation.py`：配置校验、存取与生成。
- `textutil.py`、`envutil.py`、`formutil.py`、`timeutil.py`：通用工具。
- `static/`、`templates/`：前端资源与页面模板。

## 路由

- 登录与页面：`GET/POST /login`、`POST /logout`、`GET /`、`GET /s/<sid>`。
- 会话：`POST /sessions/new`、`POST /s/<sid>/pause|resume|reset|stop`、`POST /sessions/clear-finished`、`POST /sessions/<sid>/delete`。
- 代码：`POST /s/<sid>/upload`（multipart 字段 `file`）、`POST /s/<sid>/compile`、`POST /s/<sid>/run`、`POST /s/<sid>/stop-program`。
- 状态与日志：`GET /s/<sid>/shell`、`/s/<sid>/run.json`、`/s/<sid>/session.json`、`/s/<sid>/logs/<name>`；日志名包含 `worker.log`、`webots.log`、`events.log`、`compile.log`、`controller.log`、`shell.log`。
- 视图：`GET /s/<sid>/cam.mjpg`、`free.mjpg`、`user.mjpg`、`user/state`、`POST /s/<sid>/view`。
- 录像：`POST /s/<sid>/recordings/start|stop`、`GET /s/<sid>/recordings`、`GET /s/<sid>/recordings/<name>.mp4`。
- 配置管理：`/worlds/upload`、`/worlds/generate`、`/worlds/{name}/edit`、`/worlds/{name}/route`、`/worlds/{name}/route.h` 等；`/vehicles/upload`、`/vehicles/generate`、`/vehicles/{name}/edit`；`/envconfigs/create`、`/envconfigs/upload`。
- headless：`POST /api/v1/headless/runs`、`GET /api/v1/headless/runs/<job_id>`、`/result`、`/shell`、`/logs`、`/logs/<name>`、`POST /api/v1/headless/runs/<job_id>/cancel`。
- 配置管理 API（Bearer 或登录态）：`/api/v1/worlds`、`/api/v1/vehicles`、`/api/v1/envconfigs` 的列表、创建、详情、PUT/PATCH、删除及 World 路线接口。

## 说明

- 上传覆盖 `workspace/` 并清除旧构建产物；`/compile` 触发编译，`/run` 触发运行。
- `/s/<sid>/shell` 与 `/api/v1/headless/runs/<job_id>/shell` 返回同一份 shell 文本，支持登录态或 `Authorization: Bearer $FOGSIM_API_KEY`。
- 数据位于 `FOGSIM_DATA_DIR`（默认 `/data`）：`worlds/`、`vehicles/`、`envconfigs/`、`sessions/` 和 `fogsim.db`。
- 前端主题：`static/theme.js` 注册 CSS 颜色 token（`--bg`、`--panel`、`--line`、`--text`、`--accent`、`--accent-2`、`--ok`、`--warn`、`--danger` 等），提供内置预设与页头 `[ THEME ]` 调色面板；自定义结果保存在浏览器 `localStorage`（`fogsim.theme.v1`）。像素字体位于 `static/fonts/`（Fusion Pixel 12px，OFL-1.1）。
- 动态背景：`static/background.js` 在页面最底层创建固定 Canvas ASCII 数据流与扫描带，随主题色更新；`prefers-reduced-motion` 下退化为静态图案，CSS 网格缓慢漂移。
- 环境变量见 [../docker/README.md](../docker/README.md)；客户端协议见 [../user/README.md](../user/README.md)；配置字段见 [../worker/README.md](../worker/README.md)。
