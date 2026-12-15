"""Start the backend for the local demo. It always listens on 127.0.0.1 (this machine only).

    python run_local.py              # http://127.0.0.1:8000
    python run_local.py --reload     # restarts when a file in app/ changes (development)

This is the supported way to start the application. It also switches off two uvicorn features that are wrong for a
local-only service: trusting ``X-Forwarded-*`` headers to decide who the client is, and the ``Server`` response header.
Starting with ``uvicorn app.main:app`` still works, but then the host is whatever the command line says. The application
refuses requests from any non-loopback client anyway (see app/security.py), so ``--host 0.0.0.0`` would not expose it,
but use this launcher to avoid depending on that.
"""
from __future__ import annotations

import argparse

import uvicorn

HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the Finance Document Intelligence backend on this machine only.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port to listen on (default {DEFAULT_PORT}; the frontend expects it)")
    parser.add_argument("--reload", action="store_true", help="restart when a file in app/ changes")
    args = parser.parse_args(argv)
    uvicorn.run(
        "app.main:app",
        host=HOST,
        port=args.port,
        reload=args.reload,
        reload_dirs=["app"] if args.reload else None,
        proxy_headers=False,  # never let a header decide who the client is
        server_header=False,
    )


if __name__ == "__main__":
    main()
