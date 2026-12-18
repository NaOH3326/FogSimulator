# tests/ — 测试

测试分为本地单元测试和真实 Webots 集成测试。本地测试使用临时目录运行，不会改动 `data/`。

```bash
# 本地运行，没有 Webots 时自动跳过集成用例
.venv/bin/python -m pytest -q

# 容器内运行全部测试
docker compose exec -T fogsim pytest -q

# 只运行真实 Webots 集成测试
docker compose exec -T fogsim env FOGSIM_RUN_WEBOTS=1 pytest -q -m integration
```

单元测试覆盖协议与客户端 SDK、共享内存布局、坐标与车辆模型、配置校验、World 生成、图片生成器、路线生成器、天空盒、二维码、白雾区、envconfig、会话生命周期、页面路由、Algo View 超时、渲染器选择、workspace 安全解压、构建配置识别、沙箱编译/超时/日志和 SDK 预编译链接等内容。`tests/cpp/` 下是几个 C/C++ 探针，用来验证 ABI 和帧变换。

`test_integration.py` 会启动真实的 Webots 会话，检查 `GET_FB`、`CAM_INIT`、`PUT_PROC` 和状态切换，默认跳过，需要在容器里设置 `FOGSIM_RUN_WEBOTS=1` 后运行。
