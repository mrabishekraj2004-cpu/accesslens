from __future__ import annotations

import logging
import os
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import error_response, router, validation_error_response
from .domain import ContentRepository, ModelProvider, RequestRateLimiter, UnavailableRepository
from .errors import AccessLensError
from .fixtures import InMemoryFixtureRepository
from .identity import OIDCClient, OIDCSettings
from .middleware import RequestSafetyMiddleware
from .postgres import PostgresContentRepository
from .provider import OpenAIResponsesProvider
from .rate_limit import InMemoryQuestionRateLimiter, PostgresQuestionRateLimiter
from .services import AccessLensService
from .workspace_api import WorkspaceStore, create_workspace_router
from .workspaces import PostgresWorkspaceRepository


def create_app(
    repository: ContentRepository | None = None,
    provider: ModelProvider | None = None,
    *,
    mode: str | None = None,
    limiter: RequestRateLimiter | None = None,
    workspace_repository: WorkspaceStore | None = None,
    identity_settings: OIDCSettings | None = None,
    identity_client: OIDCClient | None = None,
) -> FastAPI:
    """Create the API. Fixture mode is explicit; default operations fail closed."""
    selected_mode = mode or os.getenv("ACCESSLENS_BACKEND_MODE", "unavailable")
    if selected_mode not in {"unavailable", "fixtures", "postgres"}:
        raise ValueError("ACCESSLENS_BACKEND_MODE must be 'unavailable', 'fixtures', or 'postgres'")
    if repository is None:
        if selected_mode == "fixtures":
            repository = InMemoryFixtureRepository()
        elif selected_mode == "postgres":
            dsn = os.getenv("ACCESSLENS_DATABASE_URL")
            if not dsn:
                raise ValueError("ACCESSLENS_DATABASE_URL is required in postgres mode")
            repository = PostgresContentRepository(dsn)
        else:
            repository = UnavailableRepository()

    if provider is None:
        provider = OpenAIResponsesProvider.from_env()

    selected_workspace_repository = workspace_repository
    if selected_workspace_repository is None and isinstance(repository, PostgresContentRepository):
        selected_workspace_repository = PostgresWorkspaceRepository(
            os.environ["ACCESSLENS_DATABASE_URL"]
        )
    selected_identity_settings = identity_settings or OIDCSettings.from_env()
    selected_identity_client = identity_client or OIDCClient(selected_identity_settings)

    data_mode: Literal["unavailable", "development_fixtures", "postgresql"]
    if isinstance(repository, InMemoryFixtureRepository):
        data_mode = "development_fixtures"
    elif isinstance(repository, PostgresContentRepository):
        data_mode = "postgresql"
    else:
        data_mode = (
            "development_fixtures"
            if selected_mode == "fixtures"
            else "postgresql"
            if selected_mode == "postgres"
            else "unavailable"
        )

    app = FastAPI(
        title="AccessLens API",
        version="0.1.0",
        description="Public fictional demo plus an optional OIDC-authenticated workspace API.",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    demo_provider = provider
    if (
        selected_mode == "postgres"
        and os.environ.get("ACCESSLENS_PUBLIC_DEMO_LIVE_ENABLED", "").lower() != "true"
    ):
        demo_provider = None
    app.state.accesslens_service = AccessLensService(repository, demo_provider, data_mode=data_mode)
    if limiter is not None:
        selected_limiter = limiter
    elif isinstance(repository, PostgresContentRepository):
        selected_limiter = PostgresQuestionRateLimiter.from_env(
            os.environ["ACCESSLENS_DATABASE_URL"]
        )
    else:
        selected_limiter = InMemoryQuestionRateLimiter()
    app.state.question_limiter = selected_limiter
    app.add_middleware(RequestSafetyMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            os.environ.get("ACCESSLENS_FRONTEND_ORIGIN", "http://127.0.0.1:5173").rstrip("/")
        ],
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Demo-Profile"],
    )
    app.include_router(router)
    app.include_router(
        create_workspace_router(
            selected_workspace_repository,
            selected_identity_client,
            selected_identity_settings,
            provider,
            selected_limiter,
        )
    )

    if isinstance(repository, PostgresContentRepository):

        @app.on_event("startup")
        async def open_postgres_repository() -> None:
            await repository.open()
            if isinstance(selected_workspace_repository, PostgresWorkspaceRepository):
                await selected_workspace_repository.open()
            if isinstance(selected_limiter, PostgresQuestionRateLimiter):
                await selected_limiter.open()

        @app.on_event("shutdown")
        async def close_postgres_repository() -> None:
            if isinstance(selected_workspace_repository, PostgresWorkspaceRepository):
                await selected_workspace_repository.close()
            if isinstance(selected_limiter, PostgresQuestionRateLimiter):
                await selected_limiter.close()
            await repository.close()

    @app.exception_handler(AccessLensError)
    async def accesslens_error_handler(request: Request, error: AccessLensError) -> JSONResponse:
        return error_response(request, error)

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(
        request: Request, _error: RequestValidationError
    ) -> JSONResponse:
        return validation_error_response(request)

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, _error: Exception) -> JSONResponse:
        logging.getLogger("accesslens.error").error(
            "request_failed",
            extra={"request_id": getattr(request.state, "request_id", "unavailable")},
        )
        return error_response(request, AccessLensError("INTERNAL_ERROR"))

    return app


app = create_app()
