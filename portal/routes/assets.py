"""Envconfig, World and Vehicle management routes."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import (
    FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response,
)

from .. import auth
from ..envconfigs import (
    create_envconfig_from_form, delete_envconfig, upload_envconfig,
)
from ..generators import (
    create_route_from_form, create_vehicle_from_form,
    create_world_from_image_form, create_world_from_shape_form,
    update_vehicle_from_form, update_world_from_image_form,
    world_route_header, world_route_preview,
)
from ..validation import ValidationError, valid_name
from ..vehicles import delete_vehicle, upload_vehicle, validate_vehicle_file
from ..worlds import (
    delete_world, load_world_route, set_world_background, upload_world,
    validate_world_dir,
)


def register_asset_routes(app: FastAPI, ctx) -> None:
    manager = ctx.manager

    @app.get("/envconfigs", response_class=HTMLResponse)
    async def envconfigs_page(request: Request, created: str = ""):
        if (r := auth.require_login(request)) is not None:
            return r
        notice = f"已保存 Envconfig: {created}" if created and valid_name(created) else None
        return ctx.render_envconfigs(request, notice=notice)

    @app.post("/envconfigs/create")
    async def envconfigs_create(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        try:
            dest = create_envconfig_from_form(manager.envconfigs_dir, form)
        except ValidationError as exc:
            return ctx.render_envconfigs(request, str(exc), 400)
        except Exception as exc:
            return ctx.render_envconfigs(request, f"create failed: {exc}", 500)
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
            return ctx.render_envconfigs(request, "envconfig.json is required", 400)
        try:
            data = await ef.read()
            upload_envconfig(manager.envconfigs_dir, name, data, overwrite=overwrite)
        except ValidationError as exc:
            return ctx.render_envconfigs(request, str(exc), 400)
        except Exception as exc:
            return ctx.render_envconfigs(request, f"upload failed: {exc}", 500)
        return RedirectResponse("/envconfigs", status_code=303)

    @app.post("/envconfigs/{name}/delete")
    async def envconfigs_delete(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            delete_envconfig(manager.envconfigs_dir, name)
        except ValidationError as exc:
            status = 404 if "not found" in str(exc) else 400
            return ctx.render_envconfigs(request, str(exc), status)
        except Exception as exc:
            return ctx.render_envconfigs(request, f"delete failed: {exc}", 500)
        return RedirectResponse("/envconfigs", status_code=303)

    @app.get("/worlds", response_class=HTMLResponse)
    async def worlds_page(request: Request, route: str = "", edit: str = "",
                          new: str = ""):
        if (r := auth.require_login(request)) is not None:
            return r
        focus = route if valid_name(route) else ""
        if focus and not (manager.worlds_dir / focus).is_dir():
            focus = ""
        edit_world = None
        new_mode = new.strip().lower() in ("1", "true", "yes", "on")
        if not new_mode and valid_name(edit):
            try:
                edit_world = validate_world_dir(manager.worlds_dir / edit)
            except ValidationError:
                edit_world = None
        return ctx.render_worlds(request, open_route=bool(focus), route_focus=focus,
                                 open_gen=(edit_world is not None) or new_mode,
                                 edit_world=edit_world)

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
            return ctx.render_worlds(request, "world.json and track.png are required", 400,
                                     open_upload=True)
        try:
            world_bytes = await wf.read()
            track_bytes = await tf.read()
            upload_world(manager.worlds_dir, name, world_bytes, track_bytes, overwrite=overwrite)
        except ValidationError as exc:
            return ctx.render_worlds(request, str(exc), 400, open_upload=True)
        except Exception as exc:
            return ctx.render_worlds(request, f"upload failed: {exc}", 500, open_upload=True)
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
            return ctx.render_worlds(request, str(exc), 400, open_gen=True)
        except Exception as exc:
            return ctx.render_worlds(request, f"generate failed: {exc}", 500, open_gen=True)
        return RedirectResponse("/worlds", status_code=303)

    @app.post("/worlds/{name}/edit")
    async def worlds_edit(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        tf = form.get("track_image")
        image_bytes = None
        if tf is not None:
            filename = str(getattr(tf, "filename", "") or "")
            if filename:
                try:
                    image_bytes = await tf.read()
                except Exception:
                    image_bytes = None
        try:
            update_world_from_image_form(manager.worlds_dir, name, form,
                                         image_bytes=image_bytes)
        except ValidationError as exc:
            try:
                edit_world = validate_world_dir(manager.worlds_dir / name)
            except ValidationError:
                edit_world = None
            return ctx.render_worlds(request, str(exc), 400, open_gen=True,
                                     edit_world=edit_world)
        except Exception as exc:
            edit_world = None
            try:
                edit_world = validate_world_dir(manager.worlds_dir / name)
            except ValidationError:
                pass
            return ctx.render_worlds(request, f"edit failed: {exc}", 500,
                                     open_gen=True, edit_world=edit_world)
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
            return ctx.render_worlds(request, str(exc), status)
        except Exception as exc:
            return ctx.render_worlds(request, f"background update failed: {exc}", 500)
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
            return ctx.render_worlds(request, str(exc), status)
        except Exception as exc:
            return ctx.render_worlds(request, f"delete failed: {exc}", 500)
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
            return ctx.render_worlds(request, str(exc), status,
                                     open_route=True, route_focus=name)
        except Exception as exc:
            return ctx.render_worlds(request, f"route generation failed: {exc}", 500,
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
    async def vehicles_page(request: Request, edit: str = "", new: str = ""):
        if (r := auth.require_login(request)) is not None:
            return r
        edit_vehicle = None
        new_mode = new.strip().lower() in ("1", "true", "yes", "on")
        if not new_mode and valid_name(edit):
            path = manager.vehicles_dir / f"{edit}.json"
            if path.is_file():
                try:
                    edit_vehicle = validate_vehicle_file(path)
                except Exception:
                    edit_vehicle = None
        return ctx.render_vehicles(request, open_gen=(edit_vehicle is not None) or new_mode,
                                   edit_vehicle=edit_vehicle)

    @app.post("/vehicles/upload")
    async def vehicles_upload(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        name = str(form.get("name", "")).strip()
        overwrite = bool(form.get("overwrite"))
        vf = form.get("vehicle_json")
        if vf is None:
            return ctx.render_vehicles(request, "vehicle.json is required", 400,
                                       open_upload=True)
        try:
            data = await vf.read()
            upload_vehicle(manager.vehicles_dir, name, data, overwrite=overwrite)
        except ValidationError as exc:
            return ctx.render_vehicles(request, str(exc), 400, open_upload=True)
        except Exception as exc:
            return ctx.render_vehicles(request, f"upload failed: {exc}", 500, open_upload=True)
        return RedirectResponse("/vehicles", status_code=303)

    @app.post("/vehicles/generate")
    async def vehicles_generate(request: Request):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        try:
            create_vehicle_from_form(manager.vehicles_dir, form)
        except ValidationError as exc:
            return ctx.render_vehicles(request, str(exc), 400, open_gen=True)
        except Exception as exc:
            return ctx.render_vehicles(request, f"generate failed: {exc}", 500, open_gen=True)
        return RedirectResponse("/vehicles", status_code=303)

    @app.post("/vehicles/{name}/edit")
    async def vehicles_edit(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        form = await request.form()
        try:
            update_vehicle_from_form(manager.vehicles_dir, name, form)
        except ValidationError as exc:
            edit_vehicle = None
            try:
                edit_vehicle = validate_vehicle_file(manager.vehicles_dir / f"{name}.json")
            except ValidationError:
                pass
            return ctx.render_vehicles(request, str(exc), 400, open_gen=True,
                                       edit_vehicle=edit_vehicle)
        except Exception as exc:
            edit_vehicle = None
            try:
                edit_vehicle = validate_vehicle_file(manager.vehicles_dir / f"{name}.json")
            except ValidationError:
                pass
            return ctx.render_vehicles(request, f"edit failed: {exc}", 500,
                                       open_gen=True, edit_vehicle=edit_vehicle)
        return RedirectResponse("/vehicles", status_code=303)

    @app.post("/vehicles/{name}/delete")
    async def vehicles_delete(request: Request, name: str):
        if (r := auth.require_login(request)) is not None:
            return r
        try:
            delete_vehicle(manager.vehicles_dir, name)
        except ValidationError as exc:
            status = 404 if "not found" in str(exc) else 400
            return ctx.render_vehicles(request, str(exc), status)
        except Exception as exc:
            return ctx.render_vehicles(request, f"delete failed: {exc}", 500)
        return RedirectResponse("/vehicles", status_code=303)
