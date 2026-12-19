# samples/ — 内置样例

portal 启动时把缺失的样例复制到 `data/` 对应目录，已有同名文件保留。

- `worlds/national2025/`：按 2025 全国大学生智能车竞赛完全模型组预赛官方图生成的赛道，包含 `world.json`、`track.png`、`route.json`。场地 `7.416 m × 5.235 m`，路面宽约 `0.45 m`；四周另有 `2.0 m` 地面。路线约 `39.2 m`，C 示例头文件在 `user/examples/c/national2025_route.h`。
- `vehicles/demo_car.json`：按逐飞 C1 车模设置的默认车辆：轴距 `0.132 m`、轮距 `0.153 m`、轮径 `0.032 m`、质量 `0.65 kg`；相机 `1280×720`、`120°`、`50 fps`。
- `envconfigs/foggy_demo.json`：能见度 `4.5 m` 的指数雾（仅在 World 的 `fog_polygons` 内生效）、曝光 `-0.35 EV`、相机模糊/噪声/丢帧与 IMU 扰动。

重新生成样例见 [../tools/README.md](../tools/README.md)。
