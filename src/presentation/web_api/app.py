from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from src.infrastructure.embeddings.qwen_local_embedder import QwenLocalEmbedder
from src.infrastructure.llm.runtime import build_llm
from src.infrastructure.storage.postgres.product_repository import ConflictError, ProductRepository
from src.infrastructure.storage.postgres.session import get_session
from src.presentation.web_api.admin_router import admin_router
from src.presentation.web_api.router import api_router
from src.presentation.web_api.document_router import document_router
from src.presentation.web_api.security import RateLimiter, same_origin
from src.presentation.web_api.settings import WebSettings

_STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app):
    settings = app.state.settings
    app.state.embedder = QwenLocalEmbedder() if settings.mode != "offline" else None
    app.state.llm = build_llm(settings)
    try:
        yield
    finally:
        if app.state.llm is not None:
            await app.state.llm.aclose()


def create_app(settings=None, product=None):
    app = FastAPI(title="НейроГид API", version="0.2.0", lifespan=lifespan)
    app.state.settings = settings or WebSettings()
    app.state.product = product or ProductRepository(retention_days=app.state.settings.retention_days)
    app.state.capacity = asyncio.Semaphore(app.state.settings.max_concurrent)
    app.state.limiter = RateLimiter(app.state.settings.rate_per_minute)

    @app.middleware("http")
    async def boundaries(request: Request, call_next):
        try:
            if request.url.path.startswith("/api/"):
                # Proxy must NOT trust arbitrary forwarded headers. See deploy docs.
                key = request.client.host if request.client else "unknown"
                if request.method != "GET" or "/admin/" in request.url.path:
                    app.state.limiter.check(key)
                if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
                    same_origin(request)
                    body = bytearray()
                    async for part in request.stream():
                        body.extend(part)
                        limit = 3 * 1024 * 1024 if request.url.path == '/api/documents/analyze' else 1024 * 1024
                        if len(body) > limit:
                            return JSONResponse({"detail": "Запрос слишком большой"}, status_code=413)
                    request._body = bytes(body)
            response = await call_next(request)
        except HTTPException as exc:
            response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ConflictError)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # Validation errors must not echo an uploaded file, profile or pasted letter.
        return JSONResponse({'detail': [{k: e[k] for k in ('loc', 'msg', 'type')} for e in exc.errors()]}, status_code=422)

    @app.exception_handler(LookupError)
    async def missing(request, exc):
        return JSONResponse({"detail": "Запись не найдена или срок доступа истёк"}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Некорректное изменение данных"}, status_code=400)

    @app.exception_handler(IntegrityError)
    async def duplicate(request, exc):
        return JSONResponse({"detail": "Запись уже существует или была изменена"}, status_code=409)

    @app.exception_handler(SQLAlchemyError)
    async def database_unavailable(request, exc):
        return JSONResponse({"detail": "Хранилище временно недоступно"}, status_code=503)

    @app.exception_handler(OSError)
    async def connection_unavailable(request, exc):
        return JSONResponse({"detail": "Соединение с сервисом временно недоступно"}, status_code=503)

    @app.exception_handler(TimeoutError)
    async def timeout(request, exc):
        return JSONResponse({"detail": "Время операции истекло"}, status_code=504)

    @app.get("/api/health")
    async def health():
        return {"status": "alive", "mode": app.state.settings.mode}

    @app.get("/api/ready")
    async def ready():
        try:
            async with asyncio.timeout(3), get_session() as db:
                await db.execute(text("SELECT id FROM knowledge_sources LIMIT 1"))
        except Exception:
            return JSONResponse({"status": "not_ready", "database": False}, status_code=503)
        available = app.state.llm is not None
        return JSONResponse({"status": "ready" if available else "limited", "database": True,
                             "generation_configured": available}, status_code=200 if available else 503)

    app.include_router(api_router, prefix="/api")
    app.include_router(admin_router, prefix="/api")
    app.include_router(document_router, prefix="/api")
    app.mount("/", StaticFiles(directory=_STATIC_DIR, html=True), name="static")
    return app


app = create_app()
