"""Login/logout routes."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .. import auth
from ..formutil import wants_json


def register_auth_routes(app: FastAPI, ctx) -> None:
    templates = ctx.templates

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        return templates.TemplateResponse(
            request=request, name="login.html",
            context={**ctx.base_ctx(request), "error": None})

    @app.post("/login", response_class=HTMLResponse)
    async def login_post(request: Request):
        identity = request.client.host if request.client else "unknown"
        if not auth.login_allowed(identity):
            msg = "Too many login attempts; try later"
            if wants_json(request):
                return JSONResponse({"ok": False, "error": msg}, status_code=429)
            return templates.TemplateResponse(
                request=request, name="login.html",
                context={**ctx.base_ctx(request), "error": msg},
                status_code=429)
        form = await request.form()
        if auth.check_password(str(form.get("password", ""))):
            auth.login_succeeded(identity)
            request.session["auth"] = True
            if wants_json(request):
                return JSONResponse({"ok": True, "redirect": "/"})
            return RedirectResponse("/", status_code=303)
        auth.login_failed(identity)
        msg = "Wrong password"
        if wants_json(request):
            return JSONResponse({"ok": False, "error": msg}, status_code=401)
        return templates.TemplateResponse(
            request=request, name="login.html",
            context={**ctx.base_ctx(request), "error": msg},
            status_code=401)

    @app.post("/logout")
    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)
