"""Health-check models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_serializer


def mask_account_id(value: str | None) -> str | None:
    """'111122223333' -> '********3333'. Anything that is not a plain account id is fully masked."""
    if value is None:
        return None
    digits = value.strip()
    return "*" * 8 + digits[-4:] if digits.isdigit() and len(digits) >= 4 else "*" * 12


class AwsConfiguration(BaseModel):
    status: Literal["complete"]
    s3_bucket: str
    s3_prefix: str
    knowledge_base_id: str
    data_source_id: str
    agent_context_id: str
    context_connection: str


class ServiceStatus(BaseModel):
    status: Literal["ok", "error"]
    detail: str | None = None
    error_code: str | None = Field(default=None, description="Our error code, for example 'aws_access_denied'.")
    latency_ms: int | None = None


class AwsHealth(BaseModel):
    status: Literal["ok", "degraded"]
    account_id: str | None = Field(
        default=None,
        description="The AWS account of the signed-in identity, masked in every API response: only the last four digits are shown.",
    )
    services: dict[str, ServiceStatus]
    checked_at: datetime
    cached: bool = Field(default=False, description="True when this result was reused from the last 30 seconds.")

    @field_serializer("account_id")
    def _mask_account_id(self, value: str | None) -> str | None:
        """The full account id never leaves the backend; the object itself keeps it for diagnostics."""
        return mask_account_id(value)


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"] = Field(
        description="'ok' when the API is up and every AWS check passed, otherwise 'degraded'."
    )
    service: str
    version: str
    region: str
    aws_configuration: AwsConfiguration
    aws: AwsHealth
    timestamp: datetime
