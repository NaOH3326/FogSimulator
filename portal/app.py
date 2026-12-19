"""FogSim web portal application factory.

Routes live in ``portal/routes/``; shared rendering/MJPEG helpers live in
``portal/web.py``.
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import auth
from .gateway import GatewayServer
from .jobs import HeadlessJobManager
from .routes import register_routes
from .sessions import SessionManager
from .web import PortalContext, static_url

HERE = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(HERE / "templates"))
TEMPLATES.env.globals["static_url"] = static_url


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
    ctx = PortalContext(app, manager, job_manager, TEMPLATES)
    register_routes(app, ctx)
    return app


app = create_app()
