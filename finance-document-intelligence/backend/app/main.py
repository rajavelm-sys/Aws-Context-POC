"""FastAPI application entry point.

Run from the ``backend`` folder with the virtual environment active::

    uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

Swagger UI: http://127.0.0.1:8000/docs
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api import api_router
from app.config import Settings, get_settings
from app.logging_config import configure_logging
from app.request_context import RequestContextMiddleware
from app.security import LocalAccessMiddleware
from app.utils.exceptions import AppError, translate_aws_error
from app.utils.rate_limit import RateLimits

logger = logging.getLogger("finance_intelligence")


def _error_response(error: AppError) -> JSONResponse:
    """Uniform error body: {"error": {"code", "message", "details"}}."""
    headers = None
    retry_after = error.details.get("retry_after_seconds")
    if error.status_code == 429 and isinstance(retry_after, int) and retry_after > 0:
        headers = {"Retry-After": str(retry_after)}
    return JSONResponse(
        status_code=error.status_code,
        content={"error": {"code": error.code, "message": error.message, "details": error.details}},
        headers=headers,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Application factory. ``settings`` can be injected by tests."""
    settings = settings or get_settings()
    configure_logging()

    app = FastAPI(
        title="Finance Document Intelligence API",
        version=__version__,
        description=(
            "Read-only API over the existing finance documents (S3), the Bedrock Knowledge Base "
            "and the AWS Context Agent Context. No AWS resource is created or modified."
        ),
    )

    # ---- error handling -------------------------------------------------- #
    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return _error_response(exc)

    @app.exception_handler(ClientError)
    async def handle_client_error(_: Request, exc: ClientError) -> JSONResponse:
        return _error_response(translate_aws_error(exc))

    @app.exception_handler(BotoCoreError)
    async def handle_botocore_error(_: Request, exc: BotoCoreError) -> JSONResponse:
        return _error_response(translate_aws_error(exc))

    # FastAPI/Starlette built-in errors (422, 404, 405 ...) use the same envelope, so the
    # frontend only has to understand one error format.
    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [
            {"location": [str(part) for part in e.get("loc", ())], "message": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "The request is not valid.",
                    "details": {"problems": problems},
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": f"http_{exc.status_code}", "message": str(exc.detail), "details": {}}},
            headers=getattr(exc, "headers", None),
        )

    # Catch-all for anything unexpected. Registered as an inner middleware (before CORS)
    # so the CORS layer still adds its headers to the 500 response; otherwise the browser
    # would hide the real status behind a CORS error.
    @app.middleware("http")
    async def catch_unexpected_errors(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        try:
            return await call_next(request)
        except Exception:  # noqa: BLE001 - last line of defence, logged below
            logger.exception("Unhandled error on %s %s", request.method, request.url.path)
            return JSONResponse(
                status_code=500,
                content={
                    "error": {
                        "code": "internal_error",
                        "message": "Unexpected server error. See the backend log for details.",
                        "details": {},
                    }
                },
            )

    # ---- request limits (in memory, this process only: see app/utils/rate_limit.py) ---- #
    app.state.limits = RateLimits(settings)

    # ---- local-only access (client address, Host, Origin) -------------------------------- #
    # Added before CORS, so CORS stays outermost: a valid preflight is answered by CORS itself and keeps working.
    app.add_middleware(LocalAccessMiddleware, allowed_origins=settings.cors_origins)

    # ---- CORS (added last, so it is the outermost layer) ----------------- #
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
    )

    # ---- request id and access log (outermost: every request, also a refused one, gets an id and one log line) ---- #
    app.add_middleware(RequestContextMiddleware)

    # ---- routes ----------------------------------------------------------- #
    app.include_router(api_router)

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, Any]:
        return {
            "service": "finance-document-intelligence",
            "version": __version__,
            "docs": "/docs",
            "health": "/api/health",
        }

    return app


app = create_app()
