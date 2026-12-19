"""Session creation, lifecycle controls, code upload/compile/run and delete."""

from __future__ import annotations

import asyncio
import html

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.datastructures import UploadFile

from .. import auth, workspace
from ..sessions import (
    InvalidSessionState, SessionError, SessionLimitExceeded, SessionNotFound,
)
from ..validation import ValidationError


def register_session_routes(app: FastAPI, ctx) -> None:
    manager = ctx.manager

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
            return ctx.render_index(request, str(exc), 409)
        except ValidationError as exc:
            return ctx.render_index(request, str(exc), 400)
        except SessionError as exc:
            return ctx.render_index(request, str(exc), 500)
        return RedirectResponse(f"/s/{row['id']}", status_code=303)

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
                gw = getattr(ctx.app.state, "gateway", None)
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
            return HTMLResponse(f"upload exceeds {limit} byte limit", status_code=413)
        try:
            await asyncio.to_thread(
                manager.upload_workspace, sid, data, upload.filename or "")
        except ValidationError as exc:
            return HTMLResponse(f"upload rejected: {html.escape(str(exc))}", status_code=400)
        except SessionNotFound:
            return HTMLResponse("no active session", status_code=404)
        except (InvalidSessionState, SessionError) as exc:
            return HTMLResponse(html.escape(str(exc)), status_code=409)
        return RedirectResponse(f"/s/{sid}", status_code=303)

    @app.post("/s/{sid}/compile")
    async def session_compile(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            await asyncio.to_thread(manager.stop_program, sid, True)
            await asyncio.to_thread(manager.compile_sid, sid)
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
                manager.append_shell(sid, "[program] stopped by user")
        except SessionNotFound:
            return HTMLResponse("no active session", status_code=404)
        return RedirectResponse(f"/s/{sid}", status_code=303)
