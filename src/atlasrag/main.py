from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.cors import CORSMiddleware

from atlasrag.api.admin import metrics_router
from atlasrag.api.admin import router as admin_router
from atlasrag.api.auth import router as auth_router
from atlasrag.api.conversations import router as conversations_router
from atlasrag.api.documents import router as documents_router
from atlasrag.api.errors import ApiError, install_error_handlers
from atlasrag.api.jobs import router as jobs_router
from atlasrag.api.middleware import RequestContext
from atlasrag.api.query import router as query_router
from atlasrag.api.search import router as search_router
from atlasrag.api.workspaces import router as workspaces_router
from atlasrag.config import Settings
from atlasrag.db.session import database_ready, make_engine, make_sessions
from atlasrag.embeddings import make_embedder
from atlasrag.generation import make_generator
from atlasrag.retrieval import Retriever
from atlasrag.storage import LocalStorage
from atlasrag.telemetry import configure_logging


class Health(BaseModel):
    status: str


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    configure_logging(settings.log_level)
    engine = make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        lifespan=lifespan,
        debug=False,
        docs_url=None if settings.app_env == "production" else "/docs",
        redoc_url=None if settings.app_env == "production" else "/redoc",
        openapi_url=None if settings.app_env == "production" else "/openapi.json",
    )
    app.state.settings = settings
    app.state.sessions = make_sessions(engine)
    app.state.storage = LocalStorage(settings.local_storage_path)
    app.state.retriever = Retriever(settings, make_embedder(settings))
    app.state.generator = make_generator(settings)
    install_error_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestContext, max_upload_bytes=settings.max_upload_bytes)
    app.include_router(auth_router, prefix=settings.api_v1_prefix)
    app.include_router(workspaces_router, prefix=settings.api_v1_prefix)
    app.include_router(documents_router, prefix=settings.api_v1_prefix)
    app.include_router(jobs_router, prefix=settings.api_v1_prefix)
    app.include_router(search_router, prefix=settings.api_v1_prefix)
    app.include_router(query_router, prefix=settings.api_v1_prefix)
    app.include_router(conversations_router, prefix=settings.api_v1_prefix)
    app.include_router(admin_router, prefix=settings.api_v1_prefix)
    app.include_router(metrics_router)

    web = Path(__file__).parent / "web"

    @app.get("/ui/index.html", include_in_schema=False)
    async def chat_redirect() -> RedirectResponse:
        return RedirectResponse("/")

    app.mount("/ui", StaticFiles(directory=web), name="ui")

    @app.get("/", include_in_schema=False)
    async def chat_interface() -> HTMLResponse:
        page = (web / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(
            page.replace("__API_PREFIX__", settings.api_v1_prefix),
            headers={
                "Content-Security-Policy": "default-src 'self'; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            },
        )

    @app.get("/health/live", tags=["health"])
    async def live() -> Health:
        return Health(status="ok")

    @app.get("/health/ready", tags=["health"])
    def ready() -> Health:
        if not database_ready(engine):
            raise ApiError(503, "not_ready", "A required dependency is unavailable.")
        return Health(status="ok")

    return app


app = create_app()
