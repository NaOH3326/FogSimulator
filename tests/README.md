# tests/ — 测试

测试使用临时目录，不改动 `data/`。

```bash
.venv/bin/python -m pytest -q

docker compose exec -T fogsim pytest -q

docker compose exec -T fogsim env FOGSIM_RUN_WEBOTS=1 pytest -q -m integration
```

`tests/cpp/` 是 ABI 与坐标变换探针。`test_integration.py` 启动真实 Webots 会话，默认跳过，需要设置 `FOGSIM_RUN_WEBOTS=1`。
