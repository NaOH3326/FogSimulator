"""Server-side recording start/stop/list/download routes."""

from __future__ import annotations

import asyncio
import html
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from .. import auth
from ..formutil import wants_json
from ..recording import RecordingError
from ..sessions import SessionNotFound
from ..validation import valid_name


def register_recording_routes(app: FastAPI, ctx) -> None:
    manager = ctx.manager

    @app.post("/s/{sid}/recordings/start")
    async def recording_start(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        ajax = wants_json(request)
        try:
            await asyncio.to_thread(manager.recording.start, sid)
        except SessionNotFound:
            if ajax:
                return JSONResponse({"ok": False, "error": "no active session"},
                                    status_code=404)
            return HTMLResponse("no active session", status_code=404)
        except RecordingError as exc:
            if ajax:
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)
            return HTMLResponse(html.escape(str(exc)), status_code=409)
        if ajax:
            return JSONResponse({"ok": True, "message": "已开始录像"})
        return RedirectResponse(f"/s/{sid}", status_code=303)

    @app.post("/s/{sid}/recordings/stop")
    async def recording_stop(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        ajax = wants_json(request)
        try:
            await asyncio.to_thread(manager.recording.stop, sid)
        except Exception as exc:
            if ajax:
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
            return HTMLResponse(html.escape(str(exc)), status_code=500)
        if ajax:
            return JSONResponse({"ok": True, "message": "已停止录像"})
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
