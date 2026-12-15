"""Local-only access control for the demo (pure ASGI middleware).

The application is meant for one person on this machine. CORS alone does not guarantee that: it only stops a
browser from READING a response. It does not stop a request from being processed, and it does not apply to a page
that reaches this server through DNS rebinding (a hostile site whose name is pointed at 127.0.0.1). So every request
is checked here, before any route runs:

1. **Client address.** The ASGI ``scope["client"]`` (the address of the connected socket) must be a loopback address.
   Forwarding headers (``X-Forwarded-For``, ``Forwarded``, ``X-Real-IP`` ...) are never read for this. A request that
   carries one is refused outright, because a proxy that sets them could have changed ``scope["client"]``
   (uvicorn does that for trusted peers unless started with ``--no-proxy-headers``).
2. **Host header.** Exactly one, and its name must be ``localhost``, ``127.0.0.1`` or ``[::1]``. A rebinding page
   sends its own name (``evil.example``) and is refused.
3. **Origin header.** When a browser sends one, it must be exactly one of the configured frontend origins. This stops
   a cross-site request that needs no CORS preflight (for example a body-less ``POST``). ``Origin: null`` is refused
   like any other unknown origin. A request WITHOUT an ``Origin`` header (curl, the test tools, the browser's own
   top-level navigation) is allowed, but only after checks 1 and 2 have passed.

The middleware also adds ``X-Content-Type-Options``, ``X-Frame-Options`` and ``Referrer-Policy`` to every response and
``Cache-Control: no-store`` to every ``/api`` response (the answers hold live data and presigned links).

Ordering: it sits INSIDE the CORS middleware. A CORS preflight (``OPTIONS`` with ``Access-Control-Request-Method``) is
answered by the CORS layer itself and never reaches this one, so a valid preflight keeps working and a foreign one is
still refused by CORS with HTTP 400. Every other request, including a foreign preflight-less one, passes through here.
"""
from __future__ import annotations

import ipaddress
import logging
from typing import Iterable

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("finance_intelligence.security")

LOCAL_HOST_NAMES = frozenset({"localhost", "127.0.0.1", "[::1]"})

# Headers by which a proxy reports the "real" client. They are never trusted, and their presence is refused.
FORWARDING_HEADERS = frozenset(
    {
        b"forwarded",
        b"x-forwarded-for",
        b"x-forwarded-host",
        b"x-forwarded-proto",
        b"x-forwarded-port",
        b"x-real-ip",
        b"x-client-ip",
        b"true-client-ip",
        b"cf-connecting-ip",
    }
)

SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
}


def host_name(value: str) -> str | None:
    """The host name of a ``Host`` header (lower case, without the port), or None when it is not well formed."""
    text = value.strip().lower()
    if not text or any(ch in text for ch in "/\\@?# \t"):
        return None
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return None
        name, rest = text[: end + 1], text[end + 1 :]
    else:
        name, separator, port = text.partition(":")
        rest = f":{port}" if separator else ""
        if ":" in port:
            return None  # an IPv6 address without brackets
    if rest:
        digits = rest[1:] if rest.startswith(":") else ""
        if not digits.isdigit() or not 0 < int(digits) < 65536:
            return None
    return name or None


def is_loopback(address: str | None) -> bool:
    """True only for a real loopback IP address (127.0.0.0/8, ::1, or an IPv4-mapped loopback)."""
    if not address:
        return False
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


class LocalAccessMiddleware:
    def __init__(self, app: ASGIApp, allowed_origins: Iterable[str]) -> None:
        self.app = app
        self.allowed_origins = frozenset(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        headers = scope.get("headers", [])

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    out.setdefault(name, value)
                if path.startswith("/api"):
                    out.setdefault("cache-control", "no-store")
            await send(message)

        refusal = self._refusal(scope, headers)
        if refusal is not None:
            reason, code, message = refusal
            logger.warning(
                "Blocked request: reason=%s method=%s path=%s host=%r origin=%r",
                reason,
                scope.get("method"),
                path,
                _header(headers, b"host")[:100],
                _header(headers, b"origin")[:100],
            )
            response = JSONResponse(
                status_code=403,
                content={"error": {"code": code, "message": message, "details": {}}},
            )
            await response(scope, receive, send_with_headers)
            return
        await self.app(scope, receive, send_with_headers)

    def _refusal(self, scope: Scope, headers: list[tuple[bytes, bytes]]) -> tuple[str, str, str] | None:
        names = [name.lower() for name, _ in headers]

        # 1. Who is connected. Never taken from a header.
        if any(name in FORWARDING_HEADERS for name in names):
            return (
                "forwarding_header",
                "client_not_allowed",
                "This application only accepts direct requests from this machine; forwarding headers are not allowed.",
            )
        client = scope.get("client")
        if not client or not is_loopback(client[0]):
            return ("client_address", "client_not_allowed", "This application only accepts requests from this machine.")

        # 2. Which server name the client asked for.
        hosts = [value for name, value in headers if name.lower() == b"host"]
        if len(hosts) != 1 or host_name(hosts[0].decode("latin-1")) not in LOCAL_HOST_NAMES:
            return (
                "host_header",
                "host_not_allowed",
                "The Host header is not allowed. Open the application at http://localhost or http://127.0.0.1.",
            )

        # 3. Which web page sent it (browsers only).
        origins = [value for name, value in headers if name.lower() == b"origin"]
        if origins and (len(origins) != 1 or origins[0].decode("latin-1") not in self.allowed_origins):
            return (
                "origin_header",
                "origin_not_allowed",
                "Requests from this web site are not allowed. Use the application at its own address.",
            )
        return None


def _header(headers: list[tuple[bytes, bytes]], name: bytes) -> str:
    for key, value in headers:
        if key.lower() == name:
            return value.decode("latin-1")
    return ""
