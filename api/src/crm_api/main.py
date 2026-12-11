import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import errors
from .auth import JwksVerifier, TokenVerifier
from .db import Database
from .routes import aguavista, catalog, clients, interactions, leads, organizations, session
from .settings import Settings, get_settings

PREFIX = "/api/v1"


def create_app(
    settings: Settings | None = None, verifier: TokenVerifier | None = None, db: Database | None = None
) -> FastAPI:
    """The app. Tests pass their own verifier (a test signing key) and database."""
    settings = settings or get_settings()
    logging.basicConfig(level=logging.INFO)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        app.state.db.close()

    app = FastAPI(
        title="CRM inmobiliario — API v1",
        version="0.3.3",
        lifespan=lifespan,
        # The contract lives in the repo; production does not publish the route list.
        openapi_url=PREFIX + "/openapi.json" if settings.expose_docs else None,
        docs_url=PREFIX + "/docs" if settings.expose_docs else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.verifier = verifier or JwksVerifier(settings)
    app.state.db = db or Database(settings.database_url)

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

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        """Deploy check. Does not touch the database."""
        return {"status": "ok"}

    return app
