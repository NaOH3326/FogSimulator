#!/usr/bin/env python3
"""Standalone FogSim lap demo.

Connects to the fixed-port TCP API (protocol v2), requests a 640x360 JPEG camera
stream via cam_init, decodes it with OpenCV, follows the track lane boundaries
and stops after detecting the start/finish zebra again (one full lap).

Usage:
  python3 client/examples/lap_demo.py <host> <port> <token> [options]
Options:
  --speed MPS      target speed (default 0.55)
  --max-servo DEG  steering clamp in servo degrees (default 40)
  --timeout SEC    give up after this many seconds (default 90)
  --debug          print per-frame lane diagnostics
"""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fogsim_client import (  # noqa: E402
    ERR_NO_FRAME, ERR_NOT_READY, FogSimClient, FogSimError,
)


@dataclass
class LaneObservation:
    center_px: Optional[float]
    error: Optional[float]          # normalized [-1, 1], +right of image center
    finish_score: float             # 0..1 dark coverage inside the lane
    dark_rows: int
    rows_used: int


def _runs(cols: List[int], gap: int = 6) -> List[Tuple[int, int]]:
    """Group sampled columns into contiguous pixel runs (bridge small gaps)."""
    if not cols:
        return []
    out: List[Tuple[int, int]] = []
    start = prev = cols[0]
    for x in cols[1:]:
        if x - prev <= gap:
            prev = x
        else:
            out.append((start, prev))
            start = prev = x
    out.append((start, prev))
    return out


def analyze_lane(pixels: bytes, width: int, height: int, *,
                 dark_thresh: int = 120, roi_lo: float = 0.62,
                 roi_hi: float = 0.88, row_step: int = 4,
                 col_step: int = 2) -> LaneObservation:
    """Find the lane center and start/finish zebra signal in an RGB888 frame.

    The rendered track has three easy-to-separate classes:
      * road band: grey-bluish ~RGB(166,173,181), grey 155..187, B-R < 35
      * off-track: bright neutral grey ~RGB(186,193,201), grey ~193
      * boundary lines / zebra: dark grey < 120
    Per row we take the longest road run's midpoint, which keeps working on
    tight corners where only one boundary line is visible. The zebra adds
    dark bars *inside* the lane; its interior dark coverage is the lap trigger.
    """
    y0 = max(0, min(height - 1, int(height * roi_lo)))
    y1 = max(y0 + 1, min(height, int(height * roi_hi)))
    xs_all = list(range(0, width, col_step))
    centers: List[Tuple[float, float]] = []  # (x, weight); far rows weigh more
    finish_best = 0.0
    dark_rows = 0
    rows_used = 0
    for y in range(y0, y1, row_step):
        row_off = y * width * 3
        dark_cols: List[int] = []
        road_cols: List[int] = []
        for x in xs_all:
            off = row_off + x * 3
            r, g, b = pixels[off], pixels[off + 1], pixels[off + 2]
            gray = (r + g + b) // 3
            if gray < dark_thresh:
                dark_cols.append(x)
            elif 155 <= gray <= 187 and (b - r) < 35:
                road_cols.append(x)
        if dark_cols:
            dark_rows += 1
        dark_runs = _runs(dark_cols)
        road_runs = _runs(road_cols, gap=6)
        if road_runs:
            s, e = max(road_runs, key=lambda ab: ab[1] - ab[0])
            if e - s >= width * 0.08:
                # Farther rows (smaller y) look ahead into upcoming corners.
                w = 1.0 + 2.0 * (y1 - y) / max(1, y1 - y0)
                centers.append(((s + e) * 0.5, w))
                rows_used += 1
        if len(dark_runs) >= 2:
            left, right = dark_runs[0], dark_runs[-1]
            inner_lo = left[1] + 4
            inner_hi = right[0] - 4
            if inner_hi > inner_lo and inner_hi - inner_lo >= width * 0.08:
                total = 0
                dark_n = 0
                for x in xs_all:
                    if inner_lo <= x < inner_hi:
                        total += 1
                        off = row_off + x * 3
                        gray = (pixels[off] + pixels[off + 1] + pixels[off + 2]) // 3
                        if gray < dark_thresh:
                            dark_n += 1
                if total:
                    finish_best = max(finish_best, dark_n / total)
    if centers:
        wsum = sum(w for _, w in centers)
        cx = sum(x * w for x, w in centers) / wsum
        error = (cx - width * 0.5) / (width * 0.5)
    else:
        cx = None
        error = None
    return LaneObservation(center_px=cx, error=error,
                           finish_score=finish_best, dark_rows=dark_rows,
                           rows_used=rows_used)


def connect_with_retry(host: str, port: int, token: str,
                       attempts: int = 60) -> FogSimClient:
    client = FogSimClient()
    for _ in range(attempts):
        try:
            client.connect(host, port, token)
            return client
        except FogSimError as exc:
            if exc.code != ERR_NOT_READY:
                raise
            time.sleep(0.5)
    raise FogSimError(ERR_NOT_READY, "NOT_READY (connect retries exhausted)")


def run_demo(host: str, port: int, token: str, *, speed: float = 0.55,
             max_servo: float = 40.0, timeout: float = 90.0,
             debug: bool = False) -> int:
    client = connect_with_retry(host, port, token)
    try:
        client.cam_init(640, 360, gray=False, quality=85)
    except FogSimError:
        pass
    t0 = time.monotonic()
    last_seq: Optional[int] = None
    armed = False
    low_frames = 0
    finish_hits = 0
    last_err = 0.0
    err_rate = 0.0
    last_t = t0
    last_log = t0
    kp = 110.0
    kd = 14.0
    lap_done = False
    try:
        while True:
            now = time.monotonic()
            if now - t0 > timeout:
                print(f"timeout after {timeout:.0f}s before finish detection",
                      file=sys.stderr)
                return 1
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
            if img.shape[1] != meta.width or img.shape[0] != meta.height:
                img = cv2.resize(img, (meta.width, meta.height))
            rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            obs = analyze_lane(rgb.tobytes(), meta.width, meta.height)
            dt = max(0.01, now - last_t)
            last_t = now

            if obs.error is None:
                # Hold the last steering direction briefly (e.g. clipped edge).
                err = max(-1.0, min(1.0, last_err))
                servo = -(kp * err + kd * err_rate)
                servo = max(-max_servo, min(max_servo, servo))
            else:
                err = max(-1.0, min(1.0, obs.error))
                raw_rate = (err - last_err) / dt
                err_rate = 0.7 * err_rate + 0.3 * raw_rate
                last_err = err
                # Lane center right of image center (+err) -> steer right (-).
                servo = -(kp * err + kd * err_rate)
                servo = max(-max_servo, min(max_servo, servo))

            # Slow down in corners (large visual error).
            target_speed = speed * (1.0 - 0.35 * min(1.0, abs(err) * 2.5))
            target_speed = max(0.28, target_speed)

            if not armed:
                if now - t0 > 0.8 and obs.finish_score < 0.12:
                    low_frames += 1
                    if low_frames >= 3:
                        armed = True
                else:
                    low_frames = 0
            else:
                if obs.finish_score > 0.28:
                    finish_hits += 1
                else:
                    finish_hits = 0
                if finish_hits >= 2 and now - t0 > 5.0:
                    lap_done = True

            client.set_servo(servo)
            client.set_motorspeed(target_speed, target_speed)

            if debug or now - last_log >= 1.0:
                last_log = now
                cx = "-" if obs.center_px is None else f"{obs.center_px:.0f}"
                print(f"t={now - t0:5.1f}s seq={meta.seq} cx={cx} "
                      f"err={err:+.3f} servo={servo:+5.1f} "
                      f"v={target_speed:.2f} fin={obs.finish_score:.2f} "
                      f"rows={obs.rows_used} armed={int(armed)}", flush=True)
            if lap_done:
                print(f"LAP COMPLETE in {now - t0:.1f}s (seq={meta.seq})",
                      flush=True)
                return 0
            time.sleep(0.03)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    finally:
        try:
            client.set_motorspeed(0.0, 0.0)
            client.set_servo(0.0)
        except Exception:
            pass
        client.close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="FogSim one-lap line follower")
    parser.add_argument("host")
    parser.add_argument("port", type=int)
    parser.add_argument("token")
    parser.add_argument("--speed", type=float, default=0.55,
                        help="target speed in m/s (default 0.55)")
    parser.add_argument("--max-servo", type=float, default=40.0,
                        help="steering clamp in servo degrees (default 40)")
    parser.add_argument("--timeout", type=float, default=90.0,
                        help="overall timeout in seconds (default 90)")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args(argv)
    try:
        return run_demo(args.host, args.port, args.token,
                        speed=args.speed, max_servo=args.max_servo,
                        timeout=args.timeout, debug=args.debug)
    except FogSimError as exc:
        print(f"FogSim error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"connection error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

