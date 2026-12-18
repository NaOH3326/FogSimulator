"""FogSim web portal: auth, pages, MJPEG, uploads, lifecycle routes."""

from __future__ import annotations

import asyncio
import html
import json
import math
import os
import threading
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np
from fastapi import FastAPI, Request
from fastapi.responses import (
    FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile
from starlette.middleware.sessions import SessionMiddleware

from . import auth, workspace
from .gateway import GatewayServer
from .jobs import HeadlessJobManager, JobLimitExceeded, JobNotFound
from .recording import RecordingError
from .sessions import (
    InvalidSessionState, SessionError, SessionLimitExceeded, SessionManager,
    SessionNotFound,
)
from .envconfigs import (
    builder_schema, create_envconfig_from_form, delete_envconfig, list_envconfigs,
    upload_envconfig,
)
from .validation import ValidationError, valid_name
from .vehicles import delete_vehicle, list_vehicles, upload_vehicle
from .worlds import (
    delete_world, list_worlds, load_world_route, set_world_background,
    upload_world, validate_world_dir,
)
from .generators import (
    create_route_from_form, create_vehicle_from_form,
    create_world_from_image_form, create_world_from_shape_form,
    world_route_header, world_route_preview,
)
from worker.envconfig import resolve_envconfig
from worker.state import FMT_JPEG

HERE = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(HERE / "templates"))


def static_url(name: str) -> str:
    """Return a versioned /static URL so upgraded JS/CSS is not cache-stale."""
    path = HERE / "static" / name
    try:
        st = path.stat()
        version = f"{st.st_mtime_ns:x}-{st.st_size:x}"
    except OSError:
        version = "0"
    return f"/static/{name}?v={version}"


TEMPLATES.env.globals["static_url"] = static_url

_MJPEG_CACHE: "OrderedDict[Tuple[Any, ...], bytes]" = OrderedDict()
_MJPEG_LOCK = threading.Lock()
_MJPEG_CACHE_MAX = 128


def mjpeg_quality() -> int:
    try:
        return max(1, min(100, int(os.environ.get("FOGSIM_MJPEG_QUALITY", "88"))))
    except Exception:
        return 88


def algo_timeout_ms() -> int:
    try:
        return max(50, int(os.environ.get("FOGSIM_ALGO_TIMEOUT_MS", "1000")))
    except Exception:
        return 1000


async def encode_jpeg_cached(sid: str, view: str, epoch: int, seq: int,
                             quality: int, arr: np.ndarray) -> Optional[bytes]:
    """Encode an RGB slot image as JPEG (OpenCV expects BGR input)."""
    key = (sid, view, int(epoch), int(seq), int(quality))
    with _MJPEG_LOCK:
        hit = _MJPEG_CACHE.get(key)
        if hit is not None:
            _MJPEG_CACHE.move_to_end(key)
            return hit
    bgr = np.ascontiguousarray(arr[..., ::-1])
    ok, enc = await asyncio.to_thread(
        cv2.imencode, ".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        return None
    jpg = enc.tobytes()
    with _MJPEG_LOCK:
        _MJPEG_CACHE[key] = jpg
        _MJPEG_CACHE.move_to_end(key)
        while len(_MJPEG_CACHE) > _MJPEG_CACHE_MAX:
            _MJPEG_CACHE.popitem(last=False)
    return jpg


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
    job_manager = HeadlessJobManager(manager)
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
        job_manager.load()
        manager.seed_samples()
        manager.reconcile()
        manager.start_monitor()
        job_manager.start_cleanup()
        host = os.environ.get("FOGSIM_API_HOST", "0.0.0.0")
        try:
            port = int(os.environ.get("FOGSIM_API_PORT", str(manager.api_port)))
        except ValueError:
            port = manager.api_port
        gateway = GatewayServer(manager, host=host, port=port)
        await gateway.start()
        if gateway.tcp_enabled:
            manager.api_port = gateway.bound_port
        app.state.gateway = gateway
        app.state.retention_task = asyncio.create_task(retention_loop())
        try:
            yield
        finally:
            task = app.state.retention_task
            if task is not None:
                task.cancel()
            await job_manager.shutdown()
            gw = app.state.gateway
            if gw is not None:
                await gw.close()
            await manager.shutdown()

    app = FastAPI(title="FogSim", lifespan=lifespan)
    https_only = os.environ.get("FOGSIM_COOKIE_SECURE", "0").strip().lower() in (
        "1", "true", "yes", "on")
    app.add_middleware(SessionMiddleware, secret_key=secret,
                       same_site="lax", https_only=https_only)
    app.state.manager = manager
    app.state.job_manager = job_manager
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
                     "envconfigs": list_envconfigs(manager.envconfigs_dir),
                     "error": error}, status_code=status)

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        return TEMPLATES.TemplateResponse(request=request, name="login.html",
                                          context={**base_ctx(request), "error": None})

    @app.post("/login", response_class=HTMLResponse)
    async def login_post(request: Request):
        identity = request.client.host if request.client else "unknown"
        if not auth.login_allowed(identity):
            return TEMPLATES.TemplateResponse(
                request=request, name="login.html",
                context={**base_ctx(request), "error": "Too many login attempts; try later"},
                status_code=429)
        form = await request.form()
        if auth.check_password(str(form.get("password", ""))):
            auth.login_succeeded(identity)
            request.session["auth"] = True
            return RedirectResponse("/", status_code=303)
        auth.login_failed(identity)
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
        world_name = str(form.get("world", "")).strip()
        vehicle_name = str(form.get("vehicle", "")).strip()
        envconfig_name = str(form.get("envconfig", "")).strip() or None
        try:
            row = manager.create_session(world_name, vehicle_name, envconfig_name)
        except SessionLimitExceeded as exc:
            return render_index(request, str(exc), 409)
        except ValidationError as exc:
            return render_index(request, str(exc), 400)
        except SessionError as exc:
            return render_index(request, str(exc), 500)
        return RedirectResponse(f"/s/{row['id']}", status_code=303)

    def session_page_ctx(request: Request, row: Dict[str, Any]):
        sid = row["id"]
        return {**base_ctx(request), "row": row, "sid": sid,
                "recordings": manager.recording.list(sid),
                "recording_active": bool(manager.recording.active(sid))}

    @app.get("/s/{sid}", response_class=HTMLResponse)
    async def session_page(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_sid(sid)
        if row is None:
            return HTMLResponse("Session not active (404)", status_code=404)
        return TEMPLATES.TemplateResponse(
            request=request, name="session.html",
            context=session_page_ctx(request, row))

    @app.get("/s/{sid}/status", response_class=HTMLResponse)
    async def session_status(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_sid(sid)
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
        renderer = ""
        cfg_info = ""
        try:
            info_path = manager.session_dir(row["id"]) / "session.json"
            if info_path.is_file():
                info = json.loads(info_path.read_text(encoding="utf-8"))
                renderer = str(info.get("renderer") or "")
        except Exception:
            renderer = ""
        try:
            buf2 = manager._open_buffer(row["id"])
            if buf2 is not None:
                cfg = buf2.read_cam_config_request()
                cfg_info = (f"{cfg.width}x{cfg.height} "
                            f"{'gray' if cfg.mode else 'color'} q{cfg.quality}")
        except Exception:
            cfg_info = ""
        msg = html.escape(row.get("message") or "")
        extra = ""
        if renderer:
            extra += f" | renderer: {html.escape(renderer)}"
        if cfg_info:
            extra += f" | cam: {html.escape(cfg_info)}"
        prog = manager.program_info(row["id"])
        if prog:
            extra += f" | run: {html.escape(str(prog.get('status') or '-'))}"
        frag = (f"<div class='status'><b>status:</b> {html.escape(row['status'])} | "
                f"sim_state: {sim_state} | sim_time: {sim_time_ns / 1e9:.2f}s | "
                f"frame_seq: {seq}" + extra +
                (f" | error: {msg}" if msg else "") + "</div>")
        return HTMLResponse(frag)

    async def command_route(request: Request, sid: str, action: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            if action == "stop":
                await manager.stop_sid(sid)
                return RedirectResponse("/", status_code=303)
            if action == "pause":
                manager.pause_sid(sid, True)
            elif action == "resume":
                manager.pause_sid(sid, False)
            elif action == "reset":
                manager.reset_sid(sid)
                gw = getattr(app.state, "gateway", None)
                if gw is not None:
                    gw.note_session_reset(sid)
        except SessionNotFound:
            return HTMLResponse("no active session", status_code=404)
        except InvalidSessionState as exc:
            return HTMLResponse(str(exc), status_code=409)
        return RedirectResponse(f"/s/{sid}", status_code=303)

    @app.post("/s/{sid}/pause")
    async def session_pause(request: Request, sid: str):
        return await command_route(request, sid, "pause")

    @app.post("/s/{sid}/resume")
    async def session_resume(request: Request, sid: str):
        return await command_route(request, sid, "resume")

    @app.post("/s/{sid}/reset")
    async def session_reset(request: Request, sid: str):
        return await command_route(request, sid, "reset")

    @app.post("/s/{sid}/stop")
    async def session_stop(request: Request, sid: str):
        return await command_route(request, sid, "stop")

    @app.post("/sessions/clear-finished")
    async def sessions_clear_finished(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        manager.delete_finished()
        return RedirectResponse("/", status_code=303)

    async def _delete_session_row(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        stop_active = str(form.get("stop", "")) in ("1", "true", "yes", "on")
        try:
            row = manager.get_by_sid(sid)
            if row is None:
                raise SessionNotFound("session not found")
            if row["status"] in ("starting", "running", "paused", "stopping"):
                if not stop_active:
                    raise InvalidSessionState(
                        f"session is {row['status']}; confirm stop & delete")
                await manager.stop_sid(sid)
            manager.delete_session(sid)
        except SessionNotFound:
            return HTMLResponse("session not found", status_code=404)
        except InvalidSessionState as exc:
            return HTMLResponse(str(exc), status_code=409)
        except SessionError as exc:
            return HTMLResponse(str(exc), status_code=500)
        return RedirectResponse("/", status_code=303)

    @app.post("/sessions/{sid}/delete")
    async def session_delete(request: Request, sid: str):
        return await _delete_session_row(request, sid)

    @app.post("/s/{sid}/delete")
    async def session_delete_by_sid(request: Request, sid: str):
        return await _delete_session_row(request, sid)

    @app.post("/s/{sid}/view")
    async def session_view(request: Request, sid: str):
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
            manager.view_sid(sid, str(body.get("op", "")), dx, dy, dz)
        except SessionNotFound:
            return JSONResponse({"ok": False, "error": "no active session"}, status_code=404)
        except InvalidSessionState as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return JSONResponse({"ok": True})

    @app.get("/s/{sid}/session.json")
    async def session_json(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_sid(sid)
        if row is None:
            return JSONResponse({"error": "no active session"}, status_code=404)
        info = {}
        try:
            p = manager.session_dir(row["id"]) / "session.json"
            if p.is_file():
                info = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            info = {}
        return JSONResponse({
            "sid": sid, "world": row.get("world"),
            "vehicle": row.get("vehicle"), "status": row.get("status"),
            "envconfig": row.get("envconfig"),
            "host": public_host(request),
            "api_port": manager.api_port,
            "api_token": row.get("api_token"),
            "api_sock": info.get("api_sock"),
            "run": manager.program_info(row["id"]),
            "renderer": info.get("renderer"),
            "renderer_note": info.get("renderer_note")})

    @app.get("/s/{sid}/logs/{name}")
    async def session_log(request: Request, sid: str, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        if name not in ("worker.log", "webots.log", "events.log", "compile.log",
                        "controller.log", "shell.log"):
            return HTMLResponse("unknown log", status_code=404)
        row = manager.get_active_by_sid(sid)
        if row is None:
            return HTMLResponse("no active session", status_code=404)
        path = manager.session_dir(row["id"]) / name
        if not path.is_file():
            return HTMLResponse("log not found", status_code=404)
        return FileResponse(str(path), media_type="text/plain", filename=name)

    @app.get("/s/{sid}/shell")
    async def session_shell(request: Request, sid: str):
        if not auth.is_authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        row = manager.get_by_sid(sid)
        if row is None:
            return HTMLResponse("session not found", status_code=404)
        return Response(manager.shell_text(sid),
                        media_type="text/plain; charset=utf-8")

    @app.get("/s/{sid}/run.json")
    async def session_run_json(request: Request, sid: str):
        if not auth.is_authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        row = manager.get_by_sid(sid)
        if row is None:
            return JSONResponse({"error": "session not found"}, status_code=404)
        return JSONResponse(manager.program_info(sid) or {"sid": sid, "status": "idle"})

    @app.post("/s/{sid}/recordings/start")
    async def recording_start(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            await asyncio.to_thread(manager.recording.start, sid)
        except SessionNotFound:
            return HTMLResponse("no active session", status_code=404)
        except RecordingError as exc:
            return HTMLResponse(html.escape(str(exc)), status_code=409)
        return RedirectResponse(f"/s/{sid}", status_code=303)

    @app.post("/s/{sid}/recordings/stop")
    async def recording_stop(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            await asyncio.to_thread(manager.recording.stop, sid)
        except Exception as exc:
            return HTMLResponse(html.escape(str(exc)), status_code=500)
        return RedirectResponse(f"/s/{sid}", status_code=303)

    @app.get("/s/{sid}/recordings")
    async def recordings_list(request: Request, sid: str):
        if not auth.is_authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        row = manager.get_by_sid(sid)
        if row is None:
            return JSONResponse({"error": "session not found"}, status_code=404)
        return JSONResponse({
            "sid": sid,
            "active": manager.recording.active(sid),
            "recordings": manager.recording.list(sid),
        })

    @app.get("/s/{sid}/recordings/{name}")
    async def recording_download(request: Request, sid: str, name: str):
        if not auth.is_authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if not name.endswith(".mp4") or Path(name).name != name or not valid_name(name):
            return HTMLResponse("invalid recording name", status_code=404)
        row = manager.get_by_sid(sid)
        if row is None:
            return HTMLResponse("session not found", status_code=404)
        path = manager.session_dir(sid) / "recordings" / name
        if not path.is_file():
            return HTMLResponse("recording not found", status_code=404)
        return FileResponse(str(path), media_type="video/mp4", filename=name)

    @app.post("/s/{sid}/upload")
    async def session_upload(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_sid(sid)
        if row is None:
            return HTMLResponse("no active session", status_code=404)
        try:
            form = await request.form()
        except Exception:
            return HTMLResponse("invalid upload form", status_code=400)
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            return HTMLResponse("file is required", status_code=400)
        limit = workspace.max_upload_bytes()
        try:
            data = await upload.read(limit + 1)
        except Exception as exc:
            return HTMLResponse(f"upload failed: {html.escape(str(exc))}", status_code=400)
        if len(data) > limit:
            return HTMLResponse(
                f"upload exceeds {limit} byte limit", status_code=413)
        try:
            await asyncio.to_thread(
                manager.upload_workspace, sid, data, upload.filename or "")
            result = await asyncio.to_thread(manager.compile_sid, sid)
            if result.get("ok"):
                manager._append_shell(
                    sid, "[upload] compile ok; click Run to start (simulation unchanged)")
            else:
                manager._append_shell(
                    sid, f"[upload] compile failed: {result.get('status')} (simulation unchanged)")
        except ValidationError as exc:
            return HTMLResponse(f"upload rejected: {html.escape(str(exc))}", status_code=400)
        except SessionNotFound:
            return HTMLResponse("no active session", status_code=404)
        except (InvalidSessionState, SessionError) as exc:
            manager._append_shell(sid, f"[upload] compile error: {exc}")
        return RedirectResponse(f"/s/{sid}", status_code=303)

    @app.post("/s/{sid}/compile")
    async def session_compile(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            await asyncio.to_thread(manager.stop_program, sid, True)
            result = await asyncio.to_thread(manager.compile_sid, sid)
            if result.get("ok"):
                manager._append_shell(
                    sid, "[compile] ok; click Run to start (simulation unchanged)")
            else:
                manager._append_shell(
                    sid, f"[compile] failed: {result.get('status')} (simulation unchanged)")
        except SessionNotFound:
            return HTMLResponse("no active session", status_code=404)
        except InvalidSessionState as exc:
            return HTMLResponse(html.escape(str(exc)), status_code=409)
        except SessionError as exc:
            return HTMLResponse(html.escape(str(exc)), status_code=500)
        return RedirectResponse(f"/s/{sid}", status_code=303)

    @app.post("/s/{sid}/run")
    async def session_run(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            await asyncio.to_thread(manager.start_program, sid)
        except SessionNotFound:
            return HTMLResponse("no active session", status_code=404)
        except InvalidSessionState as exc:
            return HTMLResponse(html.escape(str(exc)), status_code=409)
        except SessionError as exc:
            return HTMLResponse(html.escape(str(exc)), status_code=500)
        return RedirectResponse(f"/s/{sid}", status_code=303)

    @app.post("/s/{sid}/stop-program")
    async def session_stop_program(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            row = manager.get_active_by_sid(sid)
            if row is None:
                return HTMLResponse("no active session", status_code=404)
            stopped = await asyncio.to_thread(manager.stop_program, sid, True)
            if stopped:
                manager._append_shell(sid, "[program] stopped by user")
        except SessionNotFound:
            return HTMLResponse("no active session", status_code=404)
        return RedirectResponse(f"/s/{sid}", status_code=303)

    # -- MJPEG ------------------------------------------------------------
    def _session_env_quality_cap(sid: str) -> int:
        try:
            p = manager.session_dir(sid) / "envconfig.json"
            if p.is_file():
                env = resolve_envconfig(json.loads(p.read_text(encoding="utf-8")))
                return int(env["camera"]["jpeg_quality_cap"])
        except Exception:
            pass
        return 100

    async def mjpeg_generator(request: Request, sid: str, slot_name: str):
        row = manager.get_active_by_sid(sid)
        if row is None:
            return
        buf = None
        last_key: Optional[Tuple[int, int]] = None
        boundary = "frame"
        base_q = mjpeg_quality()
        quality = base_q
        if slot_name == "cam":
            quality = max(1, min(base_q, _session_env_quality_cap(row["id"])))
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
                await asyncio.sleep(0.005)
                continue
            last_key = key
            if len(frame.pixels) != int(m.width) * int(m.height) * 3:
                continue
            arr = np.frombuffer(frame.pixels, dtype=np.uint8).reshape(m.height, m.width, 3)
            jpg = await encode_jpeg_cached(row["id"], slot_name, m.epoch, m.seq,
                                           quality, arr)
            if not jpg:
                continue
            chunk = (f"--{boundary}\r\nContent-Type: image/jpeg\r\n"
                     f"Content-Length: {len(jpg)}\r\n\r\n").encode("ascii") + jpg + b"\r\n"
            yield chunk
            await asyncio.sleep(0.001)

    async def user_mjpeg_generator(request: Request, sid: str):
        """Passthrough stream of lower-controller PUT_PROC JPEGs (no re-encode)."""
        row = manager.get_active_by_sid(sid)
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
            try:
                frame = buf.user.read()
            except Exception:
                await asyncio.sleep(0.02)
                continue
            m = frame.meta
            key = (int(m.epoch), int(m.seq))
            if (not m.valid or m.format != FMT_JPEG or not frame.pixels
                    or len(frame.pixels) != int(m.bytes) or key == last_key):
                await asyncio.sleep(0.005)
                continue
            last_key = key
            jpg = frame.pixels
            chunk = (f"--{boundary}\r\nContent-Type: image/jpeg\r\n"
                     f"Content-Length: {len(jpg)}\r\n\r\n").encode("ascii") + jpg + b"\r\n"
            yield chunk
            await asyncio.sleep(0.001)

    @app.get("/s/{sid}/user.mjpg")
    async def user_stream(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        return StreamingResponse(
            user_mjpeg_generator(request, sid),
            media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/s/{sid}/user/state")
    async def user_state(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_sid(sid)
        if row is None:
            return JSONResponse({"error": "no active session"}, status_code=404)
        timeout_ms = algo_timeout_ms()
        gw = getattr(app.state, "gateway", None)
        if gw is not None:
            stats = gw.algo_stats(row["id"], timeout_ms)
        else:
            stats = {"has_signal": False, "connected": False, "age_ms": None,
                     "timeout_ms": timeout_ms, "fps": 0.0}
        frame_valid = False
        seq = width = height = mode = quality = 0
        try:
            buf = manager._open_buffer(row["id"])
            if buf is not None:
                fr = buf.user.read()
                m = fr.meta
                if (m.valid and m.format == FMT_JPEG and fr.pixels
                        and len(fr.pixels) == int(m.bytes)):
                    frame_valid = True
                    seq, width, height = int(m.seq), int(m.width), int(m.height)
                    mode, quality = int(m.mode), int(m.quality)
        except Exception:
            pass
        return JSONResponse({
            **stats,
            "has_signal": bool(stats.get("has_signal") and frame_valid),
            "seq": seq, "width": width, "height": height,
            "mode": mode, "quality": quality,
            "timeout_ms": timeout_ms})

    @app.get("/s/{sid}/cam.mjpg")
    async def cam_stream(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        return StreamingResponse(
            mjpeg_generator(request, sid, "cam"),
            media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/s/{sid}/free.mjpg")
    async def free_stream(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        return StreamingResponse(
            mjpeg_generator(request, sid, "free"),
            media_type="multipart/x-mixed-replace; boundary=frame")

    # -- envconfigs -------------------------------------------------------
    def render_envconfigs(request: Request, error: Optional[str] = None,
                          status: int = 200, notice: Optional[str] = None):
        items = list_envconfigs(manager.envconfigs_dir)
        presets = {e["name"]: e["envconfig"] for e in items
                   if e["valid"] and e.get("envconfig")}
        return TEMPLATES.TemplateResponse(
            request=request, name="envconfigs.html",
            context={**base_ctx(request),
                     "envconfigs": items,
                     "schema": builder_schema(),
                     "presets": presets,
                     "error": error, "notice": notice}, status_code=status)

    @app.get("/envconfigs", response_class=HTMLResponse)
    async def envconfigs_page(request: Request, created: str = ""):
        if (r := auth.require_login(request)) is not None:
            return r
        notice = f"已保存 Envconfig: {created}" if created and valid_name(created) else None
        return render_envconfigs(request, notice=notice)

    @app.post("/envconfigs/create")
    async def envconfigs_create(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        try:
            dest = create_envconfig_from_form(manager.envconfigs_dir, form)
        except ValidationError as exc:
            return render_envconfigs(request, str(exc), 400)
        except Exception as exc:
            return render_envconfigs(request, f"create failed: {exc}", 500)
        from urllib.parse import quote
        return RedirectResponse(f"/envconfigs?created={quote(dest.stem)}", status_code=303)

    @app.post("/envconfigs/upload")
    async def envconfigs_upload(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        name = str(form.get("name", "")).strip()
        overwrite = bool(form.get("overwrite"))
        ef = form.get("envconfig_json")
        if ef is None:
            return render_envconfigs(request, "envconfig.json is required", 400)
        try:
            data = await ef.read()
            upload_envconfig(manager.envconfigs_dir, name, data, overwrite=overwrite)
        except ValidationError as exc:
            return render_envconfigs(request, str(exc), 400)
        except Exception as exc:
            return render_envconfigs(request, f"upload failed: {exc}", 500)
        return RedirectResponse("/envconfigs", status_code=303)

    @app.post("/envconfigs/{name}/delete")
    async def envconfigs_delete(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            delete_envconfig(manager.envconfigs_dir, name)
        except ValidationError as exc:
            status = 404 if "not found" in str(exc) else 400
            return render_envconfigs(request, str(exc), status)
        except Exception as exc:
            return render_envconfigs(request, f"delete failed: {exc}", 500)
        return RedirectResponse("/envconfigs", status_code=303)

    # -- worlds / vehicles ------------------------------------------------
    def render_worlds(request: Request, error: Optional[str] = None, status: int = 200,
                      open_gen: bool = False, open_upload: bool = False,
                      open_route: bool = False, route_focus: str = ""):
        return TEMPLATES.TemplateResponse(
            request=request, name="worlds.html",
            context={**base_ctx(request), "worlds": list_worlds(manager.worlds_dir),
                     "error": error, "open_gen": open_gen,
                     "open_upload": open_upload, "open_route": open_route,
                     "route_focus": route_focus}, status_code=status)

    def render_vehicles(request: Request, error: Optional[str] = None, status: int = 200,
                        open_gen: bool = False, open_upload: bool = False):
        return TEMPLATES.TemplateResponse(
            request=request, name="vehicles.html",
            context={**base_ctx(request), "vehicles": list_vehicles(manager.vehicles_dir),
                     "error": error, "open_gen": open_gen,
                     "open_upload": open_upload}, status_code=status)

    @app.get("/worlds", response_class=HTMLResponse)
    async def worlds_page(request: Request, route: str = ""):
        if (r := auth.require_login(request)) is not None:
            return r
        focus = route if valid_name(route) else ""
        if focus and not (manager.worlds_dir / focus).is_dir():
            focus = ""
        return render_worlds(request, open_route=bool(focus), route_focus=focus)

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
            return render_worlds(request, "world.json and track.png are required", 400,
                                 open_upload=True)
        try:
            world_bytes = await wf.read()
            track_bytes = await tf.read()
            upload_world(manager.worlds_dir, name, world_bytes, track_bytes, overwrite=overwrite)
        except ValidationError as exc:
            return render_worlds(request, str(exc), 400, open_upload=True)
        except Exception as exc:
            return render_worlds(request, f"upload failed: {exc}", 500, open_upload=True)
        return RedirectResponse("/worlds", status_code=303)

    @app.post("/worlds/generate")
    async def worlds_generate(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        mode = str(form.get("mode", "image")).strip() or "image"
        try:
            if mode == "shape":
                create_world_from_shape_form(manager.worlds_dir, form)
            else:
                tf = form.get("track_image")
                if tf is None:
                    raise ValidationError(["track image is required"])
                image_bytes = await tf.read()
                create_world_from_image_form(manager.worlds_dir, form, image_bytes)
        except ValidationError as exc:
            return render_worlds(request, str(exc), 400, open_gen=True)
        except Exception as exc:
            return render_worlds(request, f"generate failed: {exc}", 500, open_gen=True)
        return RedirectResponse("/worlds", status_code=303)

    @app.post("/worlds/{name}/background")
    async def worlds_background(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        theme = str(form.get("background", "default")).strip() or "default"
        try:
            set_world_background(manager.worlds_dir, name, theme)
        except ValidationError as exc:
            status = 404 if "not found" in str(exc) else 400
            return render_worlds(request, str(exc), status)
        except Exception as exc:
            return render_worlds(request, f"background update failed: {exc}", 500)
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

    @app.post("/worlds/{name}/delete")
    async def worlds_delete(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            delete_world(manager.worlds_dir, name)
        except ValidationError as exc:
            status = 404 if "not found" in str(exc) else 400
            return render_worlds(request, str(exc), status)
        except Exception as exc:
            return render_worlds(request, f"delete failed: {exc}", 500)
        return RedirectResponse("/worlds", status_code=303)

    @app.post("/worlds/{name}/route")
    async def worlds_route_generate(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        raw = str(form.get("waypoints", "[]"))
        try:
            create_route_from_form(manager.worlds_dir, name, raw)
        except ValidationError as exc:
            status = 404 if "not found" in str(exc) else 400
            return render_worlds(request, str(exc), status,
                                 open_route=True, route_focus=name)
        except Exception as exc:
            return render_worlds(request, f"route generation failed: {exc}", 500,
                                 open_route=True, route_focus=name)
        return RedirectResponse(f"/worlds?route={name}", status_code=303)

    @app.get("/worlds/{name}/route.json")
    async def world_route_json(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        if not valid_name(name):
            return HTMLResponse("bad name", status_code=404)
        world_dir = manager.worlds_dir / name
        if not world_dir.is_dir():
            return HTMLResponse("not found", status_code=404)
        try:
            world = validate_world_dir(world_dir)
        except ValidationError as exc:
            return HTMLResponse(str(exc), status_code=404)
        route = load_world_route(world_dir, world=world)
        if route is None:
            return HTMLResponse("route.json not found", status_code=404)
        return JSONResponse(route)

    @app.get("/worlds/{name}/route.png")
    async def world_route_png(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            png = world_route_preview(manager.worlds_dir, name)
        except ValidationError as exc:
            status = 404 if "not found" in str(exc) else 400
            return HTMLResponse(str(exc), status_code=status)
        except Exception as exc:
            return HTMLResponse(f"route preview failed: {exc}", status_code=500)
        return Response(content=png, media_type="image/png")

    @app.get("/worlds/{name}/route.h")
    async def world_route_header_download(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            header = world_route_header(manager.worlds_dir, name)
        except ValidationError as exc:
            status = 404 if "not found" in str(exc) else 400
            return HTMLResponse(str(exc), status_code=status)
        except Exception as exc:
            return HTMLResponse(f"route header generation failed: {exc}", status_code=500)
        return Response(
            content=header,
            media_type="text/x-chdr; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}_route.h"'},
        )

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
            return render_vehicles(request, "vehicle.json is required", 400,
                                   open_upload=True)
        try:
            data = await vf.read()
            upload_vehicle(manager.vehicles_dir, name, data, overwrite=overwrite)
        except ValidationError as exc:
            return render_vehicles(request, str(exc), 400, open_upload=True)
        except Exception as exc:
            return render_vehicles(request, f"upload failed: {exc}", 500, open_upload=True)
        return RedirectResponse("/vehicles", status_code=303)

    @app.post("/vehicles/generate")
    async def vehicles_generate(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        try:
            create_vehicle_from_form(manager.vehicles_dir, form)
        except ValidationError as exc:
            return render_vehicles(request, str(exc), 400, open_gen=True)
        except Exception as exc:
            return render_vehicles(request, f"generate failed: {exc}", 500, open_gen=True)
        return RedirectResponse("/vehicles", status_code=303)

    @app.post("/vehicles/{name}/delete")
    async def vehicles_delete(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            delete_vehicle(manager.vehicles_dir, name)
        except ValidationError as exc:
            status = 404 if "not found" in str(exc) else 400
            return render_vehicles(request, str(exc), status)
        except Exception as exc:
            return render_vehicles(request, f"delete failed: {exc}", 500)
        return RedirectResponse("/vehicles", status_code=303)

    # -- headless HTTP jobs for zero-environment agents --------------------

    def _api_unauthorized() -> JSONResponse:
        return JSONResponse({"error": "unauthorized"}, status_code=401)

    @app.post("/api/v1/headless/runs")
    async def headless_submit(request: Request):
        if not auth.is_authorized(request):
            return _api_unauthorized()
        identity = request.headers.get("authorization", "")
        if not identity:
            identity = request.client.host if request.client else "unknown"
        try:
            job_manager.allow_submit(identity)
        except JobLimitExceeded as exc:
            return JSONResponse({"error": str(exc)}, status_code=429)
        try:
            form = await request.form()
        except Exception:
            return JSONResponse({"error": "invalid form"}, status_code=400)
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            return JSONResponse({"error": "file is required"}, status_code=400)
        world = str(form.get("world", "")).strip()
        vehicle = str(form.get("vehicle", "")).strip()
        envconfig = str(form.get("envconfig", "")).strip() or None
        if not world or not vehicle:
            return JSONResponse(
                {"error": "world and vehicle are required"}, status_code=400)
        mode = str(form.get("mode", "")).strip().lower() or None
        if mode not in (None, "realtime", "fast"):
            return JSONResponse({"error": "mode must be realtime or fast"}, status_code=400)
        timeout_s: Optional[float] = None
        raw_timeout = str(form.get("timeout_s", "")).strip()
        if raw_timeout:
            try:
                timeout_s = float(raw_timeout)
            except ValueError:
                return JSONResponse({"error": "timeout_s must be a number"}, status_code=400)
            if not math.isfinite(timeout_s) or timeout_s <= 0:
                return JSONResponse({"error": "timeout_s must be > 0"}, status_code=400)
            timeout_s = min(timeout_s, 3600.0)
        limit = workspace.max_upload_bytes()
        try:
            data = await upload.read(limit + 1)
        except Exception as exc:
            return JSONResponse({"error": f"upload failed: {exc}"}, status_code=400)
        if len(data) > limit:
            return JSONResponse({"error": "upload too large"}, status_code=413)
        try:
            job = await job_manager.create_job(
                world=world, vehicle=vehicle, envconfig=envconfig,
                filename=upload.filename or "", data=data,
                webots_mode=mode, timeout_s=timeout_s)
        except ValidationError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except JobLimitExceeded as exc:
            return JSONResponse({"error": str(exc)}, status_code=429)
        except SessionLimitExceeded as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except SessionError as exc:
            return JSONResponse({"error": str(exc)}, status_code=500)
        active = job.get("status") in ("queued", "running", "preparing")
        return JSONResponse(job_manager.result_payload(job["job_id"]),
                            status_code=202 if active else 200)

    @app.get("/api/v1/headless/runs/{job_id}")
    async def headless_status(request: Request, job_id: str):
        if not auth.is_authorized(request):
            return _api_unauthorized()
        try:
            return JSONResponse(job_manager.result_payload(job_id))
        except JobNotFound:
            return JSONResponse({"error": "job not found"}, status_code=404)

    @app.get("/api/v1/headless/runs/{job_id}/result")
    async def headless_result(request: Request, job_id: str):
        if not auth.is_authorized(request):
            return _api_unauthorized()
        try:
            payload = job_manager.result_payload(job_id)
            payload["logs"] = job_manager.log_names(job_id)
            return JSONResponse(payload)
        except JobNotFound:
            return JSONResponse({"error": "job not found"}, status_code=404)

    @app.get("/api/v1/headless/runs/{job_id}/shell")
    async def headless_shell(request: Request, job_id: str):
        if not auth.is_authorized(request):
            return _api_unauthorized()
        try:
            text = job_manager.shell_text(job_id)
        except JobNotFound:
            return JSONResponse({"error": "job not found"}, status_code=404)
        return Response(text, media_type="text/plain; charset=utf-8")

    @app.get("/api/v1/headless/runs/{job_id}/logs")
    async def headless_logs(request: Request, job_id: str):
        if not auth.is_authorized(request):
            return _api_unauthorized()
        try:
            job_manager.get(job_id)
        except JobNotFound:
            return JSONResponse({"error": "job not found"}, status_code=404)
        base = f"/api/v1/headless/runs/{job_id}/logs"
        logs = []
        for item in job_manager.log_names(job_id):
            logs.append({**item, "url": f"{base}/{item['name']}"})
        return JSONResponse({"job_id": job_id, "logs": logs})

    @app.get("/api/v1/headless/runs/{job_id}/logs/{name}")
    async def headless_log_file(request: Request, job_id: str, name: str):
        if not auth.is_authorized(request):
            return _api_unauthorized()
        try:
            job_manager.get(job_id)
        except JobNotFound:
            return JSONResponse({"error": "job not found"}, status_code=404)
        text = job_manager.log_text(job_id, name)
        if text is None:
            return JSONResponse({"error": "log not found"}, status_code=404)
        return Response(text, media_type="text/plain; charset=utf-8")

    return app


app = create_app()
