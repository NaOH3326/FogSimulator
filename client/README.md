# FogSim Client

Single-header C99 client (`fogsim_client.h`, POSIX, no external deps) and a
Python mirror (`fogsim_client.py`) for the fixed-port TCP API.

## Protocol summary

- TCP port `31000`, little-endian frames: `[u8 type][u8 rsv×3][u32 payload_len][payload]`.
- Connect, then send `HELLO(proto_ver=1, token)` and wait for empty `HELLO_OK`.
  Errors come back as `ERROR` frames with ASCII text (`BAD_TOKEN`, `NOT_READY`,
  `BUSY`, `NO_FRAME`, `BAD_LEN`, `BAD_VERSION`, `UNKNOWN_TYPE`).
- `SET_SERVO` (f32 deg) and `SET_MOTORSPEED` (f32 left, f32 right) have no ack.
- `GET_FB` returns a 24-byte packed header + RGB888 pixels (seq, width, height,
  format, capture_ns, bytes). `GET_IMU` returns 32 bytes (6 float + ts_ns).
- One connection per token at a time; reconnect works while the session runs.

## Build the C example

```bash
cd client/examples
gcc -O2 -std=c99 -Wall -Wextra -o line_follow line_follow.c
./line_follow <host> 31000 <token>
```

Python example:

```bash
python3 client/examples/line_follow.py <host> 31000 <token>
```

The token and API endpoint are shown on the web session page and in
`/s/<token>/session.json`. Both examples pace at ~30 Hz and compare `seq` to
avoid reprocessing duplicate frames because RGB888 640x480 is ~0.92 MB/frame.

## One-lap demo (`examples/lap_demo.py`)

A standalone line-following demo for the simplified `national2025` world. It
follows the road band in the camera image, slows in corners, detects the
start/finish zebra after leaving the grid and stops after one lap:

```bash
python3 client/examples/lap_demo.py <host> 31000 <token>
# options: --speed 0.55 --max-servo 40 --timeout 90 --debug
```

Verified on `national2025` + `demo_car` (~35 s for one lap at default speed).
See the repository root `README.md` for the full Chinese usage guide.
