# controllers/ — C++ 控制器

这里有两个运行在 Webots 里的控制器：`car_bridge` 负责车控、传感器和相机采集，`freecam` 负责自由相机、暂停/恢复、复位和行人。控制器不做网络通信，只读写 `state.bin` 和 `scene.txt`。

## 目录

- `car_bridge/main.cpp`：车辆驱动与相机、IMU 采集。
- `freecam/main.cpp`：自由相机、仿真暂停、车辆复位、行人移动与碰撞。
- `common/scene_text.hpp`：解析 `scene.txt`。
- `common/frames.hpp`、`common/models.hpp`：坐标变换、舵机和电机模型、阿克曼几何。
- `common/state_buffer.h`：共享内存布局，与 `worker/state.py` 对应。

控制器由 `docker/build_controllers.sh` 编译，会话启动时 `worker/worldgen.py` 会把编译结果复制到会话目录。

## car_bridge 做了什么

它从 `state.bin` 读取下位机给出的舵机角度和目标速度，经过标定表、死区、限速和惯性环节后驱动四个车轮。前轮通过阿克曼几何得到左右不同的转角，两侧轮速也会按转向角做补偿。

IMU 输出使用车辆契约坐标系，在车辆自身的噪声和固定偏置之上叠加 envconfig 中的 IMU 扰动。相机按照配置的帧率采样 Webots Camera，把原始画面、车辆位姿、时间戳和帧序号写进共享内存，供 worker 做后续处理。收到复位请求时，车辆回到起点，模型状态和随机序列也会重置。

## freecam 做了什么

freecam 是一个 Supervisor。自由相机的目标点、距离、方位角和俯仰角保存在共享内存里，页面拖动操作会更新这些值，freecam 根据它们计算相机位姿并输出 Free View 画面。

暂停时它把仿真切到暂停模式并进入轮询，继续响应恢复、复位和相机操作；恢复后再切回正常运行模式。复位请求会立即把车辆放回起点，同时复位所有行人。

行人节点在启动时从 `scene.txt` 读入。带 `motion` 的行人按路径点移动，`loop` 是循环，`patrol` 是往返，暂停时随仿真时间一起停住。车辆碰到行人后会停止覆写位置，并给行人一个与车速相关的速度冲量，由 Webots 物理引擎完成撞倒、翻滚和滑行。每次碰撞会在会话目录的 `events.log` 里追加一行，格式类似：

```text
2026-12-18T12:49:14 collision obstacle=ped1 car_speed=0.90 pos=3.154,1.000
```

静止的行人也会参与碰撞和记录。复位之后，行人的位置、速度和碰撞标记都会恢复初始状态。

## scene.txt

`worker/worldgen.py` 会把 World 和 Vehicle 配置合并成 `scene.txt`，控制器读取其中的主要行：

| 行 | 含义 |
| --- | --- |
| `state_path`、`size`、`start` | 共享内存路径、场地尺寸和起点 |
| `servo_calib`、`servo ...` | 舵机标定表与执行器参数 |
| `motor ...` | 电机、轮径、转向限幅、轴距和轮距 |
| `camera ...`、`camera_mount ...`、`freecam ...` | 相机与自由相机配置 |
| `imu_noise ...`、`imu_seed ...` | 车辆 IMU 基线与随机种子 |
| `env_imu ...` | envconfig 的 IMU 扰动参数 |
| `fogpoly ...`、`obstacle ...` | 雾区与障碍物信息，供后处理参考 |
| `pedestrian ...`、`motion ...` | 行人节点、直径、路径模式、速度和路径点 |

## 坐标和符号

- 世界使用 EUN 坐标系，Y 向上，赛道 2D 坐标 `(x, y)` 对应 Webots 的 `(x, 0, -y)`。
- 车辆使用 FLU 坐标系，`x` 向前、`y` 向左、`z` 向上，`yaw=0` 朝 Webots `+X`，正 yaw 左转。
- 相机画面的左边对应车辆左边，上边对应车辆上方。
- `servo_deg > 0` 表示左转，电机输入正数表示前进；静止时 IMU 的 `z` 轴加速度约为 `+9.81`。

更完整的共享内存字段可以看 `common/state_buffer.h` 和 `worker/state.py`。
