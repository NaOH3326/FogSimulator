"""QR code image generation for world ``qr_codes`` boards.

Uses OpenCV's built-in QR encoder (no extra dependency) and writes a crisp
512x512 PNG (module grid upscaled with nearest-neighbour + 4-module quiet zone)
that can be rendered on a Webots board texture and decoded by
``cv2.QRCodeDetector`` from camera frames.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import cv2
import numpy as np

QR_PNG_SIZE = 512
MAX_QR_CONTENT_BYTES = 300
MAX_QR_CODES = 64


def make_qr_image(content: str, size: int = QR_PNG_SIZE) -> np.ndarray:
    """Return a grayscale (0/255) QR image with a 4-module quiet zone."""
    if not isinstance(content, str) or not content:
        raise ValueError("QR content must be a non-empty string")
    if len(content.encode("utf-8")) > MAX_QR_CONTENT_BYTES:
        raise ValueError(f"QR content exceeds {MAX_QR_CONTENT_BYTES} bytes")
    encoder = cv2.QRCodeEncoder_create()
    matrix = encoder.encode(content)
    if matrix is None or matrix.size == 0:
        raise ValueError("failed to encode QR content")
    if matrix.ndim != 2:
        matrix = matrix.reshape((matrix.shape[0], -1))
    gray = np.where(matrix > 127, 255, 0).astype(np.uint8)
    gray = np.pad(gray, 4, mode="constant", constant_values=255)
    img = cv2.resize(gray, (int(size), int(size)),
                     interpolation=cv2.INTER_NEAREST)
    return img


def write_qr_image(content: str, path: Path, size: int = QR_PNG_SIZE) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img = make_qr_image(content, size=size)
    cv2.imwrite(str(path), img)
    return path


def qr_png_bytes(content: str, size: int = QR_PNG_SIZE) -> bytes:
    img = make_qr_image(content, size=size)
    ok, enc = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("failed to encode QR PNG")
    return enc.tobytes()


def qr_filename(item: Dict[str, Any]) -> str:
    raw = str(item.get("id", "qr"))
    safe = "".join(c if (c.isalnum() or c in "_-") else "_" for c in raw)
    return (safe or "qr") + ".png"


def generate_world_qr_images(world: Dict[str, Any], out_dir: Path) -> List[Dict[str, Any]]:
    """Write every ``qr_codes`` entry to ``out_dir``; return resolved items."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    resolved: List[Dict[str, Any]] = []
    for item in world.get("qr_codes", []) or []:
        content = str(item["content"])
        path = write_qr_image(content, out / qr_filename(item))
        resolved.append({**item, "image_path": str(path.resolve())})
    return resolved
