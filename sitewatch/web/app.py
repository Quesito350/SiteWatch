"""FastAPI app: API + WebSocket + the static dashboard pages."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders

from .. import TOOL_NAME, __version__
from ..maptiles import img_origin
from ..report import as_html, report_from_runtime
from ..runtime import Runtime
from . import admin, api, ws

STATIC = Path(__file__).with_name("static")
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:{tiles}; "
       "connect-src 'self' ws: wss:; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")


def csp(map_background) -> str:
    """The page policy; img-src also lets in the chosen map provider (Admin → Map), and nothing with None."""
    origin = img_origin(map_background)
    return CSP.format(tiles=f" {origin}" if origin else "")
# The report preview is the e-mail's own HTML (inline styles only), shown in a sandboxed frame.
PREVIEW_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'; base-uri 'none'"
FOREVER = "public, max-age=31536000, immutable"


def asset_tag(deploy: str) -> str:
    """The folder name the dashboard's files are served under (1.7.0): the version, so a browser keeps them until
    the next update; on a developer's PC (deploy "dev") also the start time, so an edited file is never stale."""
    return f"{__version__}-{int(time.time())}" if deploy == "dev" else __version__


def index_html(tag: str) -> str:
    """index.html with its stylesheet and script under /static/<tag>/ - the modules they import follow by their
    relative paths. The favicon and images keep their plain /static/ addresses."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    return html.replace('"/static/css/', f'"/static/{tag}/css/').replace('"/static/js/', f'"/static/{tag}/js/')


class SecurityHeaders:
    """The headers every answer gets (a plain ASGI middleware, 1.7.0: the BaseHTTPMiddleware it replaces added
    work to each of the ~46 requests a page opening made). Cache-Control: no-store for the API, the page and the
    report preview; forever for the versioned files; no-cache (revalidate) for the plain /static/ ones."""

    def __init__(self, app, rt, tag: str):
        self.app = app
        self.rt = rt
        self.versioned = f"/static/{tag}/"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                if "content-security-policy" not in h:
                    h["Content-Security-Policy"] = csp(self.rt.settings_state.get("map_background"))
                h["X-Content-Type-Options"] = "nosniff"
                h["Referrer-Policy"] = "no-referrer"
                if path.startswith("/api") or path == "/" or path.startswith("/report/"):
                    h["Cache-Control"] = "no-store"
                elif path.startswith(self.versioned):
                    h["Cache-Control"] = FOREVER
                elif path.startswith("/static/"):
                    h["Cache-Control"] = "no-cache"    # revalidate: never mix modules after an update
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app(settings) -> FastAPI:
    rt = Runtime(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await rt.start()
        try:
            yield
        finally:
            await rt.stop()

    app = FastAPI(title=TOOL_NAME, version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.rt = rt
    app.include_router(api.router)
    app.include_router(admin.router)
    app.add_api_websocket_route("/ws/live", ws.live_ws)
    tag = asset_tag(settings.deploy)
    page = index_html(tag)
    app.mount(f"/static/{tag}", StaticFiles(directory=STATIC), name="static-versioned")     # before /static
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        return HTMLResponse(page)

    @app.get("/report/preview.html", include_in_schema=False)
    async def report_preview_html():
        return HTMLResponse(f"<!doctype html><html><head><meta charset=\"utf-8\"><title>Morning report</title>"
                            f"</head><body style=\"margin:12px\">{as_html(report_from_runtime(rt))}</body></html>",
                            headers={"Content-Security-Policy": PREVIEW_CSP})

    app.add_middleware(SecurityHeaders, rt=rt, tag=tag)
    return app
