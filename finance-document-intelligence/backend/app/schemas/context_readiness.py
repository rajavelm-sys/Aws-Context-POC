"""Is the configured AWS Context ready to answer? One check per condition, and one state that says what to do next."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class ReadinessState(str, Enum):
    READY = "ready"
    NOT_CONFIGURED = "not_configured"  # no id, or not shaped like an Agent Context id
    WRONG_REGION = "wrong_region"  # the context lives in another region than the one the application uses
    NOT_FOUND = "not_found"  # the id does not name an Agent Context in this account and region
    NOT_ACTIVE = "not_active"
    NO_CONNECTION = "no_connection"  # no connection is mapped to the Agent Context
    CONNECTION_NOT_READY = "connection_not_ready"
    INGESTING = "ingesting"  # change sets exist but none of the first ingestion has been published yet
    NOT_INGESTED = "not_ingested"  # the connection never produced a published extraction: the graph is empty


class ReadinessCheck(BaseModel):
    name: str
    ok: bool
    detail: str


class ContextReadiness(BaseModel):
    ready: bool
    state: ReadinessState
    message: str = Field(description="What is wrong and what to do about it, or a confirmation when ready.")
    agent_context_id: str
    region: str
    agent_context_name: str | None = None
    agent_context_status: str | None = None
    connection_ids: list[str] = Field(default_factory=list)
    published_extraction_change_sets: int | None = None
    checks: list[ReadinessCheck] = Field(default_factory=list)
    checked_at: datetime
