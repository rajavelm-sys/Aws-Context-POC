"""Logging for the local demo: the application's own messages (INFO and above) go to stderr.

Every line has the same shape, so it can be read by a person and split by a tool:

    2026-12-14 16:20:01,123 INFO finance_intelligence.access request_id=3f2a... request method=GET path=/api/documents status=200 duration_ms=412

Only the ``finance_intelligence`` loggers are configured; third-party loggers keep their defaults, so nothing from
boto or urllib3 (which could include request details) is switched on. What the application logs is limited by what it
passes to the logger: operation names, error codes, ids of AWS jobs, S3 keys and sizes of uploads, and the method and
path (never the query string, headers, credentials, presigned links or document content) of a request.
"""
from __future__ import annotations

import logging
import sys

from app.request_context import RequestIdFilter

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s request_id=%(request_id)s %(message)s"
_configured = False


def configure_logging() -> None:
    """Idempotent. Adds one stderr handler unless the process already has a root handler (for example under pytest)."""
    global _configured
    logger = logging.getLogger("finance_intelligence")
    logger.setLevel(logging.INFO)
    if _configured:
        return
    _configured = True
    if not logging.getLogger().handlers and not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.addFilter(RequestIdFilter())
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
        logger.addHandler(handler)
