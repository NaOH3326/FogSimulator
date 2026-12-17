"""FogSim web portal: auth, pages, MJPEG, uploads, lifecycle routes."""

from __future__ import annotations

import asyncio
import html
import json
import math
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np
from fastapi import FastAPI, Request
from fastapi.responses import (
    FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import auth
from .gateway import GatewayServer
from .sessions import (
    InvalidSessionState, SessionError, SessionLimitExceeded, SessionManager,
    SessionNotFound,
)
from .validation import ValidationError, valid_name
from .vehicles import list_vehicles, upload_vehicle
from .worlds import list_worlds, upload_world

HERE = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(HERE / "templates"))


def host_only(host_header: str) -> str:
    h = (host_header or "").strip()
    if not h:
        return "localhost"
    if h.startswith("["):
        end = h.find("]")
        return h[:end + 1] if end != -1 else h
    if h.count(":") == 1:
        return h.split(":", 1)[0]
    return h


def public_host(request: Request) -> str:
    return os.environ.get("FOGSIM_PUBLIC_HOST") or host_only(request.headers.get("host", ""))


def create_app(data_dir: Optional[str] = None) -> FastAPI:
    manager = SessionManager(data_dir=data_dir)
    secret = auth.session_secret()

    async def retention_loop() -> None:
        while True:
            await asyncio.sleep(3600)
            try:
                manager.cleanup_retention()
            except Exception:
                pass

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        manager.init_db()
        manager.seed_samples()
        manager.reconcile()
        manager.start_monitor()
        port = int(os.environ.get("FOGSIM_API_PORT", "31000"))
        host = os.environ.get("FOGSIM_API_HOST", "0.0.0.0")
        gateway = GatewayServer(manager, host=host, port=port)
        await gateway.start()
        if port == 0:
            manager.api_port = gateway.bound_port
        app.state.gateway = gateway
        app.state.retention_task = asyncio.create_task(retention_loop())
        try:
            yield
        finally:
            task = app.state.retention_task
            if task is not None:
                task.cancel()
            gw = app.state.gateway
            if gw is not None:
                await gw.close()
            await manager.shutdown()

    app = FastAPI(title="FogSim", lifespan=lifespan)
    app.add_middleware(SessionMiddleware, secret_key=secret)
    app.state.manager = manager
    app.state.gateway = None
    app.state.retention_task = None

    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    def base_ctx(request: Request) -> Dict[str, Any]:
        return {"request": request, "api_host": public_host(request),
                "api_port": manager.api_port}

    def render_index(request: Request, error: Optional[str] = None, status: int = 200):
        return TEMPLATES.TemplateResponse(
            request=request, name="index.html",
            context={**base_ctx(request), "sessions": manager.list_sessions(),
                     "worlds": list_worlds(manager.worlds_dir),
                     "vehicles": list_vehicles(manager.vehicles_dir),
                     "error": error}, status_code=status)

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        return TEMPLATES.TemplateResponse(request=request, name="login.html",
                                          context={**base_ctx(request), "error": None})

    @app.post("/login", response_class=HTMLResponse)
    async def login_post(request: Request):
        form = await request.form()
        if auth.check_password(str(form.get("password", ""))):
            request.session["auth"] = True
            return RedirectResponse("/", status_code=303)
        return TEMPLATES.TemplateResponse(
            request=request, name="login.html",
            context={**base_ctx(request), "error": "Wrong password"}, status_code=401)

    @app.post("/logout")
    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        return render_index(request)

    @app.post("/sessions/new")
    async def create_session(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        token = str(form.get("token", "")).strip()
        world_name = str(form.get("world", "")).strip()
        vehicle_name = str(form.get("vehicle", "")).strip()
        try:
            row, existing = manager.create_session(token, world_name, vehicle_name)
        except SessionLimitExceeded as exc:
            return render_index(request, str(exc), 409)
        except ValidationError as exc:
            return render_index(request, str(exc), 400)
        except SessionError as exc:
            return render_index(request, str(exc), 500)
        url = f"/s/{token}" + ("?existing=1" if existing else "")
        return RedirectResponse(url, status_code=303)

    def session_page_ctx(request: Request, row: Dict[str, Any], existing: bool = False):
        return {**base_ctx(request), "row": row, "token": row["token"],
                "existing": existing}

    @app.get("/s/{token}", response_class=HTMLResponse)
    async def session_page(request: Request, token: str, existing: int = 0):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_token(token)
        if row is None:
            return HTMLResponse("Session not active (404)", status_code=404)
        return TEMPLATES.TemplateResponse(
            request=request, name="session.html",
            context=session_page_ctx(request, row, existing=bool(existing)))

    @app.get("/s/{token}/status", response_class=HTMLResponse)
    async def session_status(request: Request, token: str):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_token(token)
        if row is None:
            return HTMLResponse("<div class='status'>not active</div>", status_code=404)
        sim_time_ns = 0
        sim_state = "-"
        seq = -1
        try:
            buf = manager._open_buffer(row["id"])
            if buf is not None:
                _, sim_time_ns = buf.sim_counters()
                sim_state = "paused" if buf.sim_state() == 1 else "running"
                try:
                    seq = buf.processed.read().meta.seq
                except Exception:
                    seq = -1
        except Exception:
            pass
        msg = html.escape(row.get("message") or "")
        frag = (f"<div class='status'><b>status:</b> {html.escape(row['status'])} | "
                f"sim_state: {sim_state} | sim_time: {sim_time_ns / 1e9:.2f}s | "
                f"frame_seq: {seq}" + (f" | error: {msg}" if msg else "") + "</div>")
        return HTMLResponse(frag)

    async def command_route(request: Request, token: str, action: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            if action == "stop":
                await manager.stop_by_token(token)
                return RedirectResponse("/", status_code=303)
            if action == "pause":
                manager.pause_token(token, True)
            elif action == "resume":
                manager.pause_token(token, False)
            elif action == "reset":
                manager.reset_token(token)
        except SessionNotFound:
            return HTMLResponse("no active session", status_code=404)
        except InvalidSessionState as exc:
            return HTMLResponse(str(exc), status_code=409)
        return RedirectResponse(f"/s/{token}", status_code=303)

    @app.post("/s/{token}/pause")
    async def session_pause(request: Request, token: str):
        return await command_route(request, token, "pause")

    @app.post("/s/{token}/resume")
    async def session_resume(request: Request, token: str):
        return await command_route(request, token, "resume")

    @app.post("/s/{token}/reset")
    async def session_reset(request: Request, token: str):
        return await command_route(request, token, "reset")

    @app.post("/s/{token}/stop")
    async def session_stop(request: Request, token: str):
        return await command_route(request, token, "stop")

    @app.post("/s/{token}/view")
    async def session_view(request: Request, token: str):
        if (r := auth.require_login(request)) is not None:
            return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "invalid json"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "error": "invalid body"}, status_code=400)
        try:
            dx = float(body.get("dx", 0.0) or 0.0)
            dy = float(body.get("dy", 0.0) or 0.0)
            dz = float(body.get("dz", 0.0) or 0.0)
        except Exception:
            return JSONResponse({"ok": False, "error": "bad numbers"}, status_code=400)
        try:
            manager.view_token(token, str(body.get("op", "")), dx, dy, dz)
        except SessionNotFound:
            return JSONResponse({"ok": False, "error": "no active session"}, status_code=404)
        except InvalidSessionState as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return JSONResponse({"ok": True})

    @app.get("/s/{token}/session.json")
    async def session_json(request: Request, token: str):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_token(token)
        if row is None:
            return JSONResponse({"error": "no active session"}, status_code=404)
        return JSONResponse({
            "host": public_host(request), "api_port": manager.api_port,
            "token": token, "world": row.get("world"),
            "vehicle": row.get("vehicle"), "status": row.get("status")})

    @app.get("/s/{token}/logs/{name}")
    async def session_log(request: Request, token: str, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        if name not in ("worker.log", "webots.log"):
            return HTMLResponse("unknown log", status_code=404)
        row = manager.get_active_by_token(token)
        if row is None:
            return HTMLResponse("no active session", status_code=404)
        path = manager.session_dir(row["id"]) / name
        if not path.is_file():
            return HTMLResponse("log not found", status_code=404)
        return FileResponse(str(path), media_type="text/plain", filename=name)

    # -- MJPEG ------------------------------------------------------------
    async def mjpeg_generator(request: Request, token: str, slot_name: str):
        row = manager.get_active_by_token(token)
        if row is None:
            return
        buf = None
        last_key: Optional[Tuple[int, int]] = None
        boundary = "frame"
        while True:
            if await request.is_disconnected():
                break
            if buf is None:
                try:
                    buf = manager._open_buffer(row["id"])
                except Exception:
                    buf = None
                if buf is None:
                    await asyncio.sleep(0.05)
                    continue
            slot = buf.processed if slot_name == "cam" else buf.free
            try:
                frame = slot.read()
            except Exception:
                await asyncio.sleep(0.02)
                continue
            m = frame.meta
            key = (int(m.epoch), int(m.seq))
            if not m.valid or key == last_key:
                await asyncio.sleep(0.02)
                continue
            last_key = key
            if len(frame.pixels) != int(m.width) * int(m.height) * 3:
                continue
            arr = np.frombuffer(frame.pixels, dtype=np.uint8).reshape(m.height, m.width, 3)
            ok, enc = await asyncio.to_thread(cv2.imencode, ".jpg", arr,
                                              [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if not ok:
                continue
            jpg = enc.tobytes()
            chunk = (f"--{boundary}\r\nContent-Type: image/jpeg\r\n"
                     f"Content-Length: {len(jpg)}\r\n\r\n").encode("ascii") + jpg + b"\r\n"
            yield chunk
            await asyncio.sleep(0.01)

    @app.get("/s/{token}/cam.mjpg")
    async def cam_stream(request: Request, token: str):
        if (r := auth.require_login(request)) is not None:
            return r
        return StreamingResponse(
            mjpeg_generator(request, token, "cam"),
            media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/s/{token}/free.mjpg")
    async def free_stream(request: Request, token: str):
        if (r := auth.require_login(request)) is not None:
            return r
        return StreamingResponse(
            mjpeg_generator(request, token, "free"),
            media_type="multipart/x-mixed-replace; boundary=frame")

    # -- worlds / vehicles ------------------------------------------------
    def render_worlds(request: Request, error: Optional[str] = None, status: int = 200):
        return TEMPLATES.TemplateResponse(
            request=request, name="worlds.html",
            context={**base_ctx(request), "worlds": list_worlds(manager.worlds_dir),
                     "error": error}, status_code=status)

    def render_vehicles(request: Request, error: Optional[str] = None, status: int = 200):
        return TEMPLATES.TemplateResponse(
            request=request, name="vehicles.html",
            context={**base_ctx(request), "vehicles": list_vehicles(manager.vehicles_dir),
                     "error": error}, status_code=status)

    @app.get("/worlds", response_class=HTMLResponse)
    async def worlds_page(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        return render_worlds(request)

    @app.post("/worlds/upload")
    async def worlds_upload(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        name = str(form.get("name", "")).strip()
        overwrite = bool(form.get("overwrite"))
        wf = form.get("world_json")
        tf = form.get("track_png")
        if wf is None or tf is None:
            return render_worlds(request, "world.json and track.png are required", 400)
        try:
            world_bytes = await wf.read()
            track_bytes = await tf.read()
            upload_world(manager.worlds_dir, name, world_bytes, track_bytes, overwrite=overwrite)
        except ValidationError as exc:
            return render_worlds(request, str(exc), 400)
        except Exception as exc:
            return render_worlds(request, f"upload failed: {exc}", 500)
        return RedirectResponse("/worlds", status_code=303)

    @app.get("/worlds/{name}/track.png")
    async def world_track(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        if not valid_name(name):
            return HTMLResponse("bad name", status_code=404)
        path = manager.worlds_dir / name / "track.png"
        if not path.is_file():
            return HTMLResponse("not found", status_code=404)
        return FileResponse(str(path), media_type="image/png")

    @app.get("/vehicles", response_class=HTMLResponse)
    async def vehicles_page(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        return render_vehicles(request)

    @app.post("/vehicles/upload")
    async def vehicles_upload(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        name = str(form.get("name", "")).strip()
        overwrite = bool(form.get("overwrite"))
        vf = form.get("vehicle_json")
        if vf is None:
            return render_vehicles(request, "vehicle.json is required", 400)
        try:
            data = await vf.read()
            upload_vehicle(manager.vehicles_dir, name, data, overwrite=overwrite)
        except ValidationError as exc:
            return render_vehicles(request, str(exc), 400)
        except Exception as exc:
            return render_vehicles(request, f"upload failed: {exc}", 500)
        return RedirectResponse("/vehicles", status_code=303)



    return app


app = create_app()
