# tools/ — 赛道和路线生成脚本

两个脚本都在仓库根目录运行，依赖 `opencv-python` 和 `numpy`。

- `gen_track.py`：读取 `tools/assets/national2025_layout.png`，生成赛道图、`world.json` 与 `route.json` 所需的路线输入。
- `gen_route.py`：复用 `core/routegen.py`，生成闭合路线 `route.json` 和 `user/examples/c/national2025_route.h`。

```bash
python3 tools/gen_track.py --write
python3 tools/gen_route.py --write
```

不带 `--write` 时只打印统计信息；脚本会在 `/tmp` 下生成预览图。更新样例后需重新构建镜像或重新上传样例，容器内才会使用新文件。
