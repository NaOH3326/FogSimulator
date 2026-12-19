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

输出写入 `controller.log` 并追加到 session 的 `shell.log`，通过 `/shell` 或 `/logs/controller.log` 读取。C/C++ 运行时使用 `stdbuf -oL`。

## 状态

- 任务状态：`queued`、`running`、`ok`、`compile_error`、`compile_timeout`、`runtime_error`、`timeout`、`failed`。
- 编译失败返回 `compile_error` 与 shell 日志，不启动 Webots。
- 任务结束后 Webots 停止，日志保留 `FOGSIM_JOB_TTL` 秒（默认 3600）。
- 并发上限 `FOGSIM_MAX_HEADLESS_JOBS`（默认 2），提交速率 `FOGSIM_HEADLESS_RATE_LIMIT`（默认 60 次/分钟）。
- 鉴权使用 `Authorization: Bearer <FOGSIM_API_KEY>` 或网页登录态；未配置 key 时使用网页登录态。
