from __future__ import annotations

import copy

from fastapi.testclient import TestClient

from portal.app import create_app


AUTH = {"Authorization": "Bearer secret-key"}


def _app(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_API_KEY", "secret-key")
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    return create_app(data_dir=str(data_dir))


def test_vehicle_api_crud(data_dir, shm_root, monkeypatch):
    app = _app(data_dir, shm_root, monkeypatch)
    with TestClient(app) as client:
        v = client.get("/api/v1/vehicles/demo_car", headers=AUTH)
        assert v.status_code == 200
        doc = copy.deepcopy(v.json()["vehicle"])
        doc["id"] = "apicar"
        r = client.post("/api/v1/vehicles", headers=AUTH, json=doc)
        assert r.status_code == 201, r.text
        assert r.json()["vehicle"]["id"] == "apicar"
        assert client.post("/api/v1/vehicles", headers=AUTH, json=doc).status_code == 409
        assert client.post("/api/v1/vehicles?overwrite=1", headers=AUTH,
                           json=doc).status_code == 201

        r = client.patch(
            "/api/v1/vehicles/apicar", headers=AUTH,
            json={"vehicle": {"physics": {"mass_kg": 1.23}},
                  "actuators": {"servo": {"deadband_deg": 0.75}}},
        )
        assert r.status_code == 200, r.text
        vehicle = r.json()["vehicle"]
        assert vehicle["vehicle"]["physics"]["mass_kg"] == 1.23
        assert vehicle["actuators"]["servo"]["deadband_deg"] == 0.75
        assert vehicle["sensors"]["camera"]["width"] == doc["sensors"]["camera"]["width"]
        assert client.patch(
            "/api/v1/vehicles/apicar", headers=AUTH,
            json={"vehicle": {"physics": {"mass_kg": -1}}},
        ).status_code == 400
        assert client.patch(
            "/api/v1/vehicles/apicar", headers=AUTH, json={"id": "other"},
        ).status_code == 400

        replaced = copy.deepcopy(doc)
        replaced["vehicle"]["physics"]["mass_kg"] = 1.5
        r = client.put("/api/v1/vehicles/apicar", headers=AUTH, json=replaced)
        assert r.status_code == 200, r.text
        assert r.json()["vehicle"]["vehicle"]["physics"]["mass_kg"] == 1.5
        assert client.get("/api/v1/vehicles/apicar", headers=AUTH).status_code == 200
        assert client.delete("/api/v1/vehicles/apicar", headers=AUTH).status_code == 200
        assert client.get("/api/v1/vehicles/apicar", headers=AUTH).status_code == 404
        assert client.get("/api/v1/vehicles", headers=AUTH).status_code == 200
        assert client.get("/api/v1/vehicles", headers={
            "Authorization": "Bearer wrong"}).status_code == 401


def test_envconfig_api_crud(data_dir, shm_root, monkeypatch):
    app = _app(data_dir, shm_root, monkeypatch)
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/envconfigs", headers=AUTH,
            json={"id": "apifog", "description": "api fog",
                  "fog": {"enabled": True, "visibility_m": 5.0,
                          "color_rgb": [10, 20, 30]}},
        )
        assert r.status_code == 201, r.text
        env = r.json()["envconfig"]
        assert env["id"] == "apifog" and env["fog"]["enabled"] is True
        assert env["fog"]["visibility_m"] == 5.0
        assert env["fog"]["color_rgb"] == [10, 20, 30]
        assert env["camera"]["noise_gaussian_sigma"] == 0.0
        assert client.post(
            "/api/v1/envconfigs", headers=AUTH,
            json={"id": "apifog"},
        ).status_code == 409
        assert client.post(
            "/api/v1/envconfigs?overwrite=1", headers=AUTH,
            json={"id": "apifog",
                  "fog": {"enabled": True, "visibility_m": 5.0,
                          "color_rgb": [10, 20, 30]}},
        ).status_code == 201

        r = client.patch(
            "/api/v1/envconfigs/apifog", headers=AUTH,
            json={"fog": {"visibility_m": 0},
                  "camera": {"noise_gaussian_sigma": 2.5}},
        )
        assert r.status_code == 200, r.text
        env = r.json()["envconfig"]
        assert env["fog"]["enabled"] is True
        assert env["fog"]["visibility_m"] == 0.0
        assert env["fog"]["color_rgb"] == [10, 20, 30]
        assert env["camera"]["noise_gaussian_sigma"] == 2.5
        assert client.patch(
            "/api/v1/envconfigs/apifog", headers=AUTH,
            json={"fog": {"visibility_m": -1}},
        ).status_code == 400
        assert client.patch(
            "/api/v1/envconfigs/apifog", headers=AUTH, json={"bogus": 1},
        ).status_code == 400
        assert client.patch(
            "/api/v1/envconfigs/apifog", headers=AUTH, json={"id": "other"},
        ).status_code == 400

        r = client.put(
            "/api/v1/envconfigs/apifog", headers=AUTH,
            json={"fog": {"enabled": False}},
        )
        assert r.status_code == 200, r.text
        env = r.json()["envconfig"]
        assert env["fog"]["enabled"] is False
        assert env["fog"]["visibility_m"] == 10.0
        assert env["description"] == "Ideal environment (no added disturbances)"
        assert client.get("/api/v1/envconfigs/apifog", headers=AUTH).status_code == 200
        assert client.get("/api/v1/envconfigs", headers=AUTH).status_code == 200
        assert client.delete("/api/v1/envconfigs/apifog", headers=AUTH).status_code == 200
        assert client.get("/api/v1/envconfigs/apifog", headers=AUTH).status_code == 404
        assert client.get("/api/v1/envconfigs").status_code == 401
