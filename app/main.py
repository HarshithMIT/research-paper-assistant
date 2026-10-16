import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException

from .api import purge_deleted, router
from .auth import UserCreate, UserRead, backend, users
from .config import Settings
from .db import make_database
from .errors import Problem, envelope, http_error, validation_error
from .gemini_provider import GeminiAnswerProvider, GeminiEmbeddingProvider
from .security import SecurityMiddleware
from .storage import LocalStorage

logger = logging.getLogger("rpa")


def create_app(settings: Settings | None = None):
    settings = settings or Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine, sessions = make_database(settings.database_url)

    async def cleanup_loop(app):
        while True:
            try:
                await purge_deleted(app)
            except Exception:
                # Content, credentials, SQL parameters and exception bodies are not logged.
                logger.error("cleanup_failed")
            await asyncio.sleep(60)

    @asynccontextmanager
    async def lifespan(app):
        async with engine.connect() as connection:
            revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))
            if revision != "0004":
                raise RuntimeError("Database migration required. Run: python scripts/setup.py")
        cleanup = asyncio.create_task(cleanup_loop(app))
        yield
        cleanup.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup
        await engine.dispose()

    app = FastAPI(title="Research Paper Assistant", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.state.settings, app.state.engine, app.state.sessions = settings, engine, sessions
    app.state.storage = LocalStorage(settings.data_dir / "objects")
    key = settings.gemini_api_key.get_secret_value()
    app.state.answer_provider = GeminiAnswerProvider(key) if key else None
    app.state.embedding_provider = GeminiEmbeddingProvider(key) if key else None
    app.add_middleware(SecurityMiddleware, settings=settings)
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(RequestValidationError, validation_error)

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        logger.error("request_failed request_id=%s", getattr(request.state, "request_id", ""))
        return envelope(request, 500, "INTERNAL_ERROR", "The request could not be completed.")

    app.include_router(users.get_auth_router(backend), prefix="/api/v1/auth/session", tags=["auth"])
    app.include_router(users.get_register_router(UserRead, UserCreate), prefix="/api/v1/auth", tags=["auth"])
    app.include_router(users.get_reset_password_router(), prefix="/api/v1/auth", tags=["auth"])
    app.include_router(router)

    @app.get("/health/live")
    async def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready():
        try:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except Exception as exc:
            raise Problem(503, "NOT_READY", "The database is unavailable.", True) from exc
        return {"status": "ok", "milestone": "hybrid_retrieval",
                "provider": "gemini" if app.state.answer_provider is not None else None,
                "inference_enabled": app.state.answer_provider is not None,
                "embedding_enabled": app.state.embedding_provider is not None}

    if (settings.web_dist / "assets").is_dir() and (settings.web_dist / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=settings.web_dist / "assets"), name="assets")

        @app.get("/")
        async def index():
            return FileResponse(settings.web_dist / "index.html")

    return app
