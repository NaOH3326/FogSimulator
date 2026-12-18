# Agent headless HTTP 模式

本地不需要 Webots、编译器、SDK、Unix socket 或共享内存；只要一个 HTTP 客户端。服务器负责上传代码、沙箱编译、启动 headless Webots、运行程序和收集输出，agent 通过 HTTP 读取 shell/日志。

## 准备

在服务端设置一个 API key（compose 会自动传入）：

```bash
# .env 或 shell 环境
export FOGSIM_API_KEY="$(openssl rand -hex 24)"
export FOGSIM_WEB_PORT=18000
docker compose up -d
```

会话页和 shell 接口也接受这个 Bearer key；浏览器仍可用密码登录。

## curl 最小流程

```bash
API=http://127.0.0.1:18000
KEY=$FOGSIM_API_KEY

# 1. 提交源码/压缩包；world/vehicle 必填，mode=fast/realtime 可选
JOB=$(curl -sS -H "Authorization: Bearer $KEY" \
  -F world=national2025 -F vehicle=demo_car -F mode=fast \
  -F timeout_s=30 -F file=@app.py \
  "$API/api/v1/headless/runs" | python3 -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')

# 2. 轮询状态
curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB"

# 3. 读取与人类界面一致的 shell 文本（编译日志 + 用户 stdout/stderr + 服务端提示）
curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB/shell"

# 4. 读取 JSON 摘要和原始日志
curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB/result"
curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB/logs"
curl -sS -H "Authorization: Bearer $KEY" "$API/api/v1/headless/runs/$JOB/logs/controller.log"
```

仓库里的零依赖 Python 示例：

```bash
python3 examples/headless_agent.py \
  --base-url "$API" --api-key "$KEY" \
  --world national2025 --vehicle demo_car \
  --file app.py --mode fast --timeout 30
```

## 用户输出

平台不新增遥测协议，也不修改最外层 `c_api` / `py_api`。用户程序需要什么数据就自己输出：

```c
#include <stdio.h>
int main(void) {
    printf("{\"frame\": 1, \"x\": 0.5}\n");
    fflush(stdout);
    return 0;
}
```

```python
print('{"frame": 1, "x": 0.5}', flush=True)
```

这些输出进入 `controller.log` 并追加到 session 的 `shell.log`，agent 通过 `/shell` 或 `/logs/controller.log` 读取。C/C++ 运行时使用 `stdbuf -oL`，所以 `printf` 会按行刷新。

## 状态与保留

- 任务状态：`queued`、`running`、`ok`、`compile_error`、`compile_timeout`、`runtime_error`、`timeout`、`failed` 等。
- 编译失败会直接返回 `compile_error` 和 shell 日志，不启动 Webots。
- 任务结束后 Webots 会被停止；日志保留到 TTL 到期（默认 `FOGSIM_JOB_TTL=3600` 秒）。
- 并发上限：`FOGSIM_MAX_HEADLESS_JOBS`（默认 2），提交速率：`FOGSIM_HEADLESS_RATE_LIMIT`（默认 60 次/分钟）。
- 鉴权：`Authorization: Bearer <FOGSIM_API_KEY>` 或网页登录态；未配置 key 时只能使用网页登录态。
