"""2D obstacle geometry helpers shared by validators and route planning."""

from __future__ import annotations

import math
from typing import Any, Dict

CIRCLE_OBSTACLES = ("barrel", "pedestrian")


def point_in_obstacle(ob: Dict[str, Any], x: float, y: float) -> bool:
    ox, oy = float(ob["x"]), float(ob["y"])
    if ob.get("type") in CIRCLE_OBSTACLES:
        r = float(ob["diameter_m"]) / 2.0
        return (x - ox) ** 2 + (y - oy) ** 2 <= r * r + 1e-12
    if ob.get("type") == "box":
        sx, sy = float(ob["size_m"][0]), float(ob["size_m"][1])
        yaw = float(ob.get("yaw_rad", 0.0))
        c, s = math.cos(-yaw), math.sin(-yaw)
        lx = c * (x - ox) - s * (y - oy)
        ly = s * (x - ox) + c * (y - oy)
        return abs(lx) <= sx / 2.0 + 1e-12 and abs(ly) <= sy / 2.0 + 1e-12
    return False


def obstacle_footprint_inside(ob: Dict[str, Any], width: float, height: float) -> bool:
    x, y = float(ob["x"]), float(ob["y"])
    if ob.get("type") in CIRCLE_OBSTACLES:
        r = float(ob["diameter_m"]) / 2.0
        return (x - r >= -1e-9 and x + r <= width + 1e-9
                and y - r >= -1e-9 and y + r <= height + 1e-9)
    sx, sy = float(ob["size_m"][0]), float(ob["size_m"][1])
    yaw = float(ob.get("yaw_rad", 0.0))
    c, s = math.cos(yaw), math.sin(yaw)
    for lx in (-sx / 2.0, sx / 2.0):
        for ly in (-sy / 2.0, sy / 2.0):
            px = x + c * lx - s * ly
            py = y + s * lx + c * ly
            if px < -1e-9 or px > width + 1e-9 or py < -1e-9 or py > height + 1e-9:
                return False
    return True
