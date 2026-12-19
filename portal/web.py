"""Shared web helpers and the portal context passed to route modules."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np
from fastapi import FastAPI, Request
from fastapi.templating import Jinja2Templates

from core.envconfig import resolve_envconfig
from core.state import FMT_JPEG

from .envconfigs import builder_schema, list_envconfigs
from .envutil import env_int
from .generators import vehicle_form_values
from .vehicles import list_vehicles
from .worlds import list_worlds

HERE = Path(__file__).resolve().parent


def static_url(name: str) -> str:
    """Return a versioned /static URL so upgraded JS/CSS is not cache-stale."""
    path = HERE / "static" / name
    try:
        st = path.stat()
        version = f"{st.st_mtime_ns:x}-{st.st_size:x}"
    except OSError:
        version = "0"
    return f"/static/{name}?v={version}"


def mjpeg_quality() -> int:
    return env_int("FOGSIM_MJPEG_QUALITY", 88, lo=1, hi=100)


def algo_timeout_ms() -> int:
    return env_int("FOGSIM_ALGO_TIMEOUT_MS", 1000, lo=50)


_MJPEG_CACHE: "OrderedDict[Tuple[Any, ...], bytes]" = OrderedDict()
_MJPEG_LOCK = threading.Lock()
_MJPEG_CACHE_MAX = 128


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
    return os.environ.get("FOGSIM_PUBLIC_HOST") or host_only(
        request.headers.get("host", ""))


class PortalContext:
    """Holds shared portal services and render/stream helpers for routes."""

    def __init__(self, app: FastAPI, manager, job_manager,
                 templates: Jinja2Templates):
        self.app = app
        self.manager = manager
        self.job_manager = job_manager
        self.templates = templates

    def base_ctx(self, request: Request) -> Dict[str, Any]:
        return {"request": request, "api_host": public_host(request),
                "api_port": self.manager.api_port}

    def render_index(self, request: Request, error: Optional[str] = None,
                     status: int = 200):
        manager = self.manager
        return self.templates.TemplateResponse(
            request=request, name="index.html",
            context={**self.base_ctx(request),
                     "sessions": manager.list_sessions(),
                     "worlds": list_worlds(manager.worlds_dir),
                     "vehicles": list_vehicles(manager.vehicles_dir),
                     "envconfigs": list_envconfigs(manager.envconfigs_dir),
                     "error": error}, status_code=status)

    def session_page_ctx(self, request: Request, row: Dict[str, Any]):
        sid = row["id"]
        return {**self.base_ctx(request), "row": row, "sid": sid,
                "recordings": self.manager.recording.list(sid),
                "recording_active": bool(self.manager.recording.active(sid))}

    def render_envconfigs(self, request: Request, error: Optional[str] = None,
                          status: int = 200, notice: Optional[str] = None):
        items = list_envconfigs(self.manager.envconfigs_dir)
        presets = {e["name"]: e["envconfig"] for e in items
                   if e["valid"] and e.get("envconfig")}
        return self.templates.TemplateResponse(
            request=request, name="envconfigs.html",
            context={**self.base_ctx(request),
                     "envconfigs": items,
                     "schema": builder_schema(),
                     "presets": presets,
                     "error": error, "notice": notice}, status_code=status)

    def render_worlds(self, request: Request, error: Optional[str] = None,
                      status: int = 200, open_gen: bool = False,
                      open_upload: bool = False, open_route: bool = False,
                      route_focus: str = "", edit_world: Optional[Dict[str, Any]] = None):
        return self.templates.TemplateResponse(
            request=request, name="worlds.html",
            context={**self.base_ctx(request),
                     "worlds": list_worlds(self.manager.worlds_dir),
                     "error": error, "open_gen": open_gen,
                     "open_upload": open_upload, "open_route": open_route,
                     "route_focus": route_focus, "edit_world": edit_world},
            status_code=status)

    def render_vehicles(self, request: Request, error: Optional[str] = None,
                        status: int = 200, open_gen: bool = False,
                        open_upload: bool = False,
                        edit_vehicle: Optional[Dict[str, Any]] = None):
        return self.templates.TemplateResponse(
            request=request, name="vehicles.html",
            context={**self.base_ctx(request),
                     "vehicles": list_vehicles(self.manager.vehicles_dir),
                     "error": error, "open_gen": open_gen,
                     "open_upload": open_upload, "edit_vehicle": edit_vehicle,
                     "vf": vehicle_form_values(edit_vehicle)}, status_code=status)

    def session_env_quality_cap(self, sid: str) -> int:
        try:
            p = self.manager.session_dir(sid) / "envconfig.json"
            if p.is_file():
                env = resolve_envconfig(json.loads(p.read_text(encoding="utf-8")))
                return int(env["camera"]["jpeg_quality_cap"])
        except Exception:
            pass
        return 100

    @staticmethod
    def _mjpeg_part(jpg: bytes) -> bytes:
        return (b"--frame\r\nContent-Type: image/jpeg\r\n"
                + f"Content-Length: {len(jpg)}\r\n\r\n".encode("ascii")
                + jpg + b"\r\n")

    async def _mjpeg_stream(self, request: Request, row: Dict[str, Any], fetch):
        buf = None
        last_key = None
        while True:
            if await request.is_disconnected():
                break
            if buf is None:
                try:
                    buf = self.manager.open_buffer(row["id"])
                except Exception:
                    buf = None
                if buf is None:
                    await asyncio.sleep(0.05)
                    continue
            item = await fetch(buf)
            if item is None:
                await asyncio.sleep(0.005)
                continue
            key, jpg = item
            if key == last_key:
                await asyncio.sleep(0.005)
                continue
            last_key = key
            yield self._mjpeg_part(jpg)
            await asyncio.sleep(0.001)

    async def mjpeg_generator(self, request: Request, sid: str, slot_name: str):
        row = self.manager.get_active_by_sid(sid)
        if row is None:
            return
        base_q = mjpeg_quality()
        quality = base_q
        if slot_name == "cam":
            quality = max(1, min(base_q, self.session_env_quality_cap(row["id"])))

        async def fetch(buf):
            slot = buf.processed if slot_name == "cam" else buf.free
            try:
                frame = slot.read()
            except Exception:
                return None
            m = frame.meta
            if not m.valid:
                return None
            if len(frame.pixels) != int(m.width) * int(m.height) * 3:
                return None
            arr = np.frombuffer(frame.pixels, dtype=np.uint8).reshape(
                m.height, m.width, 3)
            jpg = await encode_jpeg_cached(row["id"], slot_name, m.epoch, m.seq,
                                           quality, arr)
            if not jpg:
                return None
            return (int(m.epoch), int(m.seq)), jpg

        async for chunk in self._mjpeg_stream(request, row, fetch):
            yield chunk

    async def user_mjpeg_generator(self, request: Request, sid: str):
        """Passthrough stream of lower-controller PUT_PROC JPEGs (no re-encode)."""
        row = self.manager.get_active_by_sid(sid)
        if row is None:
            return

        async def fetch(buf):
            try:
                frame = buf.user.read()
            except Exception:
                return None
            m = frame.meta
            if (not m.valid or m.format != FMT_JPEG or not frame.pixels
                    or len(frame.pixels) != int(m.bytes)):
                return None
            return (int(m.epoch), int(m.seq)), frame.pixels

        async for chunk in self._mjpeg_stream(request, row, fetch):
            yield chunk
