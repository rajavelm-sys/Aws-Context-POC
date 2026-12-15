"""The single error envelope returned by every failing endpoint (documented in Swagger)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str = Field(description="Stable machine-readable code, for example 'aws_access_denied'.")
    message: str = Field(description="Human-readable explanation. Never contains credentials.")
    details: dict[str, Any] = Field(
        default_factory=dict,
        description="Extra context, for example the AWS operation and the missing IAM action.",
    )


class ErrorEnvelope(BaseModel):
    error: ErrorBody


# Reused in every router so Swagger shows the possible failures.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorEnvelope, "description": "Invalid input (for example a malformed document id)."},
    403: {"model": ErrorEnvelope, "description": "The AWS identity lacks a permission ('details' names it), or the request was refused because it did not come from this machine (host_not_allowed, origin_not_allowed, client_not_allowed)."},
    404: {"model": ErrorEnvelope, "description": "The document, invoice or route does not exist."},
    409: {"model": ErrorEnvelope, "description": "The data is ambiguous (for example a duplicated invoice number), or an upload would duplicate an existing document."},
    413: {"model": ErrorEnvelope, "description": "The uploaded file is larger than the limit."},
    415: {"model": ErrorEnvelope, "description": "The uploaded file is not a PDF."},
    429: {"model": ErrorEnvelope, "description": "AWS throttled the request (aws_throttled), or this application's own limit was reached (rate_limited, upload_busy; see the Retry-After header)."},
    502: {"model": ErrorEnvelope, "description": "AWS returned an error."},
    503: {"model": ErrorEnvelope, "description": "AWS credentials are missing, invalid or expired."},
    504: {"model": ErrorEnvelope, "description": "An AWS call timed out."},
}
