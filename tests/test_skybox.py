from __future__ import annotations

import cv2
import numpy as np
import pytest

from worker import qr, skybox


def test_skybox_render_themes():
    stars = skybox.render_skybox("stars", size=64)
    assert set(stars.keys()) == set(skybox.SKYBOX_FACES)
    for arr in stars.values():
        assert arr.shape == (64, 64, 3) and arr.dtype == np.uint8
        assert arr.max() > 20  # starfield is not pitch black
    stars2 = skybox.render_skybox("stars", size=64)
    assert all(np.array_equal(stars[k], stars2[k]) for k in stars)
    solar = skybox.render_skybox("solar_system", size=64)
    assert any(not np.array_equal(stars[k], solar[k]) for k in stars)
    assert solar["front"].mean() > 0
    with pytest.raises(ValueError):
        skybox.render_skybox("default", size=16)


def test_skybox_ensure_writes_and_reuses(tmp_path):
    out = tmp_path / "sky"
    paths = skybox.ensure_skybox("stars", out, size=48)
    assert set(paths.keys()) == set(skybox.SKYBOX_FACES)
    for p in paths.values():
        assert p.is_file() and p.stat().st_size > 0
        img = cv2.imread(str(p))
        assert img is not None and img.shape[:2] == (48, 48)
    mtime = paths["front"].stat().st_mtime_ns
    paths2 = skybox.ensure_skybox("stars", out, size=48)
    assert paths2["front"].stat().st_mtime_ns == mtime
    with pytest.raises(ValueError):
        skybox.ensure_skybox("default", out)


def test_qr_generation_decodes(tmp_path):
    img = qr.make_qr_image("fogsim-qr-01", size=512)
    assert img.shape == (512, 512) and img.dtype == np.uint8
    img = cv2.copyMakeBorder(img, 32, 32, 32, 32, cv2.BORDER_CONSTANT, value=255)
    value, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
    assert value == "fogsim-qr-01"
    p = qr.write_qr_image("hello world", tmp_path / "q.png")
    assert p.is_file()
    png = qr.qr_png_bytes("abc")
    assert png.startswith(b"\x89PNG")
    with pytest.raises(ValueError):
        qr.make_qr_image("")
    with pytest.raises(ValueError):
        qr.make_qr_image("x" * (qr.MAX_QR_CONTENT_BYTES + 1))


def test_generate_world_qr_images(tmp_path):
    world = {"qr_codes": [
        {"id": "qr1", "content": "alpha", "x": 1, "y": 1, "size_m": 0.2,
         "height_m": 0.2, "yaw_rad": 0.0},
        {"id": "qr two", "content": "beta", "x": 2, "y": 1, "size_m": 0.2,
         "height_m": 0.2, "yaw_rad": 0.0},
    ]}
    items = qr.generate_world_qr_images(world, tmp_path / "qr")
    assert len(items) == 2
    assert items[0]["image_path"].endswith("qr1.png")
    assert items[1]["image_path"].endswith("qr_two.png")
