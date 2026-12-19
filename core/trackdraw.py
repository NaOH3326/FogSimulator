"""Shared raster drawing helpers for generated track textures."""

from __future__ import annotations

import math

import cv2
import numpy as np


def draw_zebra(img: np.ndarray, x: float, y: float, heading: float,
               lane_w: float, scale: float, height_m: float) -> None:
    """Black/white zebra band across the lane at world (x, y)."""
    t = np.array([math.cos(heading), math.sin(heading)])
    nrm = np.array([-t[1], t[0]])
    p = np.array([x, y])
    band_len = min(0.28, lane_w * 0.8)
    nx, rows = 9, 2
    for row in range(rows):
        for j in range(nx):
            if (j + row) % 2 == 0:
                continue
            a = -lane_w / 2.0 + lane_w * j / nx
            b = -lane_w / 2.0 + lane_w * (j + 1) / nx
            s0 = -band_len / 2.0 + band_len * row / rows
            s1 = s0 + band_len / rows
            quad = []
            for s, q in ((s0, a), (s1, a), (s1, b), (s0, b)):
                v = p + t * s + nrm * q
                quad.append([v[0] * scale, (height_m - v[1]) * scale])
            cv2.fillConvexPoly(img, np.round(np.array(quad)).astype(np.int32), 25)
