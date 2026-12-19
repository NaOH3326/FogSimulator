from __future__ import annotations

import json

import cv2
import numpy as np
from fastapi.testclient import TestClient

from portal.app import create_app


AUTH = {"Authorization": "Bearer secret-key"}


def _png_bytes(w=120, h=80, color=(60, 120, 200)):
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = color
    return cv2.imencode(".png", img)[1].tobytes()


def _app(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_API_KEY", "secret-key")
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    return create_app(data_dir=str(data_dir))


def _world(name="apiw"):
    return {
        "schema_version": 1, "id": name, "description": "api world",
        "background": "default",
        "track": {
            "image": "track.png", "width_m": 6.0, "height_m": 4.0,
            "start": {"x": 1.0, "y": 2.0, "yaw_rad": 0.0},
            "fog_polygons": [],
        },
        "obstacles": [], "qr_codes": [],
    }


def test_world_api_crud(data_dir, shm_root, monkeypatch):
    app = _app(data_dir, shm_root, monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/v1/worlds").status_code == 401
        r = client.get("/api/v1/worlds", headers=AUTH)
        assert r.status_code == 200
        assert any(w["name"] == "demo" for w in r.json()["worlds"])
        r = client.get("/api/v1/worlds/demo", headers=AUTH)
        assert r.status_code == 200 and r.json()["has_route"] is False
        assert client.get("/api/v1/worlds/nope", headers=AUTH).status_code == 404

        r = client.post(
            "/api/v1/worlds", headers=AUTH,
            data={"name": "apiw", "world_json": json.dumps(_world())},
            files={"track_png": ("track.png", _png_bytes(), "image/png")},
        )
        assert r.status_code == 201, r.text
        assert r.json()["world"]["id"] == "apiw"
        assert client.post(
            "/api/v1/worlds", headers=AUTH,
            data={"world_json": json.dumps(_world())},
            files={"track_png": ("track.png", _png_bytes(), "image/png")},
        ).status_code == 409
        assert client.post(
            "/api/v1/worlds?overwrite=1", headers=AUTH,
            data={"world_json": json.dumps(_world())},
            files={"track_png": ("track.png", _png_bytes(), "image/png")},
        ).status_code == 201

        track = client.get("/api/v1/worlds/apiw/track.png", headers=AUTH)
        assert track.status_code == 200 and track.content.startswith(b"\x89PNG")
        assert client.get("/api/v1/worlds/apiw/route", headers=AUTH).status_code == 404

        route_path = data_dir / "worlds" / "apiw" / "route.json"
        route_path.write_text("{}")
        r = client.patch(
            "/api/v1/worlds/apiw", headers=AUTH,
            json={"description": "patched", "background": "stars",
                  "track": {"width_m": 7.0,
                            "fog_polygons": [[[1, 1], [2, 1], [2, 2], [1, 2]]]}},
        )
        assert r.status_code == 200, r.text
        world = r.json()["world"]
        assert world["description"] == "patched"
        assert world["background"] == "stars"
        assert world["track"]["width_m"] == 7.0
        assert world["track"]["start"]["x"] == 1.0
        assert len(world["track"]["fog_polygons"]) == 1
        assert not route_path.exists()
        assert client.patch(
            "/api/v1/worlds/apiw", headers=AUTH,
            json={"track": {"fog_polygons": "bad"}},
        ).status_code == 400
        assert client.patch(
            "/api/v1/worlds/apiw", headers=AUTH, json={"id": "other"},
        ).status_code == 400

        r = client.delete("/api/v1/worlds/apiw", headers=AUTH)
        assert r.status_code == 200 and r.json()["deleted"] == "apiw"
        assert client.get("/api/v1/worlds/apiw", headers=AUTH).status_code == 404
        assert client.delete("/api/v1/worlds/apiw", headers=AUTH).status_code == 404
