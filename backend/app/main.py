"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import config_routes, events, health, requests, templates
from app.api.deps import build_service, close_service
from app.api.service import ApiError, ApiService
from app.config import get_settings

# Vite dev server only
DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


def create_app(service: ApiService | None = None) -> FastAPI:
    """`service` lets tests supply a service built with fakes. Normally it is built at startup."""
    settings = get_settings()  # fail fast on invalid or unsafe configuration

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = getattr(app.state, "service", None) is None
        if owned:
            app.state.service = build_service(settings)
        try:
            yield
        finally:
            if owned:
                close_service(app.state.service)

    app = FastAPI(title="ScriptSmith API", lifespan=lifespan)
    if service is not None:
        app.state.service = service
    app.add_middleware(
        CORSMiddleware,
        allow_origins=DEV_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_exception_handler(ApiError, requests.api_error_handler)
    app.include_router(health.router, prefix="/api")
    for module in (requests, events, templates, config_routes):
        app.include_router(module.router, prefix="/api")
    return app


app = create_app()
