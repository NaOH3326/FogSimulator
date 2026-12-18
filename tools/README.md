# tools/ — 赛道和路线生成脚本

这里有两个在仓库根目录运行的 Python 脚本，依赖 `opencv-python` 和 `numpy`。

- `gen_track.py`：读取 `tools/assets/national2025_layout.png`，提取可行驶区域，生成干净的灰度赛道图和 `world.json`。
- `gen_route.py`：基于生成的赛道图计算一条完整闭合路线，同时输出 `route.json` 和 C 示例使用的路线头文件。

重新生成内置样例：

```bash
python3 tools/gen_track.py --write
python3 tools/gen_route.py --write
```

输出会写到 `samples/worlds/national2025/` 和 `user/examples/c/national2025_route.h`。不带 `--write` 时只打印统计信息，不会改文件。脚本还会在 `/tmp` 下生成预览图，方便检查赛道和路线效果。

更新样例文件后，重新构建镜像或者重新上传样例，容器里才能使用新文件。
