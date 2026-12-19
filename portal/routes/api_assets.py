"""JSON management API for Worlds, Vehicles and Envconfigs (Bearer or cookie auth)."""

from __future__ import annotations

import copy
import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.datastructures import UploadFile

from core.envconfig import resolve_envconfig

from .. import auth
from ..envconfigs import (
    delete_envconfig, list_envconfigs, upload_envconfig, validate_envconfig_data,
    validate_envconfig_file,
)
from ..generators import create_route_from_form, world_route_header
from ..validation import NAME_HINT, ValidationError, valid_name
from ..vehicles import (
    delete_vehicle, list_vehicles, upload_vehicle, validate_vehicle_data,
    validate_vehicle_file,
)
from ..worlds import (
    MAX_UPLOAD_BYTES, delete_world, list_worlds, load_world_route, upload_world,
    validate_world_data, validate_world_dir,
)


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _unauthorized() -> JSONResponse:
    return JSONResponse({"error": "unauthorized"}, status_code=401)


def _error(exc: Exception, status: int | None = None) -> JSONResponse:
    if status is None:
        msg = str(exc)
        if "not found" in msg or msg in (
                "world.json is missing", "vehicle file is missing",
                "envconfig file is missing"):
            status = 404
        elif "already exists" in msg:
            status = 409
        else:
            status = 400
    return JSONResponse({"error": str(exc)}, status_code=status)


def _bad_name() -> JSONResponse:
    return JSONResponse({"error": "bad name"}, status_code=404)


async def _json_body(request: Request) -> Dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        raise ValidationError(["request body must be valid JSON"])
    if not isinstance(body, dict):
        raise ValidationError(["request body must be a JSON object"])
    return body


async def _read_bytes(value: Any, limit: int) -> bytes:
    if isinstance(value, UploadFile):
        return await value.read(limit + 1)
    return str(value).encode("utf-8")


def _deep_merge(base: Any, patch: Any) -> Any:
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    out = copy.deepcopy(base) if isinstance(base, dict) else {}
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _write_world_json(world_dir: Path, world: Dict[str, Any]) -> None:
    tmp = world_dir / f".world.tmp-{uuid.uuid4().hex[:8]}"
    tmp.write_text(json.dumps(world, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    try:
        os.replace(tmp, world_dir / "world.json")
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def register_api_asset_routes(app: FastAPI, ctx) -> None:
    manager = ctx.manager

    @app.get("/api/v1/worlds")
    async def api_worlds_list(request: Request):
        if not auth.is_authorized(request):
            return _unauthorized()
        return JSONResponse({"worlds": list_worlds(manager.worlds_dir)})

    @app.get("/api/v1/worlds/{name}")
    async def api_world_get(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        world_dir = manager.worlds_dir / name
        if not world_dir.is_dir():
            return JSONResponse({"error": f"world '{name}' not found"}, status_code=404)
        try:
            world = validate_world_dir(world_dir)
            route = load_world_route(world_dir, world=world)
        except ValidationError as exc:
            return _error(exc, 400)
        return JSONResponse({"name": name, "world": world,
                             "has_route": route is not None})

    @app.post("/api/v1/worlds")
    async def api_world_create(request: Request, overwrite: str = ""):
        if not auth.is_authorized(request):
            return _unauthorized()
        try:
            form = await request.form()
        except Exception:
            return JSONResponse({"error": "invalid form"}, status_code=400)
        wf = form.get("world_json")
        if wf is None:
            wf = form.get("world")
        tf = form.get("track_png")
        if tf is None:
            tf = form.get("track")
        if wf is None or tf is None:
            return JSONResponse(
                {"error": "world_json and track_png are required"}, status_code=400)
        try:
            world_bytes = await _read_bytes(wf, MAX_UPLOAD_BYTES)
            track_bytes = await _read_bytes(tf, MAX_UPLOAD_BYTES)
            if len(world_bytes) > MAX_UPLOAD_BYTES or len(track_bytes) > MAX_UPLOAD_BYTES:
                raise ValidationError(["uploaded file exceeds 10MiB limit"])
            try:
                world = json.loads(world_bytes.decode("utf-8"))
            except Exception as exc:
                raise ValidationError([f"world_json is not valid JSON: {exc}"])
            if not isinstance(world, dict):
                raise ValidationError(["world_json must be a JSON object"])
            name = str(form.get("name", "")).strip() or str(world.get("id", "")).strip()
            if not valid_name(name):
                raise ValidationError([NAME_HINT])
            world["id"] = name
            world.setdefault("schema_version", 1)
            payload = json.dumps(world, ensure_ascii=False, indent=2).encode("utf-8")
            overwrite_flag = _truthy(overwrite) or _truthy(form.get("overwrite"))
            dest = upload_world(manager.worlds_dir, name, payload, track_bytes,
                                overwrite=overwrite_flag)
            stored = validate_world_dir(dest)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"create failed: {exc}"}, status_code=500)
        return JSONResponse({"name": dest.name, "world": stored}, status_code=201)

    @app.patch("/api/v1/worlds/{name}")
    async def api_world_patch(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        world_dir = manager.worlds_dir / name
        if not world_dir.is_dir():
            return JSONResponse({"error": f"world '{name}' not found"}, status_code=404)
        try:
            world = validate_world_dir(world_dir)
            body = await _json_body(request)
            if set(body.keys()) == {"world"} and isinstance(body["world"], dict):
                body = body["world"]
            if "id" in body and body["id"] != name:
                raise ValidationError(["id must equal world name"])
            if "schema_version" in body and body["schema_version"] != 1:
                raise ValidationError(["schema_version must be 1"])
            patch = {k: v for k, v in body.items() if k not in ("id", "schema_version")}
            merged = _deep_merge(world, patch)
            merged["schema_version"] = 1
            merged["id"] = name
            validate_world_data(merged, name=name, directory=world_dir)
            old_track = world.get("track") if isinstance(world.get("track"), dict) else {}
            _write_world_json(world_dir, merged)
            if (old_track.get("width_m") != merged["track"]["width_m"]
                    or old_track.get("height_m") != merged["track"]["height_m"]):
                try:
                    (world_dir / "route.json").unlink()
                except FileNotFoundError:
                    pass
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"update failed: {exc}"}, status_code=500)
        return JSONResponse({"name": name, "world": merged})

    @app.delete("/api/v1/worlds/{name}")
    async def api_world_delete(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        try:
            delete_world(manager.worlds_dir, name)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"delete failed: {exc}"}, status_code=500)
        return JSONResponse({"deleted": name})


    @app.get("/api/v1/worlds/{name}/track.png")
    async def api_world_track(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        path = manager.worlds_dir / name / "track.png"
        if not path.is_file():
            return JSONResponse({"error": "track.png not found"}, status_code=404)
        return FileResponse(str(path), media_type="image/png")

    @app.get("/api/v1/worlds/{name}/route")
    async def api_world_route_get(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        world_dir = manager.worlds_dir / name
        if not world_dir.is_dir():
            return JSONResponse({"error": f"world '{name}' not found"}, status_code=404)
        try:
            world = validate_world_dir(world_dir)
        except ValidationError as exc:
            return _error(exc, 400)
        route = load_world_route(world_dir, world=world)
        if route is None:
            return JSONResponse({"error": "route.json not found"}, status_code=404)
        return JSONResponse(route)

    @app.post("/api/v1/worlds/{name}/route")
    async def api_world_route_create(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        try:
            try:
                raw = await request.json()
            except Exception:
                raise ValidationError(["request body must be valid JSON"])
            if isinstance(raw, list):
                waypoints = raw
            elif isinstance(raw, dict):
                waypoints = raw.get("waypoints", [])
            else:
                raise ValidationError(["request body must be a JSON object or list"])
            route = create_route_from_form(manager.worlds_dir, name, waypoints)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"route generation failed: {exc}"},
                                status_code=500)
        return JSONResponse(route)

    @app.get("/api/v1/worlds/{name}/route.h")
    async def api_world_route_header(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        try:
            header = world_route_header(manager.worlds_dir, name)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"route header failed: {exc}"},
                                status_code=500)
        return PlainTextResponse(header, media_type="text/x-chdr; charset=utf-8")


    @app.get("/api/v1/vehicles")
    async def api_vehicles_list(request: Request):
        if not auth.is_authorized(request):
            return _unauthorized()
        return JSONResponse({"vehicles": list_vehicles(manager.vehicles_dir)})

    @app.get("/api/v1/vehicles/{name}")
    async def api_vehicle_get(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        path = manager.vehicles_dir / f"{name}.json"
        if not path.is_file():
            return JSONResponse({"error": f"vehicle '{name}' not found"}, status_code=404)
        try:
            vehicle = validate_vehicle_file(path)
        except ValidationError as exc:
            return _error(exc, 400)
        return JSONResponse({"name": name, "vehicle": vehicle})

    @app.post("/api/v1/vehicles")
    async def api_vehicle_create(request: Request, overwrite: str = ""):
        if not auth.is_authorized(request):
            return _unauthorized()
        try:
            body = await _json_body(request)
            name = str(body.get("id", "")).strip()
            if not valid_name(name):
                raise ValidationError([NAME_HINT])
            body["id"] = name
            body.setdefault("schema_version", 1)
            validate_vehicle_data(body, name=name)
            payload = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
            dest = upload_vehicle(manager.vehicles_dir, name, payload,
                                  overwrite=_truthy(overwrite))
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"create failed: {exc}"}, status_code=500)
        return JSONResponse({"name": name, "vehicle": validate_vehicle_file(dest)},
                            status_code=201)

    async def _vehicle_replace(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        try:
            body = await _json_body(request)
            body["schema_version"] = 1
            body["id"] = name
            validate_vehicle_data(body, name=name)
            payload = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
            dest = upload_vehicle(manager.vehicles_dir, name, payload, overwrite=True)
            stored = validate_vehicle_file(dest)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"update failed: {exc}"}, status_code=500)
        return JSONResponse({"name": name, "vehicle": stored})

    @app.put("/api/v1/vehicles/{name}")
    async def api_vehicle_put(request: Request, name: str):
        return await _vehicle_replace(request, name)

    @app.patch("/api/v1/vehicles/{name}")
    async def api_vehicle_patch(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        path = manager.vehicles_dir / f"{name}.json"
        if not path.is_file():
            return JSONResponse({"error": f"vehicle '{name}' not found"}, status_code=404)
        try:
            vehicle = validate_vehicle_file(path)
            body = await _json_body(request)
            if "id" in body and body["id"] != name:
                raise ValidationError(["id must equal vehicle name"])
            if "schema_version" in body and body["schema_version"] != 1:
                raise ValidationError(["schema_version must be 1"])
            patch = {k: v for k, v in body.items() if k not in ("id", "schema_version")}
            merged = _deep_merge(vehicle, patch)
            merged["schema_version"] = 1
            merged["id"] = name
            validate_vehicle_data(merged, name=name)
            payload = json.dumps(merged, ensure_ascii=False, indent=2).encode("utf-8")
            dest = upload_vehicle(manager.vehicles_dir, name, payload, overwrite=True)
            stored = validate_vehicle_file(dest)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"update failed: {exc}"}, status_code=500)
        return JSONResponse({"name": name, "vehicle": stored})

    @app.delete("/api/v1/vehicles/{name}")
    async def api_vehicle_delete(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        try:
            delete_vehicle(manager.vehicles_dir, name)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"delete failed: {exc}"}, status_code=500)
        return JSONResponse({"deleted": name})


    @app.get("/api/v1/envconfigs")
    async def api_envconfigs_list(request: Request):
        if not auth.is_authorized(request):
            return _unauthorized()
        return JSONResponse({"envconfigs": list_envconfigs(manager.envconfigs_dir)})

    @app.get("/api/v1/envconfigs/{name}")
    async def api_envconfig_get(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        path = manager.envconfigs_dir / f"{name}.json"
        if not path.is_file():
            return JSONResponse({"error": f"envconfig '{name}' not found"}, status_code=404)
        try:
            env = validate_envconfig_file(path)
        except ValidationError as exc:
            return _error(exc, 400)
        return JSONResponse({"name": name, "envconfig": env})

    @app.post("/api/v1/envconfigs")
    async def api_envconfig_create(request: Request, overwrite: str = "", name: str = ""):
        if not auth.is_authorized(request):
            return _unauthorized()
        try:
            body = await _json_body(request)
            if name.strip():
                body["id"] = name.strip()
            env_name = str(body.get("id", "")).strip()
            if not valid_name(env_name):
                raise ValidationError([NAME_HINT])
            body["id"] = env_name
            body.setdefault("schema_version", 1)
            payload = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
            dest = upload_envconfig(manager.envconfigs_dir, env_name, payload,
                                    overwrite=_truthy(overwrite))
            stored = validate_envconfig_file(dest)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"create failed: {exc}"}, status_code=500)
        return JSONResponse({"name": env_name, "envconfig": stored}, status_code=201)

    @app.put("/api/v1/envconfigs/{name}")
    async def api_envconfig_put(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        try:
            body = await _json_body(request)
            body["schema_version"] = 1
            body["id"] = name
            payload = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
            dest = upload_envconfig(manager.envconfigs_dir, name, payload, overwrite=True)
            stored = validate_envconfig_file(dest)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"update failed: {exc}"}, status_code=500)
        return JSONResponse({"name": name, "envconfig": stored})

    @app.patch("/api/v1/envconfigs/{name}")
    async def api_envconfig_patch(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        if not valid_name(name):
            return _bad_name()
        path = manager.envconfigs_dir / f"{name}.json"
        if not path.is_file():
            return JSONResponse({"error": f"envconfig '{name}' not found"}, status_code=404)
        try:
            env = validate_envconfig_file(path)
            body = await _json_body(request)
            if "id" in body and body["id"] != name:
                raise ValidationError(["id must equal envconfig name"])
            if "schema_version" in body and body["schema_version"] != 1:
                raise ValidationError(["schema_version must be 1"])
            patch = {k: v for k, v in body.items() if k not in ("id", "schema_version")}
            merged_raw = _deep_merge(env, patch)
            merged_raw["schema_version"] = 1
            merged_raw["id"] = name
            validate_envconfig_data(merged_raw, name=name)
            merged = resolve_envconfig(merged_raw)
            payload = json.dumps(merged, ensure_ascii=False, indent=2).encode("utf-8")
            dest = upload_envconfig(manager.envconfigs_dir, name, payload,
                                    overwrite=True)
            stored = validate_envconfig_file(dest)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"update failed: {exc}"}, status_code=500)
        return JSONResponse({"name": name, "envconfig": stored})

    @app.delete("/api/v1/envconfigs/{name}")
    async def api_envconfig_delete(request: Request, name: str):
        if not auth.is_authorized(request):
            return _unauthorized()
        try:
            delete_envconfig(manager.envconfigs_dir, name)
        except ValidationError as exc:
            return _error(exc)
        except Exception as exc:
            return JSONResponse({"error": f"delete failed: {exc}"}, status_code=500)
        return JSONResponse({"deleted": name})

