"""HTML pages and read-only session status/log endpoints."""

from __future__ import annotations

import html
import json

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from .. import auth
from ..web import public_host


def register_page_routes(app: FastAPI, ctx) -> None:
    manager = ctx.manager
    templates = ctx.templates

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        return ctx.render_index(request)

    @app.get("/s/{sid}", response_class=HTMLResponse)
    async def session_page(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_sid(sid)
        if row is None:
            return HTMLResponse("Session not active (404)", status_code=404)
        return templates.TemplateResponse(
            request=request, name="session.html",
            context=ctx.session_page_ctx(request, row))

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
        cfg_info = ""
        try:
            buf = manager.open_buffer(row["id"])
            if buf is not None:
                _, sim_time_ns = buf.sim_counters()
                sim_state = "paused" if buf.sim_state() == 1 else "running"
                try:
                    seq = buf.processed.read().meta.seq
                except Exception:
                    seq = -1
                try:
                    cfg = buf.read_cam_config_request()
                    cfg_info = (f"{cfg.width}x{cfg.height} "
                                f"{'gray' if cfg.mode else 'color'} q{cfg.quality} "
                                f"fps={cfg.fps or 'src'}")
                except Exception:
                    cfg_info = ""
        except Exception:
            pass
        renderer = ""
        try:
            info_path = manager.session_dir(row["id"]) / "session.json"
            if info_path.is_file():
                info = json.loads(info_path.read_text(encoding="utf-8"))
                renderer = str(info.get("renderer") or "")
        except Exception:
            renderer = ""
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
