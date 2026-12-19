"""Headless HTTP run API for zero-environment agents."""

from __future__ import annotations

import math

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import UploadFile

from .. import auth, workspace
from ..jobs import JobLimitExceeded, JobNotFound
from ..sessions import SessionError, SessionLimitExceeded
from ..validation import ValidationError


def register_headless_routes(app: FastAPI, ctx) -> None:
    job_manager = ctx.job_manager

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
        timeout_s = None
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

    @app.post("/api/v1/headless/runs/{job_id}/cancel")
    async def headless_cancel(request: Request, job_id: str):
        if not auth.is_authorized(request):
            return _api_unauthorized()
        try:
            payload = await job_manager.cancel_job(job_id)
        except JobNotFound:
            return JSONResponse({"error": "job not found"}, status_code=404)
        return JSONResponse(payload)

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
