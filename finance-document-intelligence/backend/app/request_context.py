"""Request ids and the one-line access log (pure ASGI middleware).

Every request gets an id. A client may send its own in ``X-Request-ID`` (8 to 64 characters from ``A-Z a-z 0-9 . _ -``);
anything else is ignored and a new id is generated, so a header can never inject text into a log line. The id is
returned in the ``X-Request-ID`` response header and is part of every log line written while the request runs
(``request_id=...``), including the lines of the AWS wrappers.

For each ``/api`` request one INFO line is written when the response starts:

    request method=GET path=/api/documents status=200 duration_ms=412

Only the method, the path (never the query string, which can hold a file name), the status and the time are logged:
no headers, bodies, credentials or document content. This middleware is the outermost layer, so it also times and
logs requests that CORS or the local-access check refused.
"""
from __future__ import annotations

import contextvars
import logging
import re
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("finance_intelligence.access")

REQUEST_ID_HEADER = "x-request-id"
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_NO_REQUEST = "-"

_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default=_NO_REQUEST)


def current_request_id() -> str:
    """The id of the request being handled, or '-' outside a request."""
    return _request_id.get()


def choose_request_id(header_value: str | None) -> str:
    """The client's id when it is safe to log as it is, otherwise a new random one."""
    if header_value is not None and _VALID_ID.fullmatch(header_value):
        return header_value
    return uuid.uuid4().hex


class RequestIdFilter(logging.Filter):
    """Adds ``record.request_id`` so a formatter can print it. Never drops a record."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = current_request_id()
        return True


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        sent_ids = [value for name, value in scope.get("headers", []) if name.lower() == REQUEST_ID_HEADER.encode()]
        request_id = choose_request_id(sent_ids[0].decode("latin-1") if len(sent_ids) == 1 else None)
        token = _request_id.set(request_id)
        started = time.perf_counter()
        path = scope.get("path", "")
        status: list[int] = []

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
                status.append(message["status"])
                if path.startswith("/api"):
                    logger.info(
                        "request method=%s path=%s status=%s duration_ms=%d",
                        scope.get("method"),
                        path,
                        message["status"],
                        (time.perf_counter() - started) * 1000,
                    )
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            _request_id.reset(token)
