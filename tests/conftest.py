from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from portal.sessions import SessionManager  # noqa: E402

# Small synthetic world used only by the test-suite.
TEST_WORLD = {
    "schema_version": 1,
    "id": "demo",
    "track": {
        "image": "track.png",
        "width_m": 6.0,
        "height_m": 4.0,
        "start": {"x": 0.5, "y": 2.0, "yaw_rad": 0.0},
        "finish": {"x": 5.5, "y": 2.0, "radius_m": 0.3},
        "fog_polygons": [[[3.0, 1.0], [5.0, 1.0], [5.0, 3.0], [3.0, 3.0]]],
    },
    "obstacles": [
        {"id": "b1", "type": "barrel", "x": 2.35, "y": 1.55,
         "diameter_m": 0.30, "height_m": 0.50},
        {"id": "box1", "type": "box", "x": 4.1, "y": 2.6,
         "size_m": [0.4, 0.4, 0.5], "yaw_rad": 0.0},
    ],
}


@pytest.fixture
def shm_root(tmp_path, monkeypatch):
    p = tmp_path / "shm"
    p.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(p))
    return p


@pytest.fixture
def sample_world():
    return copy.deepcopy(TEST_WORLD)


@pytest.fixture
def sample_vehicle():
    return json.loads((ROOT / "samples" / "vehicles" / "demo_car.json").read_text())


@pytest.fixture
def data_dir(tmp_path, sample_world, sample_vehicle):
    d = tmp_path / "data"
    (d / "worlds" / "demo").mkdir(parents=True)
    (d / "worlds" / "demo" / "world.json").write_text(json.dumps(sample_world))
    png = cv2.imencode(".png", np.full((40, 60), 200, dtype=np.uint8))[1].tobytes()
    (d / "worlds" / "demo" / "track.png").write_bytes(png)
    (d / "vehicles").mkdir(parents=True)
    shutil.copy2(ROOT / "samples" / "vehicles" / "demo_car.json",
                 d / "vehicles" / "demo_car.json")
    return d


@pytest.fixture
def manager(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    m = SessionManager(data_dir=str(data_dir), app_root=str(ROOT))
    m.init_db()
    yield m
    m.pool.close_all()


@pytest.fixture(scope="session", autouse=True)
def sim_api_build():
    subprocess.run(["make", "-C", str(ROOT / "user" / "api" / "sim_api"), "all"],
                   check=True, capture_output=True, text=True)


@pytest.fixture(autouse=True)
def disable_external_tcp_api(monkeypatch):
    """Keep unit tests from binding the default external API port.

    Individual TCP tests override FOGSIM_TCP_API and FOGSIM_API_PORT.
    """
    monkeypatch.setenv("FOGSIM_TCP_API", "0")


@pytest.fixture(scope="session")
def sdk_dir(tmp_path_factory):
    """Stage the prebuilt SDK (headers/libs/Python wrapper) for compile tests."""
    dest = tmp_path_factory.mktemp("sdk")
    r = subprocess.run(
        ["bash", str(ROOT / "docker" / "build_sdk.sh"), str(dest)],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr
    return dest
