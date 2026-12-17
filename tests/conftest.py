from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from portal.sessions import SessionManager  # noqa: E402


@pytest.fixture
def shm_root(tmp_path, monkeypatch):
    p = tmp_path / "shm"
    p.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(p))
    return p


@pytest.fixture
def sample_world():
    return json.loads((ROOT / "worlds_sample" / "demo" / "world.json").read_text())


@pytest.fixture
def sample_vehicle():
    return json.loads((ROOT / "vehicles_sample" / "demo_car.json").read_text())


@pytest.fixture
def data_dir(tmp_path, sample_world, sample_vehicle):
    d = tmp_path / "data"
    (d / "worlds" / "demo").mkdir(parents=True)
    shutil.copy2(ROOT / "worlds_sample" / "demo" / "world.json", d / "worlds" / "demo" / "world.json")
    shutil.copy2(ROOT / "worlds_sample" / "demo" / "track.png", d / "worlds" / "demo" / "track.png")
    (d / "vehicles").mkdir(parents=True)
    shutil.copy2(ROOT / "vehicles_sample" / "demo_car.json", d / "vehicles" / "demo_car.json")
    return d


@pytest.fixture
def manager(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    m = SessionManager(data_dir=str(data_dir), app_root=str(ROOT))
    m.init_db()
    yield m
    m.pool.close_all()
