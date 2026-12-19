"""Route registration modules for the FogSim web portal."""

from __future__ import annotations

from .api_assets import register_api_asset_routes
from .assets import register_asset_routes
from .auth import register_auth_routes
from .headless import register_headless_routes
from .pages import register_page_routes
from .recordings import register_recording_routes
from .sessions import register_session_routes
from .streams import register_stream_routes


def register_routes(app, ctx) -> None:
    register_auth_routes(app, ctx)
    register_page_routes(app, ctx)
    register_session_routes(app, ctx)
    register_stream_routes(app, ctx)
    register_recording_routes(app, ctx)
    register_asset_routes(app, ctx)
    register_api_asset_routes(app, ctx)
    register_headless_routes(app, ctx)
