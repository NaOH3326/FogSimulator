"""MJPEG video streams and Algo View state endpoint."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from core.state import FMT_JPEG

from .. import auth
from ..web import algo_timeout_ms


def register_stream_routes(app: FastAPI, ctx) -> None:
    manager = ctx.manager

    @app.get("/s/{sid}/user.mjpg")
    async def user_stream(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        return StreamingResponse(
            ctx.user_mjpeg_generator(request, sid),
            media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/s/{sid}/user/state")
    async def user_state(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        row = manager.get_active_by_sid(sid)
        if row is None:
            return JSONResponse({"error": "no active session"}, status_code=404)
        timeout_ms = algo_timeout_ms()
        gw = getattr(ctx.app.state, "gateway", None)
        if gw is not None:
            stats = gw.algo_stats(row["id"], timeout_ms)
        else:
            stats = {"has_signal": False, "connected": False, "age_ms": None,
                     "timeout_ms": timeout_ms, "fps": 0.0}
        frame_valid = False
        seq = width = height = mode = quality = 0
        try:
            buf = manager.open_buffer(row["id"])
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
            ctx.mjpeg_generator(request, sid, "cam"),
            media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/s/{sid}/free.mjpg")
    async def free_stream(request: Request, sid: str):
        if (r := auth.require_login(request)) is not None:
            return r
        return StreamingResponse(
            ctx.mjpeg_generator(request, sid, "free"),
            media_type="multipart/x-mixed-replace; boundary=frame")
