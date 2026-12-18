#!/usr/bin/env python3
"""Minimal JPEG camera line-follower for FogSim (Python mirror of line_follow.c).

Pulls real camera JPEG frames with GET_FB, decodes with OpenCV, and optionally
pushes a binarized debug JPEG back with PUT_PROC for the Algo View.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from user.fogsim_api import (  # noqa: E402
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

    try:
        client.cam_init(320, 180, gray=False, quality=80)
    except FogSimError:
        pass

    last_seq = None
    try:
        while True:
            try:
                meta, jpeg = client.get_framebuffer()
            except FogSimError as exc:
                if exc.code == ERR_NO_FRAME:
                    time.sleep(0.02)
                    continue
                raise
            if last_seq is not None and meta.seq == last_seq:
                time.sleep(0.005)
                continue
            last_seq = meta.seq
            img = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                continue
            w, h = meta.width, meta.height
            if img.shape[1] != w or img.shape[0] != h:
                img = cv2.resize(img, (w, h))
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            roi = gray[h // 2:, :]
            mask = roi < 90
            # Sample every 4th pixel in x (same logic as the C example).
            xs = np.arange(0, w, 4)
            sub = mask[:, xs]
            count = int(sub.sum())
            servo = 0.0
            if count > 10:
                cx = float(xs[sub.any(axis=0)].mean()) if sub.any() else w * 0.5
                err = (cx - w * 0.5) / (w * 0.5)
                servo = max(-30.0, min(30.0, -err * 30.0))
            client.set_servo(servo)
            client.set_motorspeed(0.5, 0.5)
            # Optional debug return channel: binarized JPEG -> Algo View.
            vis = np.where(mask, 255, 0).astype(np.uint8)
            ok, enc = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
            if ok:
                client.send_processed(enc.tobytes(), width=w, height=roi.shape[0],
                                      gray=True)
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
