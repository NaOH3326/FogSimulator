# worker/ — World 生成、后处理与会话进程

每个会话启动一个 worker 进程，负责生成 Webots 场景、启动 Xvfb 与 Webots、维护共享内存并处理相机画面。

## 目录

- `session.py`：会话主流程、渲染器选择、Webots 启动与清理、日志与心跳。
- `worldgen.py`：根据 World、Vehicle 和赛道图片生成 `world.wbt` 与 `scene.txt`。
- `postproc.py`：雾区、距离雾、图像扰动、输出分辨率/采样 FPS 和 JPEG 编码。

共享纯库位于 `core/`：`state.py`（`state.bin` 布局与读写）、`frames.py`（坐标变换与自由相机数学）、`envconfig.py`（默认值、校验、合并）、`defaults.py`（World/Vehicle 默认参数）、`routegen.py`（路线规划与预览）、`geom.py`（障碍物几何）、`trackdraw.py`（斑马线绘制）、`skybox.py`、`qr.py`。

## world.json

| 字段 | 说明 |
| --- | --- |
| `id` | 与所在目录名一致 |
| `description` | 可选说明 |
| `background` | `default`、`stars` 或 `solar_system`，默认 `default` |
| `track.image` | 使用 `track.png` |
| `track.width_m` / `height_m` | 场地真实尺寸，最大 200 m；图像上方对应 +y，右方对应 +x |
| `track.start` / `finish` | 起点位姿与可选终点范围 |
| `track.fog_polygons` | 可选凸多边形列表，最多 64 个、每个最多 256 个顶点 |
| `obstacles[]` | 最多 200 个。`barrel` 用 `diameter_m`、`height_m`；`box` 用 `size_m`、`yaw_rad`；`pedestrian` 需要唯一 `id`，`mass_kg` 默认 0.5，可选 `motion` |
| `motion` | `mode` 为 `loop` 或 `patrol`，`speed_mps` 最大 2，`waypoints` 为 2 到 64 个场内点 |
| `qr_codes[]` | 最多 64 个，`content` 最大 300 字节，`size_m` 0.02 到 2，`height_m` 0.02 到 5 |

赛道图通常使用灰度：路面约 205、边界约 35、背景约 240、斑马线约 25。尺寸最大 4096 像素，上传或生成时整理为 PNG。

完整示例见 [../samples/worlds/national2025/world.json](../samples/worlds/national2025/world.json)。

## vehicle.json

| 区块 | 字段 |
| --- | --- |
| `vehicle` | `wheelbase_m`、`track_width_m`、`wheel_radius_m`、`wheel_width_m`、`wheel_mass_kg`、`servo_calibration`（`[servo_deg, wheel_rad]` 列表，`wheel_rad > 0` 左转） |
| `vehicle.physics` | `mass_kg`、`body_size_m`、`ground_clearance_m`、`tire_friction`、`steering_limit_rad`、`self_collision` |
| `actuators.servo` | `tau_s`、`max_rate_deg_s`、`deadband_deg`、`latency_s`、`load_rate_drop` |
| `actuators.motor` | `tau_s`、`max_accel_mps2`、`max_speed_mps` |
| `sensors.camera` | `width`、`height`、`fov_deg`、`fps`、`mount{x_m, y_m, z_m, pitch_deg}` |
| `sensors.imu` | `accel_noise_sigma`、`gyro_noise_sigma`、`bias` |

默认值见 [../samples/vehicles/demo_car.json](../samples/vehicles/demo_car.json)。

## envconfig.json

所有字段都可省略，省略时为理想环境。`seed` 控制随机扰动。

| 区块 | 字段 |
| --- | --- |
| 顶层 | `schema_version`、`id`、`description`、`seed` |
| `fog` | `enabled`、`visibility_m`、`color_rgb`、`fog_type`（`LINEAR`、`EXPONENTIAL`、`EXPONENTIAL2`） |
| `lighting` | `exposure_ev`、`sky_color`、`directional_intensity`、`directional_color`、`tint_rgb`、`flicker_hz`、`flicker_depth` |
| `camera` | `exposure_ev`、`gamma`、`blur_sigma_px`、`motion_blur_length_px`、`motion_blur_angle_deg`、`noise_gaussian_sigma`、`salt_pepper_prob`、`jpeg_quality_cap`、`dropout_prob`、`latency_ms` |
| `imu` | `extra_accel_noise`、`extra_gyro_noise`、`bias_walk_accel`、`bias_walk_gyro`、`scale_error`、`dropout_prob`、`latency_ms` |

天空色与方向光写入 Webots 场景；雾只作用于 `track.fog_polygons` 雾区内的相机图像，`visibility_m=0` 输出整帧雾颜色；光照与相机扰动作用于相机图像；IMU 扰动由 `car_bridge` 叠加。`latency_ms` 目前保留。

## 生成与后处理

- `worldgen.py` 摆放赛道、起终点、障碍物、行人和车辆；静态对象无碰撞脚本，行人带物理属性，二维码为无碰撞标牌，背景非 `default` 时生成天空盒。`scene.txt` 记录控制器所需参数，`world.wbt` 由 Webots 打开。
- `core/routegen.py` 从 `track.png` 提取可行驶区域并扣除障碍物，路径点吸附中心后用距离变换加权 A* 连接，再平滑、重采样、做曲率修正。`route.json` 包含 `closed`、`length_m`、`points`、`waypoints`、`stats` 和 `warnings`；`render_route_header` 导出 `FOGSIM_ROUTE_N`、`FOGSIM_ROUTE_X`、`FOGSIM_ROUTE_Y`、`FOGSIM_ROUTE_LENGTH_M` 等符号。
- `postproc.py` 仅在相机位于 `fog_polygons` 内时叠加距离雾，然后应用相机扰动。`processed` 槽保持源分辨率，`fb` 槽按 `CAM_INIT` 缩放/转灰度/抽帧并编码 JPEG。
- `session.py` 创建 `/dev/shm/fogsim/<sid>/state.bin`，准备世界文件并选择渲染器（`auto` / `hardware` / `software`）；`auto` 下硬件渲染无画面时回退软件渲染并记录原因。共享内存布局在 `controllers/common/state_buffer.h`，Python 封装在 `core/state.py`。
