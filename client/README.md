# FogSim Client（兼容入口）

正式的下位机 SDK 已迁移到 **`user/`**：

- `user/fogsim_api.h` — C99 单头文件、POSIX、零外部依赖（协议 v2）
- `user/fogsim_api.py` — Python 标准库镜像
- `user/README.md` — 完整协议、`cam_init`、可选 `PUT_PROC` 回传与示例
- `user/stb_image.h` — C 示例 JPEG 解码

本目录的 `fogsim_client.h` / `fogsim_client.py` 现在是兼容 shim，会转发到
`user/fogsim_api`，旧工程无需立即改 import，但会使用协议 v2（旧 v1 服务器
不再兼容）。

## 协议 v2 要点

- TCP `31000`，帧 `[u8 type][u8 rsv×3][u32 len][payload]`；`HELLO` 必须
  `proto_ver=2`（v1 返回 `BAD_VERSION`）。
- `GET_FB` 返回 **24 字节 packed 头 + JPEG**（`format=1`、`mode`、`quality`）；
  这是真实相机画面，不含 OSD/白雾块/调试叠层。
- `CAM_INIT(width, height, gray, quality)` 配置输出分辨率/灰度/JPEG 质量
  （保持宽高比，详见 `user/README.md`）。
- `PUT_PROC` 为可选回传：下位机处理后的 JPEG（二值化/搜线可视化等）推回后
  在 Web “下位机回传 / Algo View” 显示；超时或断连显示 NO SIGNAL。
- `SET_SERVO` / `SET_MOTORSPEED` 无 ack；错误仍通过 `ERROR` 帧异步返回。

## 示例

C 示例（解码 JPEG 需要 `-lm`）：

```bash
gcc -O2 -std=c99 -Wall -Wextra client/examples/line_follow.c -o line_follow -lm
./line_follow <host> 31000 <token>

# 完整赛道跑圈 C99 版（默认走内嵌 39.2 m 复杂路线；--local 退回局部相机跟踪）
gcc -O2 -std=c99 -Wall -Wextra client/examples/lap_demo.c -o lap_demo -lm
./lap_demo <host> 31000 <token> --speed 2.0 --timeout 45
./lap_demo <host> 31000 <token> --local --speed 1.5 --timeout 30
```

Python 示例（JPEG 解码使用 `opencv-python`/`numpy`）：

```bash
python3 client/examples/line_follow.py <host> 31000 <token>
python3 client/examples/lap_demo.py <host> 31000 <token>
# options: --speed 0.55 --max-servo 40 --timeout 90 --debug
```

`line_follow.py` 会调用 `cam_init(320, 180)` 并把二值化结果通过 `PUT_PROC`
推送用于 Algo View 调试；`lap_demo.py` 调用 `cam_init(640, 360)` 并在
`national2025` 上跑完一圈。

完整中文说明见仓库根目录 `README.md` 与 `user/README.md`。
