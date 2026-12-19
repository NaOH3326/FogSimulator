# controllers/ — C++ 控制器

两个 Webots 控制器，只读写 `state.bin` 与 `scene.txt`，不进行网络通信。

## 目录

- `car_bridge/main.cpp`：车辆驱动、相机与 IMU 采集。
- `freecam/main.cpp`：自由相机、仿真暂停、车辆复位、行人移动与碰撞。
- `common/scene_text.hpp`：解析 `scene.txt`。
- `common/frames.hpp`、`common/models.hpp`：坐标变换、执行器模型与阿克曼几何。
- `common/state_buffer.h`：共享内存布局，对应 `core/state.py`。

控制器由 `docker/build_controllers.sh` 编译，会话启动时由 `worker/worldgen.py` 复制到会话目录。

## scene.txt

`worker/worldgen.py` 将 World 和 Vehicle 配置合并成 `scene.txt`：

| 行 | 含义 |
| --- | --- |
| `state_path`、`size`、`start` | 共享内存路径、场地尺寸和起点 |
| `servo_calib`、`servo ...` | 舵机标定与执行器参数 |
| `motor ...` | 电机、轮径、转向限幅、轴距和轮距 |
| `camera ...`、`camera_mount ...`、`freecam ...` | 相机与自由相机配置 |
| `imu_noise ...`、`imu_seed ...` | 车辆 IMU 基线与随机种子 |
| `env_imu ...` | envconfig 的 IMU 扰动参数 |
| `fogpoly ...`、`obstacle ...` | 雾区与障碍物信息 |
| `pedestrian ...`、`motion ...` | 行人节点、路径模式、速度和路径点 |

## 坐标

- 世界使用 EUN，Y 向上；赛道 `(x, y)` 对应 Webots `(x, 0, -y)`。
- 车辆使用 FLU，`x` 向前、`y` 向左、`z` 向上，`yaw=0` 朝向 `+X`，正 yaw 左转。
- 相机画面左边对应车辆左边，上边对应车辆上方。
- `servo_deg > 0` 左转，电机正数前进；静止时 IMU `z` 轴加速度约 `+9.81`。

共享内存字段见 `common/state_buffer.h` 和 `core/state.py`。
