from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from portal.envconfigs import (
    builder_schema, create_envconfig_from_form, delete_envconfig, envconfig_from_form,
    list_envconfigs, upload_envconfig, validate_envconfig_data,
)
from portal.validation import ValidationError
from worker import worldgen
from core.envconfig import (
    IDEAL, ideal_envconfig, resolve_envconfig, validate_envconfig,
)
from worker.postproc import (
    PostProcessor, apply_camera_env, apply_camera_fog, bgra_to_rgb, camera_fogged,
    encode_camera_fb, point_in_convex_polygon, process_raw_frame,
)
from core.state import (
    FB_CAPACITY, FMT_JPEG, FMT_RGB888, MODE_GRAY, Frame, FrameMeta, StateBuffer,
)

ROOT = Path(__file__).resolve().parents[1]


def _foggy():
    return json.loads(
        (ROOT / "samples" / "envconfigs" / "foggy_demo.json").read_text())


def test_envconfig_validation_and_resolution():
    data = _foggy()
    assert validate_envconfig(data) == []
    validate_envconfig_data(data, name="foggy_demo")
    resolved = resolve_envconfig(data)
    assert resolved["fog"]["visibility_m"] == 4.5
    assert resolved["camera"]["jpeg_quality_cap"] == 80
    assert resolved["imu"]["latency_ms"] == 0.0
    ideal = ideal_envconfig()
    assert ideal["fog"]["enabled"] is False
    assert ideal["camera"]["noise_gaussian_sigma"] == 0.0
    assert ideal["camera"]["jpeg_quality_cap"] == 100
    assert ideal["imu"]["scale_error"] == [1.0] * 6
    merged = resolve_envconfig({"camera": {"noise_gaussian_sigma": 2.0}})
    assert merged["camera"]["noise_gaussian_sigma"] == 2.0
    assert merged["camera"]["jpeg_quality_cap"] == 100

    bad = copy.deepcopy(data)
    bad["unknown"] = 1
    assert any("unknown field" in e for e in validate_envconfig(bad))
    bad = copy.deepcopy(data)
    bad["schema_version"] = 2
    assert any("schema_version" in e for e in validate_envconfig(bad))
    bad = copy.deepcopy(data)
    bad["id"] = "other"
    assert any("equal envconfig name" in e for e in validate_envconfig(bad, name="foggy_demo"))
    zero_vis = copy.deepcopy(data)
    zero_vis["fog"]["visibility_m"] = 0
    assert validate_envconfig(zero_vis) == []
    bad = copy.deepcopy(data)
    bad["fog"]["visibility_m"] = -1
    assert any("visibility_m" in e for e in validate_envconfig(bad))
    bad = copy.deepcopy(data)
    bad["fog"]["color_rgb"] = [1, 2, 300]
    assert any("color_rgb" in e for e in validate_envconfig(bad))
    bad = copy.deepcopy(data)
    bad["camera"]["jpeg_quality_cap"] = 101
    assert any("jpeg_quality_cap" in e for e in validate_envconfig(bad))
    bad = copy.deepcopy(data)
    bad["camera"]["salt_pepper_prob"] = 1.5
    assert any("salt_pepper_prob" in e for e in validate_envconfig(bad))
    bad = copy.deepcopy(data)
    bad["imu"]["scale_error"] = [1.0, 1.0]
    assert any("scale_error" in e for e in validate_envconfig(bad))
    bad = copy.deepcopy(data)
    bad["imu"]["extra_field"] = 1
    assert any("imu.extra_field" in e for e in validate_envconfig(bad))


def test_envconfig_upload_and_listing(tmp_path):
    data = _foggy()
    dest = upload_envconfig(tmp_path, "foggy_demo", json.dumps(data).encode())
    assert dest == tmp_path / "foggy_demo.json"
    items = list_envconfigs(tmp_path)
    assert len(items) == 1 and items[0]["name"] == "foggy_demo" and items[0]["valid"]
    assert items[0]["description"] == data["description"]
    with pytest.raises(ValidationError):
        upload_envconfig(tmp_path, "foggy_demo", json.dumps(data).encode())
    upload_envconfig(tmp_path, "foggy_demo", json.dumps(data).encode(), overwrite=True)
    with pytest.raises(ValidationError):
        upload_envconfig(tmp_path, "bad", b'{"schema_version": 1, "id": "bad", "fog": {"enabled": "yes"}}')
    with pytest.raises(ValidationError):
        upload_envconfig(tmp_path, "..", json.dumps(data).encode())
    assert not list(tmp_path.glob(".*tmp*"))
    delete_envconfig(tmp_path, "foggy_demo")
    assert list_envconfigs(tmp_path) == []
    with pytest.raises(ValidationError):
        delete_envconfig(tmp_path, "foggy_demo")


def test_worldgen_envconfig_fog_lighting_and_scene(sample_world, sample_vehicle):
    env = resolve_envconfig(_foggy())
    wbt = worldgen.build_world_wbt(
        sample_world, sample_vehicle, "/tmp/track.png", "/tmp/sid",
        "/dev/shm/fogsim/x/state.bin", envconfig=env)
    # Fog is applied in postproc to the onboard camera only so Free View
    # stays clear; no global Webots Fog node in the world.
    assert "Fog {" not in wbt
    assert 'fogType "EXPONENTIAL2"' not in wbt
    assert "skyColor [ 0.5 0.58 0.7 ]" in wbt
    assert "intensity 0.75" in wbt
    assert "wheelbase 0.132 track 0.153" in "\n".join(
        worldgen.build_scene_text(
            sample_world, sample_vehicle, "/dev/shm/fogsim/x/state.bin",
            envconfig=env).splitlines()[:8])
    scene = worldgen.build_scene_text(
        sample_world, sample_vehicle, "/dev/shm/fogsim/x/state.bin", envconfig=env)
    assert ("env_imu extra_accel 0.05 extra_gyro 0.01 dropout 0 seed 2025 "
            "scale 1.01 0.99 1.02 1.01 0.99 1 "
            "walk 0.005 0.005 0.005 0.001 0.001 0.001") in scene

def test_camera_fog_affects_distance_not_freeview(sample_vehicle):
    # Fake camera scene: dark image; far (top) pixels should approach fog color,
    # near (bottom) pixels should stay close to the original dark value.
    rgb = np.full((180, 320, 3), 40, dtype=np.uint8)
    env = resolve_envconfig({
        "fog": {"enabled": True, "visibility_m": 3.0,
                "color_rgb": [220, 230, 240], "fog_type": "EXPONENTIAL2"}})
    out = apply_camera_fog(rgb, env, sample_vehicle)
    assert out.shape == rgb.shape
    top = out[0, 160].astype(int)
    bottom = out[-1, 160].astype(int)
    assert int(top.mean()) > 180, top
    assert int(bottom.mean()) < 100, bottom
    assert int(top.mean()) > int(bottom.mean())
    # Deterministic.
    assert np.array_equal(out, apply_camera_fog(rgb, env, sample_vehicle))
    # LINEAR/EXPONENTIAL also work; disabled fog is a no-op.
    for kind in ("LINEAR", "EXPONENTIAL"):
        e2 = copy.deepcopy(env)
        e2["fog"]["fog_type"] = kind
        o2 = apply_camera_fog(rgb, e2, sample_vehicle)
        assert o2.shape == rgb.shape
    off = resolve_envconfig({})
    off_out = apply_camera_fog(rgb, off, sample_vehicle)
    assert np.array_equal(off_out, rgb)
    zero = resolve_envconfig({
        "fog": {"enabled": True, "visibility_m": 0,
                "color_rgb": [220, 230, 240], "fog_type": "EXPONENTIAL2"}})
    assert np.array_equal(apply_camera_fog(rgb, zero, sample_vehicle),
                          np.full_like(rgb, [220, 230, 240]))
    # Fog applies only inside world track.fog_polygons.
    zone = {"track": {"fog_polygons": [[[-1, -1], [1, -1], [1, 1], [-1, 1]]]}}
    raw = Frame(FrameMeta(epoch=0, seq=1, width=16, height=12, valid=1),
                bytes([20, 20, 20, 255]) * (16 * 12))
    fogged = process_raw_frame(raw, zone, sample_vehicle, envconfig=env)
    assert fogged is not None and int(fogged.mean()) > 20
    clear = process_raw_frame(raw, {"track": {"fog_polygons": []}},
                              sample_vehicle, envconfig=env)
    assert clear is not None and int(clear.mean()) == 20


def test_envconfig_builder_form_roundtrip(tmp_path):
    schema = builder_schema()
    assert [s["section"] for s in schema] == ["fog", "lighting", "camera", "imu"]
    assert any(f["kind"] == "num" for s in schema for f in s["fields"])
    vis_field = next(f for s in schema for f in s["fields"] if f["key"] == "visibility_m")
    assert vis_field["min"] == 0.0
    # Builder metadata must cover exactly the envconfig schema fields.
    for section in schema:
        want = set(IDEAL[section["section"]])
        got = {f["key"] for f in section["fields"]}
        assert got == want, (section["section"], got ^ want)
    form = {
        "name": "my_fog", "description": "builder test", "seed": "42",
        "fog.enabled": "1", "fog.visibility_m": "3.5", "fog.fog_type": "LINEAR",
        "fog.color_rgb.0": "210", "fog.color_rgb.1": "220", "fog.color_rgb.2": "230",
        "camera.noise_gaussian_sigma": "6.0", "camera.jpeg_quality_cap": "75",
        "imu.scale_error.5": "0.95", "imu.bias_walk_gyro.2": "0.02",
    }
    cfg = envconfig_from_form(form)
    assert cfg["id"] == "my_fog" and cfg["seed"] == 42
    assert cfg["description"] == "builder test"
    assert cfg["fog"]["enabled"] is True
    assert cfg["fog"]["visibility_m"] == 3.5
    assert cfg["fog"]["fog_type"] == "LINEAR"
    assert cfg["fog"]["color_rgb"] == [210, 220, 230]
    assert cfg["camera"]["noise_gaussian_sigma"] == 6.0
    assert cfg["camera"]["jpeg_quality_cap"] == 75
    assert isinstance(cfg["camera"]["jpeg_quality_cap"], int)
    assert cfg["camera"]["gamma"] == 1.0  # untouched field keeps ideal default
    assert cfg["imu"]["scale_error"][5] == 0.95
    assert cfg["imu"]["scale_error"][0] == 1.0
    assert cfg["imu"]["bias_walk_gyro"] == [0.0, 0.0, 0.02]

    dest = create_envconfig_from_form(tmp_path, form)
    assert dest == tmp_path / "my_fog.json"
    saved = json.loads(dest.read_text())
    assert saved["fog"]["visibility_m"] == 3.5 and saved["id"] == "my_fog"

    zero_vis = envconfig_from_form(dict(form, **{"fog.visibility_m": "0"}))
    assert zero_vis["fog"]["visibility_m"] == 0.0
    bad = dict(form, **{"fog.visibility_m": "-1"})
    with pytest.raises(ValidationError):
        envconfig_from_form(bad)
    bad = dict(form, **{"fog.fog_type": "BOGUS"})
    with pytest.raises(ValidationError):
        envconfig_from_form(bad)
    bad = dict(form, **{"camera.jpeg_quality_cap": "3.5"})
    with pytest.raises(ValidationError):
        envconfig_from_form(bad)
    bad = dict(form, **{"imu.extra_accel_noise": "not-a-number"})
    with pytest.raises(ValidationError):
        envconfig_from_form(bad)
    bad = dict(form, name="..")
    with pytest.raises(ValidationError):
        create_envconfig_from_form(tmp_path, bad)
    with pytest.raises(ValidationError):
        create_envconfig_from_form(tmp_path, form)  # no overwrite


def test_convex_polygon_and_fog_zones():
    poly = [[3.0, 1.0], [5.0, 1.0], [5.0, 3.0], [3.0, 3.0]]
    assert point_in_convex_polygon(poly, 4.0, 2.0)
    assert point_in_convex_polygon(poly, 3.0, 1.0)
    assert not point_in_convex_polygon(poly, 2.99, 2.0)
    assert point_in_convex_polygon(list(reversed(poly)), 4.0, 2.0)
    world = {"track": {"fog_polygons": [poly]}}
    mount = (0.0, 0.0, 0.16, 0.0)
    assert camera_fogged(world, (4.0, 2.0, 0.0), mount)
    assert not camera_fogged(world, (1.0, 2.0, 0.0), mount)
    mount2 = (0.6, 0.0, 0.16, 0.0)
    assert camera_fogged(world, (2.5, 2.0, 0.0), mount2)

    covering = [[-1, -1], [2, -1], [2, 2], [-1, 2]]
    world2 = {"track": {"fog_polygons": [covering]}}
    raw = Frame(FrameMeta(epoch=0, seq=1, capture_ns=5, width=64, height=48,
                          valid=1, pose_x=0.0, pose_y=0.0, pose_yaw=0.0),
                bytes([1, 2, 3, 255]) * (64 * 48))
    env = resolve_envconfig({
        "fog": {"enabled": True, "visibility_m": 0,
                "color_rgb": [220, 230, 240], "fog_type": "EXPONENTIAL2"}})
    out = process_raw_frame(raw, world2, None, envconfig=env)
    expected = [220, 230, 240]
    assert out[24, 32].tolist() == expected
    assert out[10, 10].tolist() == expected
    assert process_raw_frame(raw, world2, None)[24, 32].tolist() == [3, 2, 1]
    # Outside every fog polygon the real camera image is untouched.
    raw_out = Frame(FrameMeta(epoch=0, seq=2, capture_ns=6, width=64, height=48,
                              valid=1, pose_x=4.0, pose_y=3.0, pose_yaw=0.0),
                    bytes([1, 2, 3, 255]) * (64 * 48))
    out2 = process_raw_frame(raw_out, world2, None, envconfig=env)
    assert out2[24, 32].tolist() == [3, 2, 1]
    assert out2[10, 10].tolist() == [3, 2, 1]
    rgb = bgra_to_rgb(bytes([10, 20, 30, 255]) * 12, 4, 3)
    assert rgb.shape == (3, 4, 3) and rgb[0, 0].tolist() == [30, 20, 10]


def test_camera_env_disturbances_deterministic():
    rgb = np.full((12, 16, 3), 100, dtype=np.uint8)
    env = resolve_envconfig({"seed": 5, "lighting": {"exposure_ev": 1.0}})
    out = apply_camera_env(rgb, env, 0, 1, 0)
    assert out.shape == rgb.shape and int(out.min()) >= 199

    noisy = resolve_envconfig({
        "seed": 9, "camera": {"noise_gaussian_sigma": 12.0, "blur_sigma_px": 0.8}})
    a = apply_camera_env(rgb, noisy, epoch=1, seq=3, capture_ns=0)
    b = apply_camera_env(rgb, noisy, epoch=1, seq=3, capture_ns=0)
    c = apply_camera_env(rgb, noisy, epoch=1, seq=4, capture_ns=0)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)
    assert np.abs(a.astype(int) - 100).mean() > 0.5

    tinted = resolve_envconfig({"lighting": {"tint_rgb": [2.0, 0.5, 1.0]}})
    t = apply_camera_env(rgb, tinted, 0, 1, 0)
    assert tuple(int(v) for v in t[0, 0]) == (200, 50, 100)

    drop = resolve_envconfig({"camera": {"dropout_prob": 1.0}})
    assert apply_camera_env(rgb, drop, 0, 1, 0) is None
    raw = Frame(FrameMeta(epoch=0, seq=1, width=16, height=12, valid=1),
                bytes([10, 20, 30, 255]) * (16 * 12))
    assert process_raw_frame(raw, None, None, envconfig=drop) is None
    assert process_raw_frame(raw, None, None) is not None


def test_postproc_cam_init_gray_quality_cap(
        shm_root, sample_world, sample_vehicle):
    path = str(shm_root / "envcam" / "state.bin")
    buf = StateBuffer.create(path, 128, 72, free_w=16, free_h=12)
    bgra = np.zeros((72, 128, 4), dtype=np.uint8)
    bgra[..., 0] = 10
    bgra[..., 1] = np.linspace(0, 255, 128, dtype=np.uint8)[None, :]
    bgra[..., 2] = 200
    bgra[..., 3] = 255
    raw_pix = bgra.tobytes()
    env = resolve_envconfig({"seed": 3, "camera": {"jpeg_quality_cap": 60}})
    pp = PostProcessor(path, sample_world, sample_vehicle, envconfig=env)
    buf.write_cam_config_request(64, 36, MODE_GRAY, 95)
    buf.raw.write(FrameMeta(epoch=0, seq=1, capture_ns=123, valid=1,
                            pose_x=0.5, pose_y=2.0, pose_yaw=0.0), raw_pix)
    assert pp.step_once(buf) is True
    proc = buf.processed.read()
    assert proc.meta.valid == 1 and proc.meta.format == FMT_RGB888
    assert (proc.meta.width, proc.meta.height) == (128, 72)
    assert proc.pixels == bytes(bgra[..., [2, 1, 0]].reshape(-1))
    fb = buf.fb.read()
    assert fb.meta.valid == 1 and fb.meta.format == FMT_JPEG
    assert (fb.meta.width, fb.meta.height, fb.meta.mode) == (64, 36, MODE_GRAY)
    assert fb.meta.quality == 60  # min(cam_init 95, env cap 60)
    assert fb.meta.seq == 1 and fb.meta.capture_ns == 123
    decoded = cv2.imdecode(np.frombuffer(fb.pixels, dtype=np.uint8),
                           cv2.IMREAD_UNCHANGED)
    assert decoded.shape == (36, 64)
    applied = buf.read_cam_config_applied()
    assert applied[0] == buf.read_cam_config_request().req_seq
    assert applied[1:] == (64, 36, MODE_GRAY, 95, 0)
    assert pp.step_once(buf) is False

    # Switching CAM_INIT updates output config (color / smaller / q cap).
    buf.write_cam_config_request(32, 18, 0, 90)
    buf.fb.invalidate(0, 0)
    assert pp.step_once(buf) is True
    fb2 = buf.fb.read()
    assert (fb2.meta.width, fb2.meta.height, fb2.meta.mode) == (32, 18, 0)
    assert fb2.meta.quality == 60
    decoded2 = cv2.imdecode(np.frombuffer(fb2.pixels, dtype=np.uint8),
                            cv2.IMREAD_COLOR)
    assert decoded2.shape == (18, 32, 3)
    assert buf.processed.read().meta.seq == 1  # same raw frame reprocessed
    buf.close()


def test_postproc_cam_init_fps_sampling(shm_root, sample_world, sample_vehicle):
    path = str(shm_root / "envcam_fps" / "state.bin")
    buf = StateBuffer.create(path, 64, 36, free_w=8, free_h=6)
    pix = bytes([10, 20, 30, 255]) * (64 * 36)
    pp = PostProcessor(path, sample_world, sample_vehicle)
    # 10 FPS output from a 50 FPS source: only every 100 ms sim time is emitted.
    buf.write_cam_config_request(64, 36, 0, 80, 10)
    for seq, capture_ns in ((1, 0), (2, 50_000_000), (3, 100_000_000),
                            (4, 150_000_000), (5, 200_000_000)):
        buf.raw.write(FrameMeta(epoch=0, seq=seq, capture_ns=capture_ns,
                                width=64, height=36, valid=1), pix)
        assert pp.step_once(buf) is True
        fb = buf.fb.read()
        expected_seq = {1: 1, 2: 1, 3: 3, 4: 3, 5: 5}[seq]
        assert fb.meta.seq == expected_seq
    applied = buf.read_cam_config_applied()
    assert applied[1:] == (64, 36, 0, 80, 10)
    # fps=0 follows the source: every frame updates FB.
    buf.write_cam_config_request(64, 36, 0, 80, 0)
    buf.raw.write(FrameMeta(epoch=0, seq=6, capture_ns=210_000_000,
                            width=64, height=36, valid=1), pix)
    assert pp.step_once(buf) is True
    assert buf.fb.read().meta.seq == 6
    buf.close()


def test_encode_camera_fb_and_dropout(shm_root, sample_world, sample_vehicle):
    rgb = np.full((24, 48, 3), 80, dtype=np.uint8)
    jpg, w, h, mode, q = encode_camera_fb(rgb, 24, 12, MODE_GRAY, 90, 55)
    assert (w, h, mode, q) == (24, 12, MODE_GRAY, 55)
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_UNCHANGED)
    assert img.shape == (12, 24)
    assert len(jpg) <= FB_CAPACITY
    # Color fidelity: RGB input must decode to the right BGR colors.
    color = np.full((16, 16, 3), (10, 200, 30), dtype=np.uint8)  # RGB
    cjpg, *_ = encode_camera_fb(color, 16, 16, 0, 90, 100)
    dec = cv2.imdecode(np.frombuffer(cjpg, np.uint8), cv2.IMREAD_COLOR)
    assert dec[0, 0].tolist() == pytest.approx([30, 200, 10], abs=8)

    path = str(shm_root / "drop" / "state.bin")
    buf = StateBuffer.create(path, 32, 18, free_w=8, free_h=6)
    env = resolve_envconfig({"camera": {"dropout_prob": 1.0}})
    pp = PostProcessor(path, sample_world, sample_vehicle, envconfig=env)
    buf.raw.write(FrameMeta(epoch=0, seq=1, width=32, height=18, valid=1),
                  bytes([1, 2, 3, 255]) * (32 * 18))
    assert pp.step_once(buf) is False
    assert buf.processed.read().meta.valid == 0
    assert buf.fb.read().meta.valid == 0
    buf.close()


def test_scene_env_imu_parser_values(tmp_path, sample_world, sample_vehicle):
    out_bin = tmp_path / "frames_probe"
    subprocess.run([
        "g++", "-std=c++17", "-O2", "-Wall", "-Wextra",
        "-I", str(ROOT / "controllers" / "common"),
        str(ROOT / "tests" / "cpp" / "frames_probe.cpp"), "-o", str(out_bin),
    ], check=True)
    env = resolve_envconfig(_foggy())
    scene = worldgen.build_scene_text(
        sample_world, sample_vehicle, "/dev/shm/fogsim/x/state.bin",
        envconfig=env)
    scene_path = tmp_path / "scene.txt"
    scene_path.write_text(scene)
    res = subprocess.run([str(out_bin), str(scene_path)],
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert "env=0.050,0.010,0.000,2025" in res.stdout
    assert "env_scale=1.010,0.990,1.020,1.010,0.990,1.000" in res.stdout
    assert "env_walk=0.005,0.005,0.005,0.001,0.001,0.001" in res.stdout

