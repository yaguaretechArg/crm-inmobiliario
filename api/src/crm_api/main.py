import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from . import errors
from .assistant import ClaudeAssistant, LeadAssistant
from .auth import JwksVerifier, TokenVerifier
from .db import Database
from .routes import aguavista, ai, catalog, clients, imports, interactions, leads, organizations, session
from .settings import Settings, get_settings

PREFIX = "/api/v1"


def create_app(
    settings: Settings | None = None,
    verifier: TokenVerifier | None = None,
    db: Database | None = None,
    assistant: LeadAssistant | None = None,
) -> FastAPI:
    """The app. Tests pass their own verifier (a test signing key), database and lead assistant."""
    settings = settings or get_settings()
    logging.basicConfig(level=logging.INFO)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        app.state.db.close()

    app = FastAPI(
        title="CRM inmobiliario — API v1",
        version="0.5.0",
        lifespan=lifespan,
        # The contract lives in the repo; production does not publish the route list.
        openapi_url=PREFIX + "/openapi.json" if settings.expose_docs else None,
        docs_url=PREFIX + "/docs" if settings.expose_docs else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.verifier = verifier or JwksVerifier(settings)
    app.state.db = db or Database(settings.database_url)
    app.state.assistant = assistant or ClaudeAssistant(settings)

    @app.middleware("http")
    async def request_started(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # When the request arrived: the lead assistant gives Claude only what is left of the
        # Lambda's time (routes/ai.py), and the JWT check before the route counts too.
        request.state.started = time.monotonic()
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=settings.cors_origin_regex,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        max_age=600,
    )
    errors.install(app)

    app.include_router(organizations.router, prefix=PREFIX)
    app.include_router(session.router, prefix=PREFIX)
    app.include_router(clients.router, prefix=PREFIX)
    app.include_router(leads.router, prefix=PREFIX)
    app.include_router(catalog.router, prefix=PREFIX)
    app.include_router(aguavista.router, prefix=PREFIX)
    app.include_router(interactions.router, prefix=PREFIX)
    app.include_router(ai.router, prefix=PREFIX)
    app.include_router(imports.router, prefix=PREFIX)

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        """Deploy check. Does not touch the database."""
        return {"status": "ok"}

    @app.get("/health/db", include_in_schema=False)
    def health_db() -> dict[str, str]:
        """Uptime check (template.yaml, HealthCheckFunction, every 5 minutes): the API answers and
        reaches the database. The query also keeps a Supabase Free project from being paused, which
        happens after a week without database activity. A database that does not answer is a 503
        unavailable, like any other route."""
        db: Database = app.state.db
        with db.anon_tx() as conn:
            conn.execute("select 1")
        return {"status": "ok"}

    return app
