"""Permanent deletion of one document: S3 object, then Knowledge Base sync, then an AWS Context check.

Workflow (one background worker per operation)
----------------------------------------------
0. Validate (in the request): deletion is switched on, the document id decodes to a key inside the configured prefix, the
   object exists, and the reader typed its file name. The bucket and key are never taken from the request.
   Then, still read-only: look the Document node up in the AWS Context graph and note which entities hang off it.
1. S3: ``DeleteObject`` for that one key, then ``HeadObject`` to confirm it is gone. A failure stops the workflow. S3 deletion
   is never retried by this code.
2. Knowledge Base: start an ingestion job (waiting for a running one first), follow it to the end, and confirm that the
   Knowledge Base no longer lists the document.
3. AWS Context: poll the graph (``SearchAgentContext``) until the Document node is gone. If it is still there when the wait
   ends, the status is "pending reconciliation", never "completed". Then a read-only DRY-RUN cleanup plan is made
   (``graph_cleanup.py``): the entities extracted from the document that no other document references. This code deletes nothing
   from the graph. The operation stays "partially completed" (context: cleanup pending) until the operator approves the plan and
   the graph has been verified; with graph deletion switched off it stays that way and only reports.

``completed`` needs all three steps verified. A retry restarts only the Knowledge Base or the Context step.

A document that was deleted from S3 outside the application is handled by ``reconcile``: the same Knowledge Base and Context steps
run for it, with S3 recorded as deleted by someone else. S3 is never touched for such a document.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from app.aws.context_service import ContextNode, ContextService
from app.aws.knowledge_base_ingestion import IngestionJob, IngestionJobConflict, KnowledgeBaseIngestion
from app.aws.s3_service import S3Service
from app.config import Settings
from app.schemas.deletion import (
    DeletionContextStatus,
    DeletionOperation,
    DeletionOptions,
    DeletionKnowledgeBaseStatus,
    OrphanCandidate,
    DeletionStatus,
    DeletionS3Status,
)
from app.services.deletion_store import DeletionStore, clean_text
from app.services.graph_cleanup import GraphCleanupService
from app.services.graph_service import KB_DOCUMENT_NODE_TYPE
from app.services.ingestion_service import BEDROCK_DOCUMENT_PROPERTY
from app.utils.exceptions import AppError, Conflict, DeletionDisabled, ValidationFailed
from app.utils.validators import decode_document_id, encode_document_id

logger = logging.getLogger("finance_intelligence.deletion")

JOB_POLL_SECONDS = 5.0
LIST_POLL_SECONDS = 5.0
CONTEXT_POLL_SECONDS = 15.0
MAX_NEIGHBOURS_EXAMINED = 60
MAX_ORPHAN_CANDIDATES = 50

REMOVED_DOCUMENT_STATUS = "NOT_FOUND"  # what ListKnowledgeBaseDocuments reports for an object that is no longer in S3
INTERRUPT_GRACE_SECONDS = 30  # an unfinished operation with no worker is only called interrupted after this long without news


class StepFailed(Exception):
    """A step ended without success. ``code`` and ``message`` are stored (short, without links)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _thread_runner(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="document-deletion", daemon=True).start()


@dataclass
class _Snapshot:
    node_id: str | None
    found: bool | None
    candidates: list[OrphanCandidate]


class DeletionService:
    def __init__(
        self,
        *,
        s3: S3Service,
        knowledge_base: KnowledgeBaseIngestion,
        context: ContextService,
        store: DeletionStore,
        settings: Settings,
        run: Callable[[Callable[[], None]], None] = _thread_runner,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        cleanup: GraphCleanupService | None = None,
    ) -> None:
        self._cleanup = cleanup
        if cleanup is not None:
            cleanup.on_verified = self._cleanup_verified
        self._s3 = s3
        self._kb = knowledge_base
        self._context = context
        self._store = store
        self._settings = settings
        self._run = run
        self._sleep = sleep
        self._monotonic = monotonic
        self._running: set[str] = set()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def options(self) -> DeletionOptions:
        return DeletionOptions(
            enabled=self._settings.document_deletion_enabled,
            s3_bucket=self._settings.s3_bucket_name,
            s3_prefix=self._settings.s3_prefix,
        )

    def start(self, document_id: str, confirm_name: str) -> DeletionOperation:
        """Validate the request and queue the deletion. Nothing is deleted before the checks pass."""
        self._require_enabled()
        key = decode_document_id(document_id, self._settings.s3_prefix)  # prefix, traversal, folder and .pdf checks
        self._s3.head(key)  # 404 when the document does not exist
        name = key.rsplit("/", 1)[-1]
        if confirm_name != name:
            raise ValidationFailed("The typed file name does not match the document. Nothing was deleted.", details={"reason": "name_mismatch"})
        operation_id = self._store.create(  # raises Conflict while a deletion of this key is active
            document_id=encode_document_id(key), document_name=name, s3_bucket=self._settings.s3_bucket_name, s3_key=key
        )
        self._launch(operation_id, lambda: self._execute(operation_id, key, name))
        return self._store.get(operation_id)

    def reconcile(self, key: str, *, knowledge_base_done: bool = False) -> DeletionOperation:
        """Run the Knowledge Base and Context steps for a document that is no longer in S3 but was not deleted by this application.

        S3 is only read: the object must be absent, and nothing is deleted there. Needs deletion switched on, because the
        Knowledge Base step starts an ingestion job.
        """
        self._require_enabled()
        key = decode_document_id(encode_document_id(key), self._settings.s3_prefix)
        if self._s3.exists(key):
            raise Conflict("The document still exists in S3, so it was not deleted outside the application.", details={"reason": "still_in_s3"})
        name = key.rsplit("/", 1)[-1]
        operation_id = self._store.create_external(document_id=encode_document_id(key), document_name=name, s3_bucket=self._settings.s3_bucket_name, s3_key=key)
        step = "context" if knowledge_base_done else "knowledge_base"
        if knowledge_base_done:
            self._store.update(operation_id, kb_status=DeletionKnowledgeBaseStatus.VERIFIED.value)
            self._store.add_event(operation_id, "knowledge_base", "already_removed", DeletionKnowledgeBaseStatus.VERIFIED.value, "The Knowledge Base no longer lists the document.")
        self._launch(operation_id, lambda: self._resume(operation_id, key, name, step))
        return self._store.get(operation_id)

    def get(self, operation_id: str) -> DeletionOperation:
        operation = self._store.get(operation_id)
        if operation.status in _ACTIVE and operation_id not in self._running:
            operation = self._mark_interrupted(operation)
        return operation

    def retry(self, operation_id: str) -> DeletionOperation:
        """Run the failed Knowledge Base or Context step again. S3 is never touched: the operation must have S3 recorded as deleted."""
        self._require_enabled()
        operation = self.get(operation_id)
        if operation.s3.status is not DeletionS3Status.DELETED:
            raise Conflict(
                "S3 deletion is not recorded as successful for this operation, so nothing can be retried. Nothing was deleted again.",
                details={"reason": "s3_not_deleted"},
            )
        if operation.retry_step is None:
            raise Conflict("This operation has no failed step to retry.", details={"reason": "nothing_to_retry", "status": operation.status.value})
        step = operation.retry_step
        status = DeletionStatus.KNOWLEDGE_BASE_SYNCING if step == "knowledge_base" else DeletionStatus.CONTEXT_UPDATING
        if not self._store.claim_retry(operation_id, step=step, status=status):
            raise Conflict("This operation is already running or cannot be retried.", details={"reason": "not_retryable"})
        key, name = operation.s3_key, operation.document_name
        self._launch(operation_id, lambda: self._resume(operation_id, key, name, step))
        return self._store.get(operation_id)

    # ------------------------------------------------------------------ #
    # Workers
    # ------------------------------------------------------------------ #
    def _require_enabled(self) -> None:
        if not self._settings.document_deletion_enabled:
            raise DeletionDisabled("Document deletion is switched off. Nothing was changed.", details={"setting": "DOCUMENT_DELETION_ENABLED"})

    def _launch(self, operation_id: str, work: Callable[[], None]) -> None:
        with self._lock:
            self._running.add(operation_id)

        def guarded() -> None:
            try:
                work()
            except Exception as exc:  # noqa: BLE001 - the worker must record any failure, never die silently
                logger.exception("Deletion %s ended with an unexpected error", operation_id)
                self._fail_unexpected(operation_id, exc)
            finally:
                with self._lock:
                    self._running.discard(operation_id)

        self._run(guarded)

    def _execute(self, operation_id: str, key: str, name: str) -> None:
        snapshot = self._snapshot(operation_id, key, name)
        if not self._delete_from_s3(operation_id, key):
            return
        self._resume(operation_id, key, name, "knowledge_base", snapshot)

    def _resume(self, operation_id: str, key: str, name: str, step: str, snapshot: _Snapshot | None = None) -> None:
        if step == "knowledge_base" and not self._sync_knowledge_base(operation_id, key):
            return
        self._verify_context(operation_id, key, name, snapshot)

    # ---- step 0: look at the graph before anything is deleted (read only) ---------------------------- #
    def _expected_bedrock_document(self, key: str) -> str:
        s = self._settings
        return f"{s.bedrock_knowledge_base_id}:{s.bedrock_data_source_id}:{self._kb.document_uri(key)}"

    def _snapshot(self, operation_id: str, key: str, name: str) -> _Snapshot:
        self._store.add_event(operation_id, "context", "snapshot_started", None, "Reading the graph (read only) before the document is deleted.")
        try:
            lookup = self._context.find_node_by_property(KB_DOCUMENT_NODE_TYPE, BEDROCK_DOCUMENT_PROPERTY, self._expected_bedrock_document(key), name)
            if not (lookup.found and lookup.node_id):
                self._store.update(operation_id, context_node_found_before=0 if lookup.exhaustive else None)
                self._store.add_event(operation_id, "context", "snapshot_done", None, "The Document node was not found in the graph before the deletion.")
                return _Snapshot(None, False if lookup.exhaustive else None, [])
            candidates = self._exclusive_neighbours(lookup.node_id, "connected only to this document before the deletion")
            self._store.update(
                operation_id, context_node_id=lookup.node_id, context_node_found_before=1,
                orphan_json=_dump(candidates),
            )
            self._store.add_event(operation_id, "context", "snapshot_done", None, f"Document node found. {len(candidates)} entity(ies) were connected only to it.")
            return _Snapshot(lookup.node_id, True, candidates)
        except AppError as exc:  # the graph could not be read: the deletion goes on, the candidates just cannot be listed
            self._store.add_event(operation_id, "context", "snapshot_failed", None, f"{exc.code}: {exc.message}")
            return _Snapshot(None, None, [])

    def _exclusive_neighbours(self, node_id: str, reason: str) -> list[OrphanCandidate]:
        """Entities whose ONLY relationship is with ``node_id``. An entity whose neighbours cannot be read completely is not listed."""
        outcome = self._context.traverse(node_id)
        found: list[OrphanCandidate] = []
        for neighbour in outcome.neighbors[:MAX_NEIGHBOURS_EXAMINED]:
            if neighbour.id == node_id:
                continue
            around = self._context.traverse(neighbour.id)
            if around.truncated:
                continue
            if {other.id for other in around.neighbors} <= {node_id}:
                found.append(_candidate(neighbour, reason))
            if len(found) >= MAX_ORPHAN_CANDIDATES:
                break
        return found

    # ---- step 1: S3 ----------------------------------------------------------------------------- #
    def _delete_from_s3(self, operation_id: str, key: str) -> bool:
        store = self._store
        store.update(operation_id, status=DeletionStatus.DELETING_FROM_S3.value, s3_status=DeletionS3Status.DELETING.value, message="Deleting the document from S3.")
        store.add_event(operation_id, "s3", "delete_started", DeletionS3Status.DELETING.value, None)
        try:
            self._s3.delete_object(key)
        except AppError as exc:
            self._finish_failed_s3(operation_id, exc.code, exc.message)
            return False
        try:
            still_there = self._s3.exists(key)
        except AppError as exc:
            self._finish_failed_s3(operation_id, "s3_delete_unconfirmed", f"S3 accepted the delete but the result could not be checked ({exc.code}). Check the document list; the delete is not retried.")
            return False
        if still_there:
            self._finish_failed_s3(operation_id, "s3_object_still_exists", "S3 accepted the delete but the object is still there. The delete is not retried.")
            return False
        store.update(
            operation_id, status=DeletionStatus.S3_DELETED.value, s3_status=DeletionS3Status.DELETED.value, s3_deleted_at=_now(),
            message="The document was deleted from S3. Starting the Knowledge Base sync.",
        )
        store.add_event(operation_id, "s3", "deleted", DeletionS3Status.DELETED.value, "Confirmed: the object no longer exists.")
        return True

    def _finish_failed_s3(self, operation_id: str, code: str, message: str) -> None:
        self._store.update(
            operation_id, status=DeletionStatus.FAILED.value, s3_status=DeletionS3Status.FAILED.value, error_step="s3", error_code=code,
            error_message=message, message="The deletion stopped: S3 did not confirm the deletion. Nothing else was changed.", completed_at=_now(),
        )
        self._store.add_event(operation_id, "s3", "failed", DeletionS3Status.FAILED.value, f"{code}: {message}")

    # ---- step 2: Knowledge Base ------------------------------------------------------------------ #
    def _sync_knowledge_base(self, operation_id: str, key: str) -> bool:
        store = self._store
        store.update(
            operation_id, status=DeletionStatus.KNOWLEDGE_BASE_SYNCING.value, kb_status=DeletionKnowledgeBaseStatus.SYNCING.value,
            message="Syncing the Knowledge Base so that it forgets the document.",
        )
        deadline = self._monotonic() + self._settings.ingestion_timeout_seconds
        try:
            job = self._start_job(operation_id, deadline)
            job = self._follow_job(operation_id, job, deadline)
            self._confirm_unlisted(operation_id, key)
        except StepFailed as failure:
            store.update(
                operation_id, status=DeletionStatus.PARTIALLY_COMPLETED.value, kb_status=DeletionKnowledgeBaseStatus.FAILED.value, error_step="knowledge_base",
                error_code=failure.code, error_message=failure.message, completed_at=_now(),
                message="The document is deleted from S3, but the Knowledge Base sync did not finish. Retry the Knowledge Base step.",
            )
            store.add_event(operation_id, "knowledge_base", "failed", DeletionKnowledgeBaseStatus.FAILED.value, f"{failure.code}: {failure.message}")
            return False
        except AppError as exc:
            store.update(
                operation_id, status=DeletionStatus.PARTIALLY_COMPLETED.value, kb_status=DeletionKnowledgeBaseStatus.FAILED.value, error_step="knowledge_base",
                error_code=exc.code, error_message=exc.message, completed_at=_now(),
                message="The document is deleted from S3, but AWS refused or failed the Knowledge Base sync. Retry the Knowledge Base step.",
            )
            store.add_event(operation_id, "knowledge_base", "failed", DeletionKnowledgeBaseStatus.FAILED.value, f"{exc.code}: {exc.message}")
            return False
        store.update(
            operation_id, status=DeletionStatus.KNOWLEDGE_BASE_UPDATED.value, kb_status=DeletionKnowledgeBaseStatus.VERIFIED.value,
            message="The Knowledge Base no longer lists the document. Checking AWS Context.",
        )
        store.add_event(operation_id, "knowledge_base", "verified", DeletionKnowledgeBaseStatus.VERIFIED.value, "The document is no longer listed.")
        return True

    def _start_job(self, operation_id: str, deadline: float) -> IngestionJob:
        """Start an ingestion job. While another job is running it waits for it, then starts its own: a job that began before the
        object was deleted may not have noticed the deletion."""
        while True:
            try:
                job = self._kb.start_job()
            except IngestionJobConflict:
                self._store.add_event(operation_id, "knowledge_base", "waiting_for_running_job", None, "Another ingestion job is running; waiting for it to finish.")
                self._wait_for_running_jobs(deadline)
                continue
            self._store.update(operation_id, ingestion_job_id=job.job_id, ingestion_job_status=job.status)
            self._store.add_event(operation_id, "knowledge_base", "job_started", job.status, f"Ingestion job {job.job_id}.")
            return job

    def _wait_for_running_jobs(self, deadline: float) -> None:
        while any(job.active for job in self._kb.recent_jobs()):
            if self._monotonic() >= deadline:
                raise StepFailed("ingestion_timeout", "Another ingestion job kept running until the time limit, so the sync could not start.")
            self._sleep(JOB_POLL_SECONDS)

    def _follow_job(self, operation_id: str, job: IngestionJob, deadline: float) -> IngestionJob:
        while job.active:
            if self._monotonic() >= deadline:
                raise StepFailed("ingestion_timeout", f"The ingestion job did not finish within {self._settings.ingestion_timeout_seconds} seconds.")
            self._sleep(JOB_POLL_SECONDS)
            job = self._kb.get_job(job.job_id)
            self._store.update(operation_id, ingestion_job_status=job.status)
        deleted = job.statistics.get("numberOfDocumentsDeleted")
        self._store.update(operation_id, ingestion_job_status=job.status, documents_deleted=deleted)
        self._store.add_event(operation_id, "knowledge_base", "job_finished", job.status, f"documents deleted by the job: {deleted}")
        if job.status != "COMPLETE":  # FAILED and STOPPED, and anything else that is not a success
            reasons = "; ".join(job.failure_reasons) or "no reason given"
            raise StepFailed("ingestion_failed", f"The ingestion job ended as {job.status}: {reasons}")
        return job

    def _confirm_unlisted(self, operation_id: str, key: str) -> None:
        """The job is over; the Knowledge Base must no longer list the document. It may need a moment, so it is checked for a while."""
        deadline = self._monotonic() + self._settings.indexing_grace_seconds
        while True:
            document = self._kb.find_document(key)
            # AWS keeps a record for a document it has dropped, with the status NOT_FOUND (the object is gone from the data source and
            # can no longer be retrieved). That is the removed state, not a document that is still indexed.
            if document is None or document.status == REMOVED_DOCUMENT_STATUS:
                return
            if self._monotonic() >= deadline:
                raise StepFailed("document_still_indexed", f"The ingestion job finished but the Knowledge Base still lists the document (status {document.status}).")
            self._sleep(LIST_POLL_SECONDS)

    # ---- step 3: AWS Context (read only) ------------------------------------------------------- #
    def _verify_context(self, operation_id: str, key: str, name: str, snapshot: _Snapshot | None) -> None:
        store = self._store
        store.update(
            operation_id, status=DeletionStatus.CONTEXT_UPDATING.value, context_status=DeletionContextStatus.CHECKING.value,
            message="Checking whether the Document node has left the AWS Context graph.",
        )
        deadline = self._monotonic() + self._settings.context_verification_timeout_seconds
        expected = self._expected_bedrock_document(key)
        node_id: str | None = None
        last_error: str | None = None
        while True:
            try:
                lookup = self._context.find_node_by_property(KB_DOCUMENT_NODE_TYPE, BEDROCK_DOCUMENT_PROPERTY, expected, name)
            except AppError as exc:
                if exc.details.get("aws_error_code") == "ValidationException":
                    self._context_failed(operation_id, exc.code, exc.message)
                    return
                last_error = f"{exc.code}: {exc.message}"
            else:
                last_error = None
                if lookup.found:
                    node_id = lookup.node_id
                elif lookup.exhaustive:
                    self._context_verified(operation_id, snapshot, key)
                    return
            if self._monotonic() >= deadline:
                break
            self._sleep(CONTEXT_POLL_SECONDS)
        if node_id and last_error is None:
            self._context_pending(operation_id, node_id, snapshot)
        else:
            self._context_failed(operation_id, "context_check_inconclusive", last_error or "The graph search could not rule the Document node out within the time limit.")

    def _remaining_candidates(self, operation_id: str, snapshot: _Snapshot | None, *, node_present: bool) -> list[OrphanCandidate]:
        """Entities that were connected only to the document and, as far as the graph shows now, to nothing else. Read only.

        The pool is what was seen before the deletion (this run's snapshot, or what an earlier run stored). Each one is read
        again: an entity that has gained another relationship is shared and is not listed, one that no longer exists is skipped.
        """
        context = self._store.get(operation_id).context
        anchor = context.document_node_id
        pool = snapshot.candidates if snapshot and snapshot.candidates else context.orphan_candidates
        if not pool and node_present and anchor:
            try:
                return self._exclusive_neighbours(anchor, "connected only to the Document node that is still in the graph")
            except AppError:
                return []
        remaining: list[OrphanCandidate] = []
        for candidate in pool:
            try:
                around = self._context.traverse(candidate.node_id)
            except AppError:
                continue  # it no longer exists, or it cannot be read: it is not reported
            if around.truncated:
                continue
            if {node.id for node in around.neighbors} - ({anchor} if anchor else set()):
                continue  # it has another relationship: it is shared
            reason = (
                "still connected only to the Document node that remains in the graph"
                if node_present
                else "no relationship is left after the Document node left the graph"
            )
            remaining.append(OrphanCandidate(node_id=candidate.node_id, label=candidate.label, node_type=candidate.node_type, reason=reason))
        return remaining

    def _cleanup_verified(self, operation_id: str) -> None:
        """The graph cleanup of this operation was applied and verified: all three services are clean."""
        note = "The entities that only this document referenced were removed from the graph. The ontology and shared entities are unchanged."
        self._store.update(
            operation_id, status=DeletionStatus.COMPLETED.value, context_status=DeletionContextStatus.VERIFIED.value, reconciliation_note=note,
            error_step=None, error_code=None, error_message=None, completed_at=_now(),
            message="Completed: S3, the Knowledge Base and the AWS Context graph no longer hold the document or its exclusive entities.",
        )
        self._store.add_event(operation_id, "context", "cleanup_verified", DeletionContextStatus.VERIFIED.value, note)

    def _plan_cleanup(self, operation_id: str, key: str) -> bool:
        """Make (or reuse) the read-only cleanup plan. True when entities remain to be removed, so the operation is not complete yet."""
        existing = self._store.get(operation_id).context.cleanup
        if existing is not None and existing.status in ("backed_up", "awaiting_approval", "publishing"):
            return True  # a plan is already being carried out: do not replace it
        if existing is not None and existing.status == "verified":
            return False
        try:
            plan = self._cleanup.dry_run(scope_key=key, operation_id=operation_id)  # type: ignore[union-attr]
        except AppError as exc:
            self._store.add_event(operation_id, "context", "cleanup_plan_failed", None, f"{exc.code}: {exc.message}")
            return False
        names = ", ".join(item.label for item in plan.to_delete[:5])
        self._store.add_event(
            operation_id, "context", "cleanup_plan_ready", None,
            f"{len(plan.to_delete)} entity(ies) would be deleted ({names}); {len(plan.to_retain)} kept. Nothing was deleted.",
        )
        return bool(plan.to_delete)

    def _context_verified(self, operation_id: str, snapshot: _Snapshot | None, key: str | None = None) -> None:
        if self._cleanup is not None and key is not None and self._plan_cleanup(operation_id, key):
            note = (
                "The Document node is gone from the graph. Entities that only this document referenced are still stored. A dry-run cleanup plan "
                "lists them; nothing is deleted until you approve it."
            )
            self._store.update(
                operation_id, status=DeletionStatus.PARTIALLY_COMPLETED.value, context_status=DeletionContextStatus.CLEANUP_PENDING.value,
                reconciliation_note=note, completed_at=_now(),
                message="The document is gone from S3, the Knowledge Base and the Document node. Its exclusive entities are still in the graph (cleanup pending your approval).",
            )
            self._store.add_event(operation_id, "context", "cleanup_pending", DeletionContextStatus.CLEANUP_PENDING.value, note)
            return
        candidates = self._remaining_candidates(operation_id, snapshot, node_present=False)
        note = (
            "The Document node is gone from the graph. Entities that were connected only to it are listed for review; none was deleted."
            if candidates
            else "The Document node is gone from the graph."
        )
        self._store.update(
            operation_id, status=DeletionStatus.COMPLETED.value, context_status=DeletionContextStatus.VERIFIED.value, orphan_json=_dump(candidates),
            reconciliation_note=note, completed_at=_now(), message="Completed: S3, the Knowledge Base and the AWS Context graph no longer hold the document.",
        )
        self._store.add_event(operation_id, "context", "verified", DeletionContextStatus.VERIFIED.value, note)
    def _context_pending(self, operation_id: str, node_id: str, snapshot: _Snapshot | None) -> None:
        self._store.update(operation_id, context_node_id=node_id)
        candidates = self._remaining_candidates(operation_id, snapshot, node_present=True)
        note = (
            "The Document node is still in the AWS Context graph. AWS Context has no document-level delete or refresh that this application uses, "
            "so the graph needs reconciliation. Nothing was removed from the graph."
        )
        self._store.update(
            operation_id, status=DeletionStatus.PARTIALLY_COMPLETED.value, context_status=DeletionContextStatus.PENDING_RECONCILIATION.value, context_node_id=node_id,
            orphan_json=_dump(candidates), reconciliation_note=note, error_step="context", error_code="context_pending_reconciliation",
            error_message="The Document node is still in the graph.", completed_at=_now(),
            message="The document is deleted from S3 and the Knowledge Base, but its node is still in the AWS Context graph (pending reconciliation).",
        )
        self._store.add_event(operation_id, "context", "pending_reconciliation", DeletionContextStatus.PENDING_RECONCILIATION.value, note)

    def _context_failed(self, operation_id: str, code: str, message: str) -> None:
        self._store.update(
            operation_id, status=DeletionStatus.PARTIALLY_COMPLETED.value, context_status=DeletionContextStatus.FAILED.value, error_step="context",
            error_code=code, error_message=message, completed_at=_now(),
            message="The document is deleted from S3 and the Knowledge Base, but the AWS Context graph could not be checked. Retry the Context step.",
        )
        self._store.add_event(operation_id, "context", "failed", DeletionContextStatus.FAILED.value, f"{code}: {message}")

    # ---- failures outside the steps ------------------------------------------------------------- #
    def _fail_unexpected(self, operation_id: str, exc: Exception) -> None:
        try:
            current = self._store.get(operation_id)
            deleted = current.s3.status is DeletionS3Status.DELETED
            fields: dict[str, object] = {}
            if not deleted and current.s3.status in (DeletionS3Status.PENDING, DeletionS3Status.DELETING):
                fields["s3_status"] = DeletionS3Status.FAILED.value  # S3 was not confirmed deleted
            self._store.update(
                operation_id, status=(DeletionStatus.PARTIALLY_COMPLETED if deleted else DeletionStatus.FAILED).value, error_step="internal",
                error_code="internal_error", error_message=f"Unexpected {type(exc).__name__}. See the backend log.", completed_at=_now(),
                message="The deletion stopped because of an unexpected error." + (" The document is already deleted from S3." if deleted else ""),
                **fields,
            )
            self._store.add_event(operation_id, "internal", "failed", None, type(exc).__name__)
        except Exception:  # noqa: BLE001
            logger.exception("Could not record the failure of deletion %s", operation_id)

    def _mark_interrupted(self, operation: DeletionOperation) -> DeletionOperation:
        """An operation that is marked running but has no worker in this process (the backend restarted): record that it stopped.
        A fresh operation is left alone for a moment, because its worker is about to be registered."""
        last = operation.history[-1].at if operation.history else operation.started_at
        if (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() < INTERRUPT_GRACE_SECONDS:
            return operation
        deleted = operation.s3.status is DeletionS3Status.DELETED
        fields: dict[str, object] = {}
        if not deleted and operation.s3.status in (DeletionS3Status.PENDING, DeletionS3Status.DELETING):
            fields["s3_status"] = DeletionS3Status.FAILED.value
        self._store.update(
            operation.operation_id, status=(DeletionStatus.PARTIALLY_COMPLETED if deleted else DeletionStatus.FAILED).value, error_step="interrupted",
            error_code="interrupted", error_message="The backend stopped while this deletion was running.", completed_at=_now(),
            message="The deletion was interrupted." + (" S3 deletion was already done: retry the unfinished step." if deleted else " S3 was not confirmed deleted."),
            **fields,
        )
        self._store.add_event(operation.operation_id, "operation", "interrupted", None, "No worker was running for this operation.")
        return self._store.get(operation.operation_id)

_ACTIVE = frozenset(
    {
        DeletionStatus.PENDING, DeletionStatus.DELETING_FROM_S3, DeletionStatus.S3_DELETED, DeletionStatus.KNOWLEDGE_BASE_SYNCING,
        DeletionStatus.KNOWLEDGE_BASE_UPDATED, DeletionStatus.CONTEXT_UPDATING,
    }
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _candidate(node: ContextNode, reason: str) -> OrphanCandidate:
    props = node.properties
    label = next((str(props[k]) for k in ("name", "title") if isinstance(props.get(k), str) and props[k].strip()), node.id)
    node_type = props.get("nodeType") if isinstance(props.get("nodeType"), str) else None
    return OrphanCandidate(node_id=node.id, label=clean_text(label, 160) or node.id, node_type=node_type, reason=reason)


def _dump(candidates: list[OrphanCandidate]) -> str:
    return json.dumps([c.model_dump() for c in candidates])
