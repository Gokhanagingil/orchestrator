"""Uygulama fabrikası: güvenlik başlıkları, gövde sınırı, hata biçimi, API ve arayüz dosyaları."""
from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib import resources
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..config import Settings, load_breached, load_channels, load_signing_keys
from ..security import passwords
from ..security.ratelimit import SlidingWindow
from ..services.errors import ServiceError
from ..store.db import make_pool
from . import agent_routes, insight_routes, notify_routes
from .routes import error_body, router

log = logging.getLogger("esm_orchestrator")

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class BodyLimit:
    """Gövde boyutu sınırı (Content-Length olsun olmasın)."""

    def __init__(self, app: ASGIApp, limit: int) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared and declared.isdigit() and int(declared) > self.limit:
            await _too_large(send)
            return
        seen = 0

        async def limited() -> Message:
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > self.limit:
                    raise _TooLarge()
            return msg

        try:
            await self.app(scope, limited, send)
        except _TooLarge:
            await _too_large(send)


class _TooLarge(Exception):
    pass


async def _too_large(send: Send) -> None:
    body = b'{"error":{"code":"too_large","message":"\xc4\xb0stek g\xc3\xb6vdesi \xc3\xa7ok b\xc3\xbcy\xc3\xbck."}}'
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


def _web_dir() -> Any:
    return resources.files("esm_orchestrator") / "web"


async def _notify_worker(app: FastAPI) -> None:
    """Bildirim işçisi (ADR-0014): öneri motorunu ve bildirimleri günceller, giden kutusunu gönderir. Birden çok sunucuda
    türetme danışma kilidiyle, gönderim satır kilidiyle (SKIP LOCKED) tek kez yapılır. Hata turu bitirir, işçiyi değil."""
    from ..services import notify
    s = app.state.settings
    while True:
        await asyncio.sleep(s.notify_interval_seconds)
        try:
            await asyncio.to_thread(notify.run_once, app.state.pool, s, app.state.channels)
        except Exception as exc:  # noqa: BLE001 - işçi durmaz; ayrıntı kanal hatası olarak giden kutusunda
            log.warning("Bildirim turu tamamlanamadı: %s", type(exc).__name__)


def create_app(settings: Settings, pool: Any | None = None) -> FastAPI:
    dev = settings.development
    own_pool = pool is None
    pool = pool if pool is not None else make_pool(settings.database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        worker = asyncio.create_task(_notify_worker(app)) if settings.notify_interval_seconds else None
        yield
        if worker is not None:
            worker.cancel()
        if own_pool:
            pool.close()

    app = FastAPI(title="ESM Orkestratör", docs_url="/api/docs" if dev else None, redoc_url=None,
                  openapi_url="/api/openapi.json" if dev else None, lifespan=lifespan)
    app.state.settings = settings
    app.state.pool = pool
    app.state.login_limiter = SlidingWindow(settings.login_attempts_per_ip, settings.login_window_seconds)
    app.state.signing_key, app.state.signing_next, app.state.signing_retired = load_signing_keys(settings)
    passwords.use_breached_list(load_breached(settings))
    app.state.channels = load_channels(settings)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        request_id = secrets.token_hex(8)
        request.state.request_id = request_id
        response = await call_next(request)
        h = response.headers
        h["Content-Security-Policy"] = CSP
        h["X-Content-Type-Options"] = "nosniff"
        h["Referrer-Policy"] = "no-referrer"
        h["X-Frame-Options"] = "DENY"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        h["Cross-Origin-Resource-Policy"] = "same-origin"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
        h["X-Request-Id"] = request_id
        if settings.secure_cookies:
            h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path.startswith(("/api/", "/agent/")):
            h["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/static/"):
            h["Cache-Control"] = "no-cache"            # derlemesiz modüller: sürüm yükseltmesinde eski kod çalışmasın (ETag ile)
        return response

    @app.exception_handler(ServiceError)
    async def service_error(request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=error_body(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [{"field": ".".join(str(p) for p in e.get("loc", ())[1:]), "problem": e.get("type", "")}
                  for e in exc.errors()][:20]
        return JSONResponse(status_code=422, content=error_body("bad_request", "İstek biçimi geçersiz.", fields))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        messages = {404: "Bulunamadı.", 405: "Bu yöntem desteklenmiyor."}
        return JSONResponse(status_code=exc.status_code,
                            content=error_body("http_" + str(exc.status_code), messages.get(exc.status_code, "İstek hatası.")))

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        rid = getattr(request.state, "request_id", "")
        log.exception("beklenmeyen hata (istek %s)", rid)
        return JSONResponse(status_code=500, content=error_body(
            "internal", f"Beklenmeyen bir hata oluştu. Destek için istek numarası: {rid}"))

    app.include_router(router)
    app.include_router(agent_routes.router)
    app.include_router(insight_routes.router)
    app.include_router(notify_routes.router)
    web = _web_dir()
    if (web / "index.html").is_file():
        app.mount("/static", StaticFiles(directory=str(web / "static"), check_dir=False), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(str(web / "index.html"), headers={"Cache-Control": "no-cache"})

    app.add_middleware(BodyLimit, limit=settings.max_body_bytes)
    return app
