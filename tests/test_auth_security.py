from __future__ import annotations

from fastapi.testclient import TestClient

from portal import auth
from portal.app import create_app


def test_login_rate_limit_and_cookie_flags(data_dir, shm_root, monkeypatch):
    monkeypatch.setenv("FOGSIM_PASSWORD", "pw")
    monkeypatch.setenv("FOGSIM_SHM_DIR", str(shm_root))
    monkeypatch.setenv("FOGSIM_LOGIN_RATE_LIMIT", "2")
    monkeypatch.setenv("FOGSIM_LOGIN_RATE_WINDOW", "300")
    auth.clear_login_failures()
    try:
        app = create_app(data_dir=str(data_dir))
        with TestClient(app, follow_redirects=False) as client:
            assert client.post("/login", data={"password": "bad"}).status_code == 401
            assert client.post("/login", data={"password": "bad"}).status_code == 401
            assert client.post("/login", data={"password": "pw"}).status_code == 429
            r = client.post("/login", data={"password": "pw"},
                            headers={"X-Requested-With": "fetch"})
            assert r.status_code == 429 and r.json()["ok"] is False
            assert "Too many" in r.json()["error"]
            assert auth.login_allowed("testclient") is False
        auth.clear_login_failures()
        monkeypatch.setenv("FOGSIM_COOKIE_SECURE", "1")
        app2 = create_app(data_dir=str(data_dir))
        with TestClient(app2, follow_redirects=False) as client:
            r = client.post("/login", data={"password": "pw"})
            assert r.status_code == 303
            cookie = r.headers.get("set-cookie", "").lower()
            assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    finally:
        auth.clear_login_failures()
        monkeypatch.delenv("FOGSIM_COOKIE_SECURE", raising=False)
