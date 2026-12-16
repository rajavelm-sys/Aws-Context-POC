"""Dashboard models.

A metric that cannot be reliably calculated is reported as
``status="unavailable"`` with ``value=null`` and a ``reason``. It is never
estimated or defaulted to zero.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.document import DocumentMetadata


class Metric(BaseModel):
    status: Literal["available", "unavailable"]
    value: float | int | None = None
    unit: str | None = Field(default=None, description="Currency code or unit, when applicable.")
    reason: str | None = Field(default=None, description="Why the metric is unavailable.")


class CategoryCount(BaseModel):
    category: str
    label: str | None = None
    count: int


class DashboardOverview(BaseModel):
    generated_at: datetime
    total_documents: Metric
    categories: list[CategoryCount]
    invoice_count: Metric
    supplier_count: Metric
    outstanding_amount: Metric
    recent_documents: list[DocumentMetadata]
    notes: list[str] = Field(default_factory=list)
