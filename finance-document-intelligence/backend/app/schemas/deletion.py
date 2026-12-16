"""Document deletion models.

A deletion operation has one overall status and three step statuses (S3, Knowledge Base, AWS Context). The overall status
is ``completed`` only when all three steps are verified: S3 deleted, the Knowledge Base no longer lists the document, and the
Document node is gone from the AWS Context graph.
"""

from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator

OPERATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")


class DeletionStatus(str, Enum):
    PENDING = "pending"
    DELETING_FROM_S3 = "deleting_from_s3"
    S3_DELETED = "s3_deleted"
    KNOWLEDGE_BASE_SYNCING = "knowledge_base_syncing"
    KNOWLEDGE_BASE_UPDATED = "knowledge_base_updated"
    CONTEXT_UPDATING = "context_updating"
    COMPLETED = "completed"
    PARTIALLY_COMPLETED = "partially_completed"
    FAILED = "failed"


# The operation is still running (a worker is on it). A second operation for the same document is refused while it is.
ACTIVE_STATUSES = frozenset(
    {
        DeletionStatus.PENDING,
        DeletionStatus.DELETING_FROM_S3,
        DeletionStatus.S3_DELETED,
        DeletionStatus.KNOWLEDGE_BASE_SYNCING,
        DeletionStatus.KNOWLEDGE_BASE_UPDATED,
        DeletionStatus.CONTEXT_UPDATING,
    }
)
FINAL_STATUSES = frozenset({DeletionStatus.COMPLETED, DeletionStatus.PARTIALLY_COMPLETED, DeletionStatus.FAILED})


class DeletionS3Status(str, Enum):
    PENDING = "pending"
    DELETING = "deleting"
    DELETED = "deleted"
    FAILED = "failed"


class DeletionKnowledgeBaseStatus(str, Enum):
    NOT_STARTED = "not_started"
    SYNCING = "syncing"
    VERIFIED = "verified"  # the ingestion job finished and the Knowledge Base no longer lists the document
    FAILED = "failed"


class DeletionContextStatus(str, Enum):
    NOT_STARTED = "not_started"
    CHECKING = "checking"
    VERIFIED = "verified"  # the Document node is no longer in the graph
    PENDING_RECONCILIATION = "pending_reconciliation"  # the Document node is still in the graph
    CLEANUP_PENDING = "cleanup_pending"  # the Document node is gone; entities only it referenced wait for an approved cleanup plan
    FAILED = "failed"  # the graph could not be checked


class OrphanCandidate(BaseModel):
    """An entity that was connected to the deleted document and, as far as the graph shows, to nothing else. Report only."""

    node_id: str
    label: str
    node_type: str | None = None
    reason: str


class S3Step(BaseModel):
    status: DeletionS3Status
    bucket: str
    key: str
    deleted_at: str | None = None


class KnowledgeBaseStep(BaseModel):
    status: DeletionKnowledgeBaseStatus
    ingestion_job_id: str | None = None
    ingestion_job_status: str | None = None
    documents_deleted: int | None = Field(default=None, description="The `numberOfDocumentsDeleted` the ingestion job reported.")


class CleanupInfo(BaseModel):
    """The dry-run cleanup plan made for this operation (see app/services/graph_cleanup.py)."""

    plan_id: str
    plan_hash: str
    status: str
    to_delete: int
    to_retain: int
    blockers: list[str] = Field(default_factory=list)


class ContextStep(BaseModel):
    status: DeletionContextStatus
    document_node_id: str | None = Field(default=None, description="Id of the Document node, when it was found before the deletion.")
    node_found_before: bool | None = None
    orphan_candidates: list[OrphanCandidate] = Field(default_factory=list)
    reconciliation_note: str | None = None
    cleanup: CleanupInfo | None = None


class OperationError(BaseModel):
    step: str
    code: str
    message: str


class AuditEvent(BaseModel):
    at: str
    step: str
    event: str
    status: str | None = None
    detail: str | None = None


class DeletionOperation(BaseModel):
    operation_id: str
    document_id: str
    document_name: str
    s3_bucket: str
    s3_key: str
    origin: str = Field(default="application", description="`application` (deleted here) or `s3_direct` (found deleted from S3 by reconciliation).")
    status: DeletionStatus
    s3: S3Step
    knowledge_base: KnowledgeBaseStep
    context: ContextStep
    error: OperationError | None = None
    message: str
    retry_count: int = 0
    can_retry: bool = False
    retry_step: str | None = Field(default=None, description="`knowledge_base` or `context`: the step a retry starts from.")
    started_at: str
    completed_at: str | None = None
    history: list[AuditEvent] = Field(default_factory=list)


class DeletionOptions(BaseModel):
    enabled: bool = Field(description="False unless the operator set DOCUMENT_DELETION_ENABLED=true. While false no delete is accepted.")
    s3_bucket: str
    s3_prefix: str
    confirmation: str = Field(default="Type the file name to confirm.", description="What the screen asks the reader to type.")


class StartDeletionRequest(BaseModel):
    """The only input besides the document id: the file name the reader typed. No bucket and no key are accepted."""

    model_config = ConfigDict(extra="forbid")  # a request that sends a bucket or a key is refused, not ignored

    confirm_name: str = Field(min_length=1, max_length=255)

    @field_validator("confirm_name")
    @classmethod
    def _no_control_characters(cls, value: str) -> str:
        if any(ord(char) < 32 for char in value):
            raise ValueError("the file name contains invalid characters")
        return value
