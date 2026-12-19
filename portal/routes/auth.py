"""Login/logout routes."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import auth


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
            return templates.TemplateResponse(
                request=request, name="login.html",
                context={**ctx.base_ctx(request),
                         "error": "Too many login attempts; try later"},
                status_code=429)
        form = await request.form()
        if auth.check_password(str(form.get("password", ""))):
            auth.login_succeeded(identity)
            request.session["auth"] = True
            return RedirectResponse("/", status_code=303)
        auth.login_failed(identity)
        return templates.TemplateResponse(
            request=request, name="login.html",
            context={**ctx.base_ctx(request), "error": "Wrong password"},
            status_code=401)

    @app.post("/logout")
    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)
