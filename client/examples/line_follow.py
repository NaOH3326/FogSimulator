#!/usr/bin/env python3
"""Minimal line-follower example for FogSim (Python mirror of line_follow.c)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fogsim_client import (  # noqa: E402
    ERR_NOT_READY, ERR_NO_FRAME, FogSimClient, FogSimError,
)


def main() -> int:
    if len(sys.argv) < 4:
        print("usage: line_follow.py <host> <port> <token>", file=sys.stderr)
        return 2
    host, port, token = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    client = FogSimClient()
    for _ in range(60):
        try:
            client.connect(host, port, token)
            break
        except FogSimError as exc:
            if exc.code != ERR_NOT_READY:
                print(f"connect failed: {exc}", file=sys.stderr)
                return 1
            time.sleep(0.5)
    else:
        print("connect failed after retries", file=sys.stderr)
        return 1

    last_seq = None
    try:
        while True:
            try:
                meta, pixels = client.get_framebuffer()
            except FogSimError as exc:
                if exc.code == ERR_NO_FRAME:
                    time.sleep(0.02)
                    continue
                raise
            if last_seq is not None and meta.seq == last_seq:
                time.sleep(0.005)
                continue
            last_seq = meta.seq
            w, h = meta.width, meta.height
            sum_x = 0.0
            count = 0
            for y in range(h // 2, h, 4):
                row = y * w * 3
                for x in range(0, w, 4):
                    off = row + x * 3
                    gray = (pixels[off] + pixels[off + 1] + pixels[off + 2]) // 3
                    if gray < 90:
                        sum_x += x
                        count += 1
            servo = 0.0
            if count > 10:
                cx = sum_x / count
                err = (cx - w * 0.5) / (w * 0.5)
                servo = max(-30.0, min(30.0, -err * 30.0))
            client.set_servo(servo)
            client.set_motorspeed(0.5, 0.5)
            time.sleep(0.03)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            client.set_motorspeed(0.0, 0.0)
            client.set_servo(0.0)
        except Exception:
            pass
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
