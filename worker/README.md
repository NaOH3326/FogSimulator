# worker/ — World 生成、后处理与会话进程

每个会话会启动一个独立的 worker 进程。它负责准备 Webots 场景、启动 Xvfb 和 Webots、维护共享内存，以及把原始相机画面处理成最终输出。

## 目录

- `session.py`：会话主流程，包括渲染器选择、Webots 启动与清理、日志和心跳。
- `worldgen.py`：根据 World、Vehicle 和赛道图片生成 `world.wbt` 与 `scene.txt`。
- `routegen.py`：根据赛道图和路径点规划闭合路线，生成 `route.json` 和路线预览图。
- `postproc.py`：相机画面后处理，包括雾区、距离雾、图像扰动和 JPEG 编码。
- `envconfig.py`：envconfig 的默认值、校验和合并。
- `skybox.py`：生成 stars 和 solar_system 两种天空盒。
- `qr.py`：生成二维码图片。
- `state.py`：`state.bin` 的 Python 读写封装。

## 配置文件写法

### world.json

一个带障碍、行人和二维码的 World 大致是这样：

```json
{
  "schema_version": 1,
  "id": "corridor_01",
  "background": "stars",
  "track": {
    "image": "track.png",
    "width_m": 6.0,
    "height_m": 4.0,
    "start": { "x": 0.5, "y": 2.0, "yaw_rad": 0.0 },
    "finish": { "x": 5.5, "y": 2.0, "radius_m": 0.3 },
    "fog_polygons": [[[3.0, 1.0], [5.0, 1.0], [5.0, 3.0], [3.0, 3.0]]]
  },
  "obstacles": [
    { "id": "barrel1", "type": "barrel", "x": 2.35, "y": 1.55, "diameter_m": 0.30, "height_m": 0.50 },
    { "id": "box1", "type": "box", "x": 4.1, "y": 2.6, "size_m": [0.4, 0.4, 0.5], "yaw_rad": 0.0 },
    { "id": "ped1", "type": "pedestrian", "x": 1.0, "y": 1.0, "diameter_m": 0.4, "height_m": 1.65,
      "mass_kg": 0.5,
      "motion": { "mode": "loop", "speed_mps": 0.8, "waypoints": [[1.0, 1.0], [3.0, 1.0], [3.0, 3.0]] } }
  ],
  "qr_codes": [
    { "id": "qr1", "content": "lap-01", "x": 4.5, "y": 1.5, "size_m": 0.25, "height_m": 0.25, "yaw_rad": 0.0 }
  ]
}
```

常用字段：

| 字段 | 说明 |
| --- | --- |
| `id` | 与所在目录名一致 |
| `description` | 可选说明 |
| `background` | `default`、`stars` 或 `solar_system`，默认 `default` |
| `track.image` | 使用 `track.png` |
| `track.width_m` / `height_m` | 场地真实尺寸，最大 200 m；图像上方对应 +y，右方对应 +x |
| `track.start` / `finish` | 起点位姿和可选终点范围 |
| `track.fog_polygons` | 可选凸多边形列表，最多 64 个、每个最多 256 个顶点 |
| `obstacles[]` | 最多 200 个。`barrel` 用 `diameter_m`、`height_m`；`box` 用 `size_m`、`yaw_rad`；`pedestrian` 需要唯一 `id`，`mass_kg` 默认 0.5，可选 `motion` |
| `motion` | `mode` 为 `loop` 或 `patrol`，`speed_mps` 最大 2，`waypoints` 为 2 到 64 个场内点 |
| `qr_codes[]` | 最多 64 个，`content` 最大 300 字节，`size_m` 范围 0.02 到 2，`height_m` 是牌中心离地高度，范围 0.02 到 5 |

赛道图片通常使用和内置赛道一致的灰度：路面约 205、边界约 35、背景约 240、斑马线约 25。尺寸最大 4096 像素，上传或生成时会自动整理成 PNG。

### vehicle.json

| 区块 | 字段 |
| --- | --- |
| `vehicle` | `wheelbase_m`、`track_width_m`、`wheel_radius_m`、`wheel_width_m`、`wheel_mass_kg`、`servo_calibration`（`[servo_deg, wheel_rad]` 列表，`wheel_rad > 0` 表示左转） |
| `vehicle.physics` | `mass_kg`、`body_size_m`、`ground_clearance_m`、`tire_friction`、`steering_limit_rad`、`self_collision` |
| `actuators.servo` | `tau_s`、`max_rate_deg_s`、`deadband_deg`、`latency_s`、`load_rate_drop` |
| `actuators.motor` | `tau_s`、`max_accel_mps2`、`max_speed_mps` |
| `sensors.camera` | `width`、`height`、`fov_deg`、`fps`、`mount{x_m, y_m, z_m, pitch_deg}` |
| `sensors.imu` | `accel_noise_sigma`、`gyro_noise_sigma`、`bias` |
| `osd` | 兼容保留字段，不参与相机输出 |

默认参数可以参考 [../samples/README.md](../samples/README.md) 里的 `demo_car`。

### envconfig.json

所有字段都可以省略，省略时按理想环境处理。`seed` 用于让随机扰动可复现。

| 区块 | 字段 |
| --- | --- |
| 顶层 | `schema_version`、`id`、`description`、`seed` |
| `fog` | `enabled`、`visibility_m`、`color_rgb`、`fog_type`（`LINEAR`、`EXPONENTIAL`、`EXPONENTIAL2`） |
| `lighting` | `exposure_ev`、`sky_color`、`directional_intensity`、`directional_color`、`tint_rgb`、`flicker_hz`、`flicker_depth` |
| `camera` | `exposure_ev`、`gamma`、`blur_sigma_px`、`motion_blur_length_px`、`motion_blur_angle_deg`、`noise_gaussian_sigma`、`salt_pepper_prob`、`jpeg_quality_cap`、`dropout_prob`、`latency_ms` |
| `imu` | `extra_accel_noise`、`extra_gyro_noise`、`bias_walk_accel`、`bias_walk_gyro`、`scale_error`、`dropout_prob`、`latency_ms` |

光照里的天空色和方向光会写入 Webots 场景，雾和相机、光照扰动在相机图像上叠加，IMU 扰动交给 `car_bridge` 处理。`latency_ms` 字段目前只是保留，不增加额外延迟。

## 世界生成

`worldgen.py` 会根据 World 配置摆放赛道、起点终点标记、障碍物和车辆。桶和箱子是静态物体，行人带有物理属性，可以站立也可以被撞倒；二维码放在竖直标牌上，只有外观没有碰撞；背景不是 `default` 时会生成对应主题的六面天空盒。

生成完成后，`scene.txt` 记录控制器需要的车辆、相机、IMU、行人和雾区信息，`world.wbt` 则交给 Webots 打开。天空盒使用 `skybox.py` 的 `stars` 或 `solar_system` 主题，二维码图片由 `qr.py` 生成，写到 `worlds/qr/` 目录。

## 路线生成

`routegen.py` 读取 World 的 `track.png`，把非背景区域当作可行驶范围，再按 World 里的障碍物把静态障碍位置挖掉。路径点会先吸附到附近赛道中心，相邻点之间用距离变换加权的 A* 找路，最后平滑、重采样并做曲率修正，得到一条闭合路线。

生成的 `route.json` 包含 `closed`、`length_m`、稠密路径点 `points`、用户输入的 `waypoints`，以及 `stats`（点数、最小离边距离、最大曲率）和可能的 `warnings`。`render_route_preview` 可以把路线和障碍物叠加到赛道图上输出 PNG 预览；`render_route_header` 把路线导出成 C 头文件，提供 `FOGSIM_ROUTE_N`、`FOGSIM_ROUTE_X`、`FOGSIM_ROUTE_Y`、`FOGSIM_ROUTE_LENGTH_M` 等符号。这个功能主要面向灰度赛道图（路面约 205、背景约 240、边界约 25 到 35），在网页上传的普通图片上效果取决于图片本身。

## 相机后处理

原始画面来自 `car_bridge`。处理顺序大致是：先检查相机所在位置是否落在某个 `fog_polygons` 凸多边形里，如果在，就直接输出整帧纯白；否则按 envconfig 叠加距离雾和曝光、模糊、噪声、丢帧等扰动，最后按 `CAM_INIT` 的分辨率、灰度或彩色以及质量设置输出 JPEG。

Free View 来自独立相机，不经过这些雾和图像扰动。

## 会话启动与共享状态

`session.py` 会创建 `/dev/shm/fogsim/<sid>/state.bin`，准备世界文件，选择渲染器，然后在 Xvfb 下启动 Webots 和后处理线程。渲染器支持 `auto`、`hardware` 和 `software`；`auto` 模式下如果硬件渲染不可用会回退到软件渲染，并在 `session.json` 和日志里记录原因。

共享内存采用双缓冲帧槽，写新帧不会阻塞读取方。布局定义在 `controllers/common/state_buffer.h`，Python 侧的读写封装在 `state.py`。
