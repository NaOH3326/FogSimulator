from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from portal.app import create_app
from portal.generators import create_route_from_form
from portal.validation import ValidationError
from portal.worlds import list_worlds, load_world_route, validate_route_data
from worker.routegen import (
    RouteError, parse_waypoints, plan_route, render_route_header,
    render_route_preview,
)

ROOT = Path(__file__).resolve().parents[1]

RING_WPS = [[0.65, 0.65], [3.35, 0.65], [3.35, 2.35], [0.65, 2.35]]


def _make_ring_world(root: Path, name: str = "ring") -> Path:
    d = root / "worlds" / name
    d.mkdir(parents=True, exist_ok=True)
    img = np.full((300, 400), 240, dtype=np.uint8)
    img[40:260, 40:360] = 205
    img[90:210, 90:310] = 240
    assert cv2.imwrite(str(d / "track.png"), img)
    world = {
        "schema_version": 1,
        "id": name,
        "track": {
            "image": "track.png",
            "width_m": 4.0,
            "height_m": 3.0,
            "lane_width_m": 0.5,
            "start": {"x": 0.65, "y": 0.65, "yaw_rad": 0.0},
            "finish": {"x": 0.65, "y": 0.65, "radius_m": 0.2},
            "fog_polygons": [],
        },
        "obstacles": [],
    }
    (d / "world.json").write_text(json.dumps(world), encoding="utf-8")
    return d


def test_plan_route_on_ring_track(tmp_path):
    d = _make_ring_world(tmp_path)
    world = json.loads((d / "world.json").read_text())
    route = plan_route(d / "track.png", world, RING_WPS)
    validate_route_data(route, world=world)
    assert route["closed"] is True
    assert 7.0 < route["length_m"] < 9.5
    assert len(route["points"]) > 100
    assert route["waypoints"] == [[0.65, 0.65], [3.35, 0.65],
                                 [3.35, 2.35], [0.65, 2.35]]
    assert route["stats"]["min_road_clearance_m"] > 0.1
    assert route["warnings"] == []
    assert route["points"][0] == pytest.approx([0.65, 0.65], abs=0.03)
    # Every point stays inside the field.
    pts = np.array(route["points"], dtype=float)
    assert pts[:, 0].min() >= 0 and pts[:, 0].max() <= 4.0
    assert pts[:, 1].min() >= 0 and pts[:, 1].max() <= 3.0

    png = render_route_preview(d / "track.png", world, route)
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    assert img is not None and img.shape[:2] == (300, 400)


def test_route_input_errors(tmp_path):
    d = _make_ring_world(tmp_path)
    world = json.loads((d / "world.json").read_text())
    with pytest.raises(RouteError):
        parse_waypoints([[0.65, 0.65]], 4.0, 3.0)
    with pytest.raises(RouteError):
        parse_waypoints([[5.0, 0.5], [1.0, 1.0]], 4.0, 3.0)
    with pytest.raises(RouteError):
        parse_waypoints("not a list", 4.0, 3.0)
    # Waypoint in the infield hole is not on the drivable track.
    with pytest.raises(RouteError):
        plan_route(d / "track.png", world, [[0.65, 0.65], [2.0, 1.5]])
    with pytest.raises(ValidationError):
        create_route_from_form(tmp_path, "ring", "not json")
    with pytest.raises(ValidationError):
        create_route_from_form(tmp_path, "nope", json.dumps(RING_WPS))


def test_create_route_from_form_saves_and_lists(tmp_path):
    d = _make_ring_world(tmp_path)
    worlds_root = tmp_path / "worlds"
    route = create_route_from_form(worlds_root, "ring", json.dumps(RING_WPS))
    assert route["id"] == "ring"
    saved = load_world_route(d)
    assert saved is not None and saved["length_m"] == route["length_m"]
    items = list_worlds(worlds_root)
    ring = next(w for w in items if w["name"] == "ring")
    assert ring["route"]["points"] == len(route["points"])
    assert ring["route"]["length_m"] == route["length_m"]


def test_route_header_render_and_compile(tmp_path):
    d = _make_ring_world(tmp_path)
    world = json.loads((d / "world.json").read_text())
    route = plan_route(d / "track.png", world, RING_WPS)
    header = render_route_header(route, name="ring")
    assert "#define FOGSIM_ROUTE_NAME \"ring\"" in header
    assert "#define FOGSIM_ROUTE_N " in header
    assert "FOGSIM_ROUTE_X[FOGSIM_ROUTE_N]" in header
    assert "FOGSIM_ROUTE_Y[FOGSIM_ROUTE_N]" in header
    assert "FOGSIM_ROUTE_LENGTH_M" in header
    assert "#ifndef FOGSIM_ROUTE_RING_H" in header
    header_path = tmp_path / "ring_route.h"
    header_path.write_text(header, encoding="utf-8")

    out = tmp_path / "lap_demo"
    r = subprocess.run([
        "gcc", "-std=c99", "-O2", "-Wall", "-Wextra",
        "-I", str(tmp_path),
        '-DFOGSIM_ROUTE_HEADER="ring_route.h"',
        "-DC_API_BACKEND_SIM",
        "-I", str(ROOT / "user" / "api" / "c_api"),
        "-I", str(ROOT / "user" / "api" / "sim_api"),
        str(ROOT / "user" / "examples" / "c" / "lap_demo.c"),
        str(ROOT / "user" / "api" / "c_api" / "sim" / "c_api_sim.c"),
        str(ROOT / "user" / "api" / "sim_api" / "sim_api.c"),
        "-pthread",
        "-o", str(out), "-lm",
    ], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not r.stderr.strip(), r.stderr
    assert out.exists()

    with pytest.raises(RouteError):
        render_route_header({"points": []}, name="bad")


def test_route_portal_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_API_PORT", "0")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(tmp_path / "shm"))
    monkeypatch.setenv("FOGSIM_SEED_SAMPLES", "0")
    data = tmp_path / "data"
    d = _make_ring_world(data)
    (data / "vehicles").mkdir(parents=True, exist_ok=True)
    app = create_app(data_dir=str(data))
    with TestClient(app, follow_redirects=False) as client:
        client.post("/login", data={"password": "pw"})
        page = client.get("/worlds")
        assert page.status_code == 200
        assert 'id="rg-panel"' in page.text
        assert "/static/routegen.js" in page.text
        assert client.get("/static/routegen.js").status_code == 200
        assert "/worlds/ring/route" in page.text

        r = client.post("/worlds/ring/route", data={"waypoints": json.dumps(RING_WPS)})
        assert r.status_code == 303
        assert r.headers["location"] == "/worlds?route=ring"
        assert (d / "route.json").is_file()
        page = client.get("/worlds?route=ring")
        assert page.status_code == 200
        assert 'id="rg-panel" open' in page.text
        assert "/worlds/ring/route.png" in page.text
        assert "/worlds/ring/route.json" in page.text

        rj = client.get("/worlds/ring/route.json")
        assert rj.status_code == 200
        body = rj.json()
        assert body["closed"] is True and len(body["points"]) > 100
        rp = client.get("/worlds/ring/route.png")
        assert rp.status_code == 200
        img = cv2.imdecode(np.frombuffer(rp.content, np.uint8), cv2.IMREAD_COLOR)
        assert img is not None and img.shape[:2] == (300, 400)
        rh = client.get("/worlds/ring/route.h")
        assert rh.status_code == 200
        assert "ring_route.h" in rh.headers.get("content-disposition", "")
        assert "#define FOGSIM_ROUTE_N " in rh.text
        assert "FOGSIM_ROUTE_X[FOGSIM_ROUTE_N]" in rh.text
        assert "/worlds/ring/route.h" in page.text
        assert "生成头文件" in page.text
        assert client.get("/worlds/nope/route.h").status_code == 404

        bad = client.post("/worlds/ring/route", data={"waypoints": "[[0.65, 0.65]]"})
        assert bad.status_code == 400
        assert 'id="rg-panel" open' in bad.text
        nope = client.post("/worlds/nope/route", data={"waypoints": json.dumps(RING_WPS)})
        assert nope.status_code == 404
        assert client.get("/worlds/ring/route.json").status_code == 200
