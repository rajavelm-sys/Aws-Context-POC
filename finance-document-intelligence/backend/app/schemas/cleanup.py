"""Models for the AWS Context graph cleanup: the dry-run plan, its lifecycle, and the reconciliation report.

A plan lists, for every document-derived entity, whether it would be deleted or retained and why. It is created read-only. Nothing
reaches AWS until the operator has switched graph deletion on, approved the plan by its hash, and the change set held for review
has been inspected operation by operation.
"""

from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

PLAN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")
PLAN_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class CleanupStatus(str, Enum):
    DRY_RUN = "dry_run"  # computed, nothing sent to AWS
    BACKED_UP = "backed_up"  # the nodes to delete were written to a backup file; no change set yet
    AWAITING_APPROVAL = "awaiting_approval"  # a change set is held for review and its operations match the plan exactly
    PUBLISHING = "publishing"  # the held change set was accepted; waiting for AWS Context to apply it
    VERIFIED = "verified"  # applied, and the graph was read again: the nodes are gone, everything else is unchanged
    REJECTED = "rejected"  # the held change set was rejected (by the operator, or because its operations did not match the plan)
    FAILED = "failed"
    STALE = "stale"  # the graph changed since the dry run; compute a new plan


CLEANUP_ACTIVE = frozenset({CleanupStatus.BACKED_UP, CleanupStatus.AWAITING_APPROVAL, CleanupStatus.PUBLISHING})


class Decision(str, Enum):
    DELETE = "delete"
    RETAIN = "retain"


class ReasonCode(str, Enum):
    # delete
    ONLY_REMOVED_DOCUMENTS = "only_removed_documents"
    # retain
    SHARED_WITH_LIVE_DOCUMENT = "shared_with_live_document"
    NO_DOCUMENT_REFERENCE = "no_document_reference"
    NOT_EXTRACTED = "not_extracted"  # not written only by the data-source extraction (for example edited by hand)
    LINKED_TO_RETAINED_ENTITY = "linked_to_retained_entity"
    LIVE_RELATIONSHIP = "live_relationship"  # the graph itself shows a relationship the history does not explain
    UNREADABLE = "unreadable"  # the relationships could not be read completely
    OUT_OF_SCOPE = "out_of_scope"  # not connected to the documents this plan is about
    PROTECTED_TYPE = "protected_type"  # ontology, retrieval instruction, datatype, API, canonical or Document node


class Provenance(BaseModel):
    change_set_id: str | None = None
    generated_by: list[str] = Field(default_factory=list)
    first_written_at: str | None = None


class SourceDocument(BaseModel):
    """A document an entity was extracted from."""

    name: str
    key: str = Field(description="The S3 key.")
    node_id: str = Field(description="The id of the Document node in the AWS Context graph.")
    state: str = Field(description="`removed` (not in S3 any more) or `live`.")


class ReviewHoldPolicy(BaseModel):
    id: str
    name: str | None = None
    version: str | None = None
    holds: bool
    why: str


class ReviewHold(BaseModel):
    """Whether a curation policy holds DIRECT_MODIFICATION change sets for review, read from the policy documents."""

    held: bool
    reason: str
    policies: list[ReviewHoldPolicy] = Field(default_factory=list)


class PlanItem(BaseModel):
    node_id: str
    node_type: str | None = None
    label: str
    decision: Decision
    reason_code: ReasonCode
    reason: str
    provenance: Provenance = Field(default_factory=Provenance)
    source_documents: list[SourceDocument] = Field(default_factory=list, description="Every document the history shows it was extracted from, removed or live.")
    removed_documents: list[str] = Field(default_factory=list, description="File names of the removed documents that reference it.")
    live_documents: list[str] = Field(default_factory=list, description="File names of the documents that still exist and reference it.")
    relationships: int = 0


class PlanDocument(BaseModel):
    name: str
    key: str
    state: str = Field(description="`removed` (not in S3 any more) or `live`.")
    node_in_graph: bool = Field(description="Whether the Document node is still in the graph according to the change-set history.")


class PreservedSummary(BaseModel):
    """What the plan never touches, counted from the graph now and re-counted after the change."""

    ontology_classes: int = 0
    ontology_properties: int = 0
    retrieval_instructions: int = 0
    other_system_nodes: int = 0


class CleanupPlan(BaseModel):
    plan_id: str
    plan_hash: str = Field(description="SHA-256 of the sorted node ids to delete and their properties. Approval names this hash.")
    operation_id: str | None = None
    status: CleanupStatus
    created_at: str
    updated_at: str
    agent_context_id: str
    scope: str = Field(description="`all removed documents`, or the file name the plan was made for.")
    scope_key: str | None = Field(default=None, description="The S3 key the plan is limited to, or null for every removed document.")
    documents: list[PlanDocument] = Field(default_factory=list)
    to_delete: list[PlanItem] = Field(default_factory=list)
    to_retain: list[PlanItem] = Field(default_factory=list)
    preserved: PreservedSummary = Field(default_factory=PreservedSummary)
    blockers: list[str] = Field(default_factory=list, description="Reasons the plan cannot be executed yet. Empty means it can.")
    warnings: list[str] = Field(default_factory=list)
    change_sets_read: int = 0
    backup_file: str | None = None
    backup_sha256: str | None = None
    change_set_id: str | None = None
    proposal_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    review_hold: ReviewHold | None = Field(default=None, description="Read from the policies before any write; null when it could not be read.")
    executable: bool = Field(default=False, description="True when graph deletion is switched on, a policy holds direct changes, no blocker is left, and there is something to delete.")
    graph_deletion_enabled: bool = False
    review_hold_confirmed: bool = False
    history: list[dict[str, str | None]] = Field(default_factory=list)


class CleanupSummary(BaseModel):
    """What the deletion operation shows of its plan."""

    plan_id: str
    plan_hash: str
    status: CleanupStatus
    to_delete: int
    to_retain: int
    blockers: list[str] = Field(default_factory=list)


class ApprovePlanRequest(BaseModel):
    """Names the exact plan the operator reviewed. A plan whose hash differs is refused."""

    model_config = ConfigDict(extra="forbid")

    plan_hash: str = Field(pattern=PLAN_HASH_PATTERN.pattern)


class ReconciliationFinding(BaseModel):
    key: str
    name: str
    s3: str = Field(description="`missing`: the object is not in S3.")
    knowledge_base: str = Field(description="The Knowledge Base status of the document, or `not_listed`.")
    context: str = Field(description="`document_node_present` or `document_node_absent` according to the change-set history.")
    operation_id: str | None = None
    action: str = Field(description="`sync_knowledge_base`, `check_context`, `none` or `in_progress`.")


class ReconciliationReport(BaseModel):
    checked_at: str
    s3_documents: int
    findings: list[ReconciliationFinding] = Field(default_factory=list)
    orphan_entities: int = Field(default=0, description="Entities a cleanup plan would delete.")
    warnings: list[str] = Field(default_factory=list)
    deletion_enabled: bool = False


class ReconciliationRun(BaseModel):
    started: list[str] = Field(default_factory=list, description="Operation ids started for documents deleted outside the application.")
    skipped: list[str] = Field(default_factory=list)
