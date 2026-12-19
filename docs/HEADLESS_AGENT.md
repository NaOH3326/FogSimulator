# Agent headless HTTP 模式

服务器负责上传代码、沙箱编译、启动 headless Webots、运行程序并收集输出；agent 通过 HTTP 读取 shell 与日志。

## 准备

```bash
export FOGSIM_API_KEY="$(openssl rand -hex 24)"
export FOGSIM_WEB_PORT=18000
docker compose up -d
```

会话页与 shell 接口也接受 Bearer key，浏览器仍可用密码登录。

## 流程

```bash
API=http://127.0.0.1:18000
KEY=$FOGSIM_API_KEY

JOB=$(curl -sS -H "Authorization: Bearer $KEY" \
  -F world=national2025 -F vehicle=demo_car -F mode=fast \
  -F timeout_s=30 -F file=@app.py \
  "$API/api/v1/headless/runs" | python3 -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')

curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB"
curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB/shell"
curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB/result"
curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB/logs"
curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB/logs/controller.log"
```

`world`、`vehicle` 必填；`envconfig`、`mode`（`fast` / `realtime`）、`timeout_s` 可选。

取消任务（幂等，已结束任务直接返回结果）：

```bash
curl -sS -X POST -H "Authorization: Bearer $KEY" \
  "$API/api/v1/headless/runs/$JOB/cancel"
```

示例客户端：

```bash
python3 user/examples/py/headless_agent.py \
  --base-url "$API" --api-key "$KEY" \
  --world national2025 --vehicle demo_car \
  --file app.py --mode fast --timeout 30
```

## 输出

用户程序用 `printf` + `fflush(stdout)` 或 `print(..., flush=True)` 输出 JSON 等调试数据：

```python
print('{"frame": 1, "x": 0.5}', flush=True)
```

输出在运行中实时写入 `controller.log`，可在任务结束前轮询 `/logs/controller.log` 查看；程序退出后输出追加到 `shell.log`，`/shell` 返回编译与运行汇总。C/C++ 运行时使用 `stdbuf -oL`，Python 使用 `-u` 且设置 `PYTHONUNBUFFERED=1`；请使用 `flush=True` 及时刷新。日志按尾部保留：`controller.log` 默认 1MiB（`FOGSIM_CONTROLLER_LOG_BYTES`），`shell.log` 默认 2MiB（`FOGSIM_SHELL_LOG_BYTES`）。

## 状态

- 任务状态：`queued`、`running`、`ok`、`cancelled`、`compile_error`、`compile_timeout`、`runtime_error`、`timeout`、`failed`。
- 编译失败返回 `compile_error` 与 shell 日志，不启动 Webots。
- 取消会停止用户程序并关闭 Webots；`cancel` 可对已结束任务重复调用。
- 任务结束后 Webots 停止，日志保留 `FOGSIM_JOB_TTL` 秒（默认 3600），最多保留 `FOGSIM_JOB_KEEP` 条（默认 50）。
- 并发上限 `FOGSIM_MAX_HEADLESS_JOBS`（默认 2），提交速率 `FOGSIM_HEADLESS_RATE_LIMIT`（默认 60 次/分钟）。
- 鉴权使用 `Authorization: Bearer <FOGSIM_API_KEY>` 或网页登录态；未配置 key 时使用网页登录态。

## 配置管理 API

以下接口接受 `Authorization: Bearer <FOGSIM_API_KEY>` 或网页登录态，返回 JSON：

- World：`GET/POST /api/v1/worlds`、`GET/PATCH/DELETE /api/v1/worlds/<name>`、`GET /api/v1/worlds/<name>/track.png`、`GET/POST /api/v1/worlds/<name>/route`、`GET /api/v1/worlds/<name>/route.h`。
  - 创建用 multipart：`world_json`（或文件 `world`）、`track_png`（或 `track`）、可选 `name`；`?overwrite=1` 覆盖。
  - PATCH 对 `world.json` 做深度合并（数组替换），尺寸变化会清除旧 `route.json`。
- Vehicle：`GET/POST /api/v1/vehicles`、`GET/PUT/PATCH/DELETE /api/v1/vehicles/<name>`；请求体为 vehicle JSON，PATCH 深度合并。
- Envconfig：`GET/POST /api/v1/envconfigs`、`GET/PUT/PATCH/DELETE /api/v1/envconfigs/<name>`；POST 需 `id`（或 `?name=...`），PATCH 深度合并后可只改单个扰动字段。
- POST 默认不覆盖已存在配置，冲突返回 409；PUT 为整体替换；校验失败返回 400，未找到返回 404。

```bash
curl -sS -H "Authorization: Bearer $KEY" \
  -F world_json=@world.json -F track_png=@track.png \
  "$API/api/v1/worlds?overwrite=1"

curl -sS -X PATCH -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{"fog":{"enabled":true,"visibility_m":5}}' \
  "$API/api/v1/envconfigs/foggy"
```
