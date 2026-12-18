"""Procedural cubemap skyboxes for the Webots ``Background`` node.

Themes: ``stars`` (deep-space starfield + milky band) and ``solar_system``
(starfield + sun + shaded planets). ``default`` keeps the plain envconfig
``skyColor`` gradient and never touches this module.

All generation is deterministic (fixed seeds) and pure numpy/cv2 so sessions
can regenerate their skybox quickly without shipping binary assets.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Dict, Tuple

import cv2
import numpy as np

SKYBOX_THEMES = ("default", "stars", "solar_system")
SKYBOX_FACES = ("front", "back", "left", "right", "top", "bottom")
SKYBOX_SIZE = 512


def _normalize(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v)
    if n < 1e-12:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    return v / n


def _face_directions(face: str, size: int) -> np.ndarray:
    """Unit direction vectors for one cubemap face (row 0 = top)."""
    u = np.linspace(-1.0, 1.0, size, dtype=np.float32)
    v = np.linspace(1.0, -1.0, size, dtype=np.float32)  # top row = +1
    uu, vv = np.meshgrid(u, v)
    if face == "front":
        d = np.stack([uu, vv, np.ones_like(uu)], axis=-1)
    elif face == "back":
        d = np.stack([-uu, vv, -np.ones_like(uu)], axis=-1)
    elif face == "right":
        d = np.stack([np.ones_like(uu), vv, -uu], axis=-1)
    elif face == "left":
        d = np.stack([-np.ones_like(uu), vv, uu], axis=-1)
    elif face == "top":
        d = np.stack([uu, np.ones_like(uu), -vv], axis=-1)
    elif face == "bottom":
        d = np.stack([uu, -np.ones_like(uu), vv], axis=-1)
    else:  # pragma: no cover - guarded by callers
        raise ValueError(f"unknown skybox face: {face}")
    norm = np.linalg.norm(d, axis=-1, keepdims=True)
    return (d / np.maximum(norm, 1e-8)).astype(np.float32)


def _dir_to_face_uv(d: np.ndarray) -> Tuple[str, float, float]:
    """Map a unit direction back to (face, u, v) with u/v in [-1, 1]."""
    x, y, z = float(d[0]), float(d[1]), float(d[2])
    ax, ay, az = abs(x), abs(y), abs(z)
    if ax >= ay and ax >= az:
        k = 1.0 / max(ax, 1e-12)
        if x >= 0:
            return "right", -z * k, y * k
        return "left", z * k, y * k
    if ay >= ax and ay >= az:
        k = 1.0 / max(ay, 1e-12)
        if y >= 0:
            return "top", x * k, -z * k
        return "bottom", x * k, z * k
    k = 1.0 / max(az, 1e-12)
    if z >= 0:
        return "front", x * k, y * k
    return "back", -x * k, y * k


def _add_stars(faces: Dict[str, np.ndarray], dirs: Dict[str, np.ndarray],
               rng: np.random.Generator, count: int, brightness: float = 1.0,
               band_normal: np.ndarray | None = None) -> None:
    size = faces["front"].shape[0]
    raw = rng.normal(size=(count, 3))
    raw /= np.linalg.norm(raw, axis=1, keepdims=True)
    if band_normal is not None:
        dot = np.abs(raw @ band_normal)
        keep = rng.random(count) > (1.0 - np.exp(-(dot / 0.28) ** 2)) * 0.75
        raw = raw[keep]
    for d in raw:
        face, u, v = _dir_to_face_uv(d)
        col = (u + 1.0) * 0.5 * (size - 1)
        row = (1.0 - v) * 0.5 * (size - 1)
        bright = float(rng.random()) ** 2 * 0.9 + 0.1
        radius = 0.55 + 1.15 * bright
        tint = float(rng.random())
        color = np.array([0.85 + 0.15 * tint, 0.90, 1.0 - 0.15 * tint],
                         dtype=np.float32)
        amp = bright * brightness
        r = int(math.ceil(radius * 2.0))
        x0, x1 = max(0, int(col) - r), min(size, int(col) + r + 1)
        y0, y1 = max(0, int(row) - r), min(size, int(row) + r + 1)
        if x0 >= x1 or y0 >= y1:
            continue
        xs = np.arange(x0, x1, dtype=np.float32) - col
        ys = np.arange(y0, y1, dtype=np.float32) - row
        g = np.exp(-(xs[None, :] ** 2 + ys[:, None] ** 2) / (2.0 * radius * radius))
        faces[face][y0:y1, x0:x1] += (g[:, :, None] * color[None, None, :] * amp)


def _space_base(dirs: Dict[str, np.ndarray], size: int,
                band_normal: np.ndarray) -> Dict[str, np.ndarray]:
    faces: Dict[str, np.ndarray] = {}
    bottom = np.array([0.008, 0.012, 0.028], dtype=np.float32)
    top = np.array([0.022, 0.032, 0.070], dtype=np.float32)
    for name, d in dirs.items():
        t = np.clip((d[..., 1] + 1.0) * 0.5, 0.0, 1.0)[..., None]
        base = bottom[None, None, :] * (1.0 - t) + top[None, None, :] * t
        band = np.exp(-((d @ band_normal) ** 2) / (2.0 * 0.22 ** 2))[..., None]
        base = base + band * np.array([0.055, 0.060, 0.085], dtype=np.float32)
        faces[name] = np.clip(base, 0.0, 1.0).astype(np.float32)
    return faces


def _blend_planet(faces: Dict[str, np.ndarray], dirs: Dict[str, np.ndarray],
                  center: np.ndarray, ang_radius: float, color,
                  bands: float = 0.0, ring: bool = False,
                  sun_dir: np.ndarray | None = None) -> None:
    center = _normalize(np.asarray(center, dtype=np.float64))
    col = np.asarray(color, dtype=np.float32)
    up = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    e1 = np.cross(center, up)
    if np.linalg.norm(e1) < 1e-6:
        e1 = np.cross(center, np.array([1.0, 0.0, 0.0]))
    e1 = _normalize(e1)
    e2 = _normalize(np.cross(center, e1))
    light = sun_dir if sun_dir is not None else _normalize(
        center + np.array([-0.35, 0.45, 0.25]))
    light_t = np.array([float(light @ e1), float(light @ e2),
                        float(light @ center)], dtype=np.float32)
    ln = np.linalg.norm(light_t)
    if ln > 1e-8:
        light_t /= ln
    for name, d in dirs.items():
        dot = np.clip(d @ center.astype(np.float32), -1.0, 1.0)
        theta = np.arccos(dot)
        if ang_radius + 0.02 < float(theta.min()):
            continue
        px_ang = (math.pi * 0.5) / max(1, faces[name].shape[0])
        alpha = np.clip((ang_radius - theta) / (px_ang * 2.0) + 0.5, 0.0, 1.0)
        if not np.any(alpha > 0.0):
            continue
        tx = d @ e1.astype(np.float32)
        ty = d @ e2.astype(np.float32)
        scale = np.sin(max(ang_radius, 1e-3))
        nx = np.clip(tx / scale, -1.0, 1.0)
        ny = np.clip(ty / scale, -1.0, 1.0)
        nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.0, 1.0))
        shade = np.clip(0.30 + 0.85 * (nx * light_t[0] + ny * light_t[1]
                                      + nz * light_t[2]), 0.15, 1.25)
        tint = np.ones_like(nx)
        if bands > 0.0:
            tint = 1.0 + bands * np.sin(ny * 9.0 + 0.6) * 0.5
        pcol = col[None, None, :] * shade[..., None] * tint[..., None]
        faces[name] = (faces[name] * (1.0 - alpha[..., None])
                       + pcol * alpha[..., None])
        if ring:
            rdist = np.sqrt(nx * nx * 1.0 + (ny / 0.32) ** 2)
            ring_mask = (rdist > 1.15) & (rdist < 1.85) & (np.abs(ny) < 0.42)
            ralpha = np.where(ring_mask, 0.65, 0.0).astype(np.float32) * (1.0 - alpha)
            rcol = np.array([0.82, 0.74, 0.58], dtype=np.float32)
            faces[name] = (faces[name] * (1.0 - ralpha[..., None])
                           + rcol[None, None, :] * ralpha[..., None])


def render_skybox(theme: str, size: int = SKYBOX_SIZE) -> Dict[str, np.ndarray]:
    """Return ``{face: RGB uint8 array}`` for a skybox theme."""
    if theme not in ("stars", "solar_system"):
        raise ValueError(f"unsupported skybox theme: {theme}")
    dirs = {f: _face_directions(f, size) for f in SKYBOX_FACES}
    band_normal = _normalize(np.array([0.35, 0.55, 0.75]))
    rng = np.random.default_rng(20250101 if theme == "stars" else 20250202)
    faces = _space_base(dirs, size, band_normal)
    if theme == "stars":
        _add_stars(faces, dirs, rng, 1300, brightness=1.0,
                   band_normal=band_normal)
    else:
        _add_stars(faces, dirs, rng, 850, brightness=0.85,
                   band_normal=band_normal)
        sun_dir = _normalize(np.array([-0.55, 0.38, -0.74]))
        sun_col = np.array([1.0, 0.94, 0.74], dtype=np.float32)
        glow = np.array([1.0, 0.72, 0.32], dtype=np.float32)
        for name, d in dirs.items():
            dot = np.clip(d @ sun_dir.astype(np.float32), -1.0, 1.0)
            theta = np.arccos(dot)
            halo = np.exp(-(theta / 0.20) ** 2).astype(np.float32)
            disc = np.clip((0.075 - theta) / 0.004, 0.0, 1.0).astype(np.float32)
            arr = faces[name] + halo[..., None] * glow[None, None, :] * 0.55
            arr = (arr * (1.0 - disc[..., None])
                   + sun_col[None, None, :] * disc[..., None])
            faces[name] = arr
        _blend_planet(faces, dirs, np.array([0.25, 0.20, -0.95]), 0.062,
                      (0.78, 0.36, 0.22), sun_dir=sun_dir, bands=0.20)
        _blend_planet(faces, dirs, np.array([0.75, 0.28, -0.58]), 0.055,
                      (0.22, 0.42, 0.78), sun_dir=sun_dir, bands=0.06)
        _blend_planet(faces, dirs, np.array([-0.15, 0.12, 0.98]), 0.085,
                      (0.78, 0.62, 0.42), sun_dir=sun_dir, bands=0.45)
        _blend_planet(faces, dirs, np.array([-0.85, 0.18, 0.50]), 0.070,
                      (0.76, 0.68, 0.52), sun_dir=sun_dir, bands=0.10,
                      ring=True)
    out: Dict[str, np.ndarray] = {}
    for name, arr in faces.items():
        out[name] = (np.clip(arr, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    return out


def ensure_skybox(theme: str, out_dir: Path, size: int = SKYBOX_SIZE
                  ) -> Dict[str, Path]:
    """Generate (or reuse) the six cubemap PNGs for ``theme`` in ``out_dir``."""
    if theme not in ("stars", "solar_system"):
        raise ValueError(f"unsupported skybox theme: {theme}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {f: out / f"{f}.png" for f in SKYBOX_FACES}
    if all(p.is_file() and p.stat().st_size > 0 for p in paths.values()):
        return paths
    faces = render_skybox(theme, size=size)
    for name, arr in faces.items():
        bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
        cv2.imwrite(str(paths[name]), bgr)
    return paths
