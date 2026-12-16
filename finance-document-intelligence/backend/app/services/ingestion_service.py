"""Knowledge Base ingestion of an uploaded document, with its status worked out from AWS (no database).

Starting
--------
``ingest`` starts an ingestion job for the existing data source, but only when that is needed:

* the Knowledge Base already lists the document as INDEXED  -> nothing is started;
* a job that can include the document is already running      -> that job is followed, no second job is started;
* a job is running that started BEFORE the upload             -> it cannot include the document and a second job
  cannot run at the same time, so the request is refused with a retry hint (409);
* a job that can include it has just completed and the document is still being indexed -> wait, do not start again.

AWS Context
-----------
Once the Knowledge Base has indexed the document, the status follows it into AWS Context in three read-only steps:

1. the context must be able to answer (``ContextReadinessService``): a deleted, inactive or disconnected context fails at once with
   its own message instead of waiting out the timeout;
2. the Document node must be in the graph (``CONTEXT_PROCESSING`` until it is);
3. when ``verify_extraction`` is on, the entities and relationships extracted from the document must be there too
   (``CONTEXT_EXTRACTING`` until they are). A document is ``GRAPH_UPDATED`` only after this. If nothing was extracted, nothing is in
   flight and ``context_extraction_grace_seconds`` have passed, it completes with ``entities_extracted`` 0 and says so.

Status
------
``INGESTION_COMPLETED`` is reported only when ``ListKnowledgeBaseDocuments`` lists THIS document (matched by its
S3 URI) as INDEXED. A started job, or a job that reports COMPLETE, is not enough: after COMPLETE the document is
watched for ``indexing_grace_seconds`` and then reported FAILED (``document_not_indexed``) if it is still not
INDEXED. A job that runs longer than ``ingestion_timeout_seconds`` is reported FAILED (``ingestion_timeout``); the
job itself is not stopped.

A job "can include" a document when it started after the document was uploaded. S3 objects are never overwritten,
so an INDEXED document is final.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from app.aws.context_service import ContextService
from app.schemas.context_readiness import ReadinessState
from app.services.context_readiness import ContextReadinessService

from app.aws.knowledge_base_ingestion import (
    DOCUMENT_FAILED_STATUSES,
    DOCUMENT_INDEXED,
    DOCUMENT_WORKING_STATUSES,
    IngestionJob,
    IngestionJobConflict,
    KbDocument,
    KnowledgeBaseIngestion,
)
from app.config import Settings
from app.schemas.document import DocumentMetadata
from app.schemas.upload import ContextStatus, IngestionStatusResponse, ProcessingStatus
from app.services.document_service import DocumentService
from app.services.graph_service import KB_DOCUMENT_NODE_TYPE
from app.utils.cache import TTLCache
from app.utils.exceptions import AppError, AwsServiceUnavailable, AwsThrottled, Conflict, UpstreamTimeout, ValidationFailed

logger = logging.getLogger("finance_intelligence.ingestion")

POLL_AFTER_SECONDS = 10
RETRY_AFTER_SECONDS = 30
# A found Document node is final (S3 objects are never overwritten), so it is cached for a while. A "not found" is
# cached only briefly, so that several browsers polling the same document share one search. Errors are never cached.
FOUND_CACHE_SECONDS = 300
MISSING_CACHE_SECONDS = 5
BEDROCK_DOCUMENT_PROPERTY = "bedrockDocument"
# A job started this long before the upload (clock differences between S3 and Bedrock) still counts as after it.
COVER_TOLERANCE = timedelta(seconds=2)
_JOB_ID_RE = re.compile(r"^[0-9A-Za-z]{10}$")  # the format AWS uses for ingestion job ids
# States in which waiting longer cannot help: the context cannot answer at all. NOT_INGESTED and INGESTING are the normal wait for a
# first document, so they are not in this set.
CONTEXT_BLOCKING_STATES = frozenset(
    {
        ReadinessState.NOT_CONFIGURED, ReadinessState.NOT_FOUND, ReadinessState.WRONG_REGION, ReadinessState.NOT_ACTIVE,
        ReadinessState.NO_CONNECTION, ReadinessState.CONNECTION_NOT_READY,
    }
)


class IngestionService:
    def __init__(
        self,
        documents: DocumentService,
        ingestion: KnowledgeBaseIngestion,
        settings: Settings,
        *,
        clock: Callable[[], datetime] | None = None,
        context: ContextService | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        found_cache: TTLCache[str, str] | None = None,
        missing_cache: TTLCache[str, bool] | None = None,
        readiness: ContextReadinessService | None = None,
        verify_extraction: bool = False,
        extracted_cache: TTLCache[str, tuple[int, int]] | None = None,
    ) -> None:
        self._documents = documents
        self._ingestion = ingestion
        self._settings = settings
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        # Context verification is optional: without ``context`` the status stops at INGESTION_COMPLETED.
        self._context = context
        self._monotonic = monotonic
        self._readiness = readiness
        self._verify_extraction = verify_extraction
        self._extracted_cache: TTLCache[str, tuple[int, int]] = TTLCache(FOUND_CACHE_SECONDS) if extracted_cache is None else extracted_cache
        # s3_key -> monotonic time at which this process first saw the Document node. A restart restarts the wait.
        self._node_first_seen: dict[str, float] = {}
        self._found_cache: TTLCache[str, str] = TTLCache(FOUND_CACHE_SECONDS) if found_cache is None else found_cache
        self._missing_cache: TTLCache[str, bool] = TTLCache(MISSING_CACHE_SECONDS) if missing_cache is None else missing_cache
        # s3_key -> monotonic time at which this process first saw the document INDEXED. A restart restarts the wait.
        self._first_indexed: dict[str, float] = {}
        self._timer_lock = threading.Lock()
        # Checking for a running job and starting one are two AWS calls. This lock stops two requests to this
        # backend from interleaving them; ConflictException from AWS covers anything outside this process.
        self._start_lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # Public
    # ------------------------------------------------------------------ #
    def status(self, document_id: str, ingestion_job_id: str | None = None) -> IngestionStatusResponse:
        """The current status of one uploaded document, including AWS Context once it is indexed. Reads only."""
        result = self._ingestion_status(document_id, ingestion_job_id)
        if self._context is None or result.status is not ProcessingStatus.INGESTION_COMPLETED:
            return result
        return self._with_context(result)

    def _ingestion_status(self, document_id: str, ingestion_job_id: str | None) -> IngestionStatusResponse:
        """The Knowledge Base part of the status."""
        if ingestion_job_id is not None and not _JOB_ID_RE.match(ingestion_job_id):
            raise ValidationFailed("Invalid ingestion job id.")
        document = self._documents.get_document(document_id)
        kb_document = self._ingestion.find_document(document.s3_key)
        if kb_document is not None and kb_document.status == DOCUMENT_INDEXED:
            return self._evaluate(document, kb_document, None, None)
        if ingestion_job_id is not None:
            return self._evaluate(document, kb_document, self._ingestion.get_job(ingestion_job_id), None)
        jobs = self._ingestion.recent_jobs()
        covering = next((j for j in jobs if self._covers(j, document)), None)
        busy = next((j for j in jobs if j.active and not self._covers(j, document)), None)
        return self._evaluate(document, kb_document, covering, busy)

    def ingest(self, document_id: str) -> IngestionStatusResponse:
        """Start ingestion of an uploaded document, or follow the job that already covers it."""
        document = self._documents.get_document(document_id)
        with self._start_lock:
            kb_document = self._ingestion.find_document(document.s3_key)
            if kb_document is not None and kb_document.status == DOCUMENT_INDEXED:
                return self._evaluate(document, kb_document, None, None)  # already indexed: start nothing

            jobs = self._ingestion.recent_jobs()
            running = next((j for j in jobs if j.active), None)
            if running is not None:
                if self._covers(running, document):
                    return self._evaluate(document, kb_document, running, None, attached=True)
                raise self._busy(running)

            covering = next((j for j in jobs if self._covers(j, document)), None)
            current = self._evaluate(document, kb_document, covering, None)
            if current.status is ProcessingStatus.INGESTION_IN_PROGRESS:
                return current  # already being indexed: a second job would only repeat the work

            try:
                job = self._ingestion.start_job()
            except IngestionJobConflict:
                # Another process started a job between the check and the start.
                running = next((j for j in self._ingestion.recent_jobs() if j.active), None)
                if running is None:
                    raise Conflict(
                        "AWS reports that an ingestion job is already running. Try again in a moment.",
                        details={"reason": "ingestion_busy", "retry_after_seconds": RETRY_AFTER_SECONDS},
                    ) from None
                if self._covers(running, document):
                    return self._evaluate(document, kb_document, running, None, attached=True)
                raise self._busy(running) from None
            return self._evaluate(document, kb_document, job, None, started=True)

    # ------------------------------------------------------------------ #
    # AWS Context verification
    # ------------------------------------------------------------------ #
    def _with_context(self, indexed: IngestionStatusResponse) -> IngestionStatusResponse:
        """Add the AWS Context step to a document the Knowledge Base reports INDEXED.

        ``GRAPH_UPDATED`` only when a Document node whose ``bedrockDocument`` equals
        ``<knowledge base>:<data source>:<s3 uri>`` is in the search response. Everything else is either still
        waiting (``CONTEXT_PROCESSING``) or, once ``context_verification_timeout_seconds`` has passed since this
        process first saw the document indexed, ``FAILED``. A temporary AWS error is never read as "node missing".
        """
        assert self._context is not None
        document = indexed.document
        key = document.s3_key
        now = self._monotonic()
        with self._timer_lock:
            first_seen = self._first_indexed.setdefault(key, now)
        expired = now - first_seen >= self._settings.context_verification_timeout_seconds

        node_id = self._found_cache.get(key)
        if node_id is not None:
            return self._context_found(indexed, node_id)

        blocked = self._context_blocker()
        if blocked is not None:
            return self._context_update(indexed, ProcessingStatus.FAILED, ContextStatus.FAILED, blocked, reason="context_not_ready")

        error_code: str | None = None
        exhaustive = True
        if self._missing_cache.get(key) is None:
            expected = f"{self._settings.bedrock_knowledge_base_id}:{self._settings.bedrock_data_source_id}:{self._ingestion.document_uri(key)}"
            try:
                lookup = self._context.find_node_by_property(KB_DOCUMENT_NODE_TYPE, BEDROCK_DOCUMENT_PROPERTY, expected, document.name)
            except (AwsThrottled, UpstreamTimeout) as exc:
                error_code = str(exc.details.get("aws_error_code") or exc.code)
            except AwsServiceUnavailable as exc:
                if exc.details.get("aws_error_code") == "ValidationException":
                    raise  # the request itself is wrong: waiting will not fix it
                error_code = str(exc.details.get("aws_error_code") or exc.details.get("reason") or exc.code)
            else:
                if lookup.found and lookup.node_id:
                    self._found_cache.set(key, lookup.node_id)
                    return self._context_found(indexed, lookup.node_id)
                exhaustive = lookup.exhaustive
                if exhaustive:
                    self._missing_cache.set(key, True)
            if error_code is not None:
                logger.warning("Context check for a document failed with %s", error_code)

        waited = self._duration(self._settings.context_verification_timeout_seconds)
        if error_code is not None:
            if not expired:
                return self._context_update(
                    indexed, ProcessingStatus.CONTEXT_PROCESSING, ContextStatus.PROCESSING,
                    "The document is indexed. AWS Context could not be checked just now (temporary AWS error). Checking again.",
                    reason="context_check_unavailable", poll=RETRY_AFTER_SECONDS,
                )
            return self._context_update(
                indexed, ProcessingStatus.FAILED, ContextStatus.FAILED,
                f"AWS Context could not be checked for {waited}; the last AWS error was {error_code}. The document is indexed. Check again later.",
                reason="context_check_failed",
            )
        if not expired:
            return self._context_update(
                indexed, ProcessingStatus.CONTEXT_PROCESSING, ContextStatus.PROCESSING,
                "The document is indexed. Waiting for its Document node to appear in AWS Context.",
                reason="waiting_for_context", poll=POLL_AFTER_SECONDS,
            )
        if not exhaustive:
            return self._context_update(
                indexed, ProcessingStatus.FAILED, ContextStatus.FAILED,
                f"AWS Context could not be searched completely, and the Document node was not found within {waited}. Check again later.",
                reason="context_check_failed",
            )
        return self._context_update(
            indexed, ProcessingStatus.FAILED, ContextStatus.FAILED,
            f"The document is indexed, but its Document node did not appear in AWS Context within {waited}. Check again later: the node may still appear.",
            reason="context_not_updated",
        )

    def _context_blocker(self) -> str | None:
        """The message to show when the configured context cannot answer at all (deleted, inactive, not connected...), else None.

        A failure of the readiness check itself (AWS unreachable, no permission) is not a verdict: the normal search below reports it."""
        if self._readiness is None:
            return None
        try:
            readiness = self._readiness.check()
        except AppError:
            return None
        return readiness.message if readiness.state in CONTEXT_BLOCKING_STATES else None

    def _context_found(self, indexed: IngestionStatusResponse, node_id: str) -> IngestionStatusResponse:
        key = indexed.document.s3_key
        with self._timer_lock:
            self._first_indexed.pop(key, None)
        if not self._verify_extraction or self._context is None:
            result = self._context_update(
                indexed, ProcessingStatus.GRAPH_UPDATED, ContextStatus.COMPLETED,
                "The document is indexed and its Document node is in the AWS Context graph.",
            )
            return result.model_copy(update={"context_node_id": node_id})
        return self._extraction(indexed, node_id)

    def _extraction(self, indexed: IngestionStatusResponse, node_id: str) -> IngestionStatusResponse:
        """The Document node is in the graph. Complete only when what was extracted from the document is in the graph too."""
        assert self._context is not None
        key = indexed.document.s3_key
        counts = self._extracted_cache.get(key)
        if counts is not None:
            return self._extracted(indexed, node_id, *counts)
        now = self._monotonic()
        with self._timer_lock:
            first_seen = self._node_first_seen.setdefault(key, now)

        def extracting(message: str, reason: str) -> IngestionStatusResponse:
            result = self._context_update(indexed, ProcessingStatus.CONTEXT_EXTRACTING, ContextStatus.EXTRACTING, message, reason=reason, poll=POLL_AFTER_SECONDS)
            return result.model_copy(update={"context_node_id": node_id})

        try:
            around = self._context.traverse(node_id)
        except AppError as exc:  # temporary: never read as "nothing was extracted"
            logger.warning("Extraction check of a document failed with %s", exc.code)
            return extracting("The Document node is in AWS Context. Its relationships could not be read just now; checking again.", "extraction_check_unavailable")
        entities = [n for n in around.neighbors if n.id != node_id]
        if entities or around.edges:
            counts = (len(entities), len(around.edges))
            self._extracted_cache.set(key, counts)
            with self._timer_lock:
                self._node_first_seen.pop(key, None)
            return self._extracted(indexed, node_id, *counts)

        in_flight: int | None = None
        if self._readiness is not None:
            try:
                in_flight = self._readiness.change_sets_in_flight()
            except AppError:
                in_flight = None  # unknown: do not complete on a guess
        settled = in_flight == 0 and now - first_seen >= self._settings.context_extraction_grace_seconds
        if not settled:
            return extracting("The Document node is in AWS Context. Waiting for the entities and relationships extracted from it.", "extracting_entities")
        with self._timer_lock:
            self._node_first_seen.pop(key, None)
        return self._extracted(indexed, node_id, 0, 0)

    def _extracted(self, indexed: IngestionStatusResponse, node_id: str, entities: int, relationships: int) -> IngestionStatusResponse:
        if entities or relationships:
            message = f"The document is in the AWS Context graph with {entities} connected entit{'y' if entities == 1 else 'ies'} and {relationships} relationship{'' if relationships == 1 else 's'}."
        else:
            message = (
                "The document is in the AWS Context graph, but AWS Context extracted no entities or relationships from it, and nothing is still "
                "being processed. The graph shows only the Document node."
            )
        result = self._context_update(indexed, ProcessingStatus.GRAPH_UPDATED, ContextStatus.COMPLETED, message, reason=None if (entities or relationships) else "no_entities_extracted")
        return result.model_copy(update={"context_node_id": node_id, "entities_extracted": entities, "relationships_extracted": relationships})

    @staticmethod
    def _context_update(
        indexed: IngestionStatusResponse,
        status: ProcessingStatus,
        context_status: ContextStatus,
        message: str,
        *,
        reason: str | None = None,
        poll: int | None = None,
    ) -> IngestionStatusResponse:
        failed = status is ProcessingStatus.FAILED
        return indexed.model_copy(update={
            "status": status,
            "context_status": context_status,
            "reason": reason,
            "message": message,
            "poll_after_seconds": poll,
            "error_code": reason if failed else None,
            "error_message": message if failed else None,
        })

    @staticmethod
    def _duration(seconds: int) -> str:
        if seconds % 60 == 0:
            minutes = seconds // 60
            return f"{minutes} minute" + ("" if minutes == 1 else "s")
        return f"{seconds} seconds"

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _covers(job: IngestionJob, document: DocumentMetadata) -> bool:
        """Whether the job started late enough to have seen the document."""
        if job.started_at is None or document.last_modified is None:
            return True
        return job.started_at >= document.last_modified - COVER_TOLERANCE

    @staticmethod
    def _busy(running: IngestionJob) -> Conflict:
        return Conflict(
            "Another ingestion job, started before this document was uploaded, is running. It will not include this "
            "document and only one job can run at a time. Try again when it has finished.",
            details={"reason": "ingestion_busy", "ingestion_job_id": running.job_id, "retry_after_seconds": RETRY_AFTER_SECONDS},
        )

    def _evaluate(
        self,
        document: DocumentMetadata,
        kb: KbDocument | None,
        job: IngestionJob | None,
        busy: IngestionJob | None,
        *,
        started: bool = False,
        attached: bool = False,
    ) -> IngestionStatusResponse:
        now = self._clock()
        timeout = timedelta(seconds=self._settings.ingestion_timeout_seconds)
        grace = timedelta(seconds=self._settings.indexing_grace_seconds)
        kb_status = kb.status if kb else None

        def respond(status: ProcessingStatus, message: str, *, reason: str | None = None, poll: int | None = None) -> IngestionStatusResponse:
            failed = status is ProcessingStatus.FAILED
            failure = list(job.failure_reasons) if job and failed else []
            if failed and kb and kb.status_reason:
                failure.append(kb.status_reason)
            return IngestionStatusResponse(
                document=document,
                document_id=document.document_id,
                ingestion_status=status,
                error_code=reason if failed else None,
                error_message=message if failed else None,
                status=status,
                ingestion_job_id=job.job_id if job else None,
                ingestion_job_status=job.status if job else None,
                knowledge_base_document_status=kb_status,
                started_by_this_request=started,
                attached_to_running_job=attached,
                reason=reason,
                message=message,
                failure_reasons=failure[:5],
                statistics=job.statistics or None if job else None,
                started_at=job.started_at if job else None,
                updated_at=(job.updated_at if job else None) or (kb.updated_at if kb else None),
                poll_after_seconds=poll,
            )

        in_progress = ProcessingStatus.INGESTION_IN_PROGRESS
        failed = ProcessingStatus.FAILED

        # 1. The only way to be complete: the Knowledge Base lists this document as INDEXED.
        if kb_status == DOCUMENT_INDEXED:
            return respond(ProcessingStatus.INGESTION_COMPLETED, "The Knowledge Base has indexed this document. It can now be searched.")

        # 2. A job that can include the document.
        if job is not None:
            started_at = job.started_at or now
            if job.active:
                if now - started_at > timeout:
                    return respond(
                        failed,
                        f"The ingestion job has been running for more than {timeout.seconds // 60} minutes. AWS may still finish it: check again later, or start ingestion again once it has ended.",
                        reason="ingestion_timeout",
                    )
                return respond(in_progress, "The Knowledge Base is ingesting the documents.", poll=POLL_AFTER_SECONDS)
            if job.status == "COMPLETE":
                if kb_status in DOCUMENT_FAILED_STATUSES:
                    return respond(failed, f"The ingestion job finished, but the Knowledge Base could not index this document (status {kb_status}).", reason="document_failed")
                waited = now - (job.updated_at or started_at)
                if kb_status in DOCUMENT_WORKING_STATUSES:
                    if now - started_at > timeout:
                        return respond(failed, "The Knowledge Base is still processing this document after the time limit. Check again later.", reason="ingestion_timeout")
                    return respond(in_progress, "The ingestion job is complete. The Knowledge Base is still indexing this document.", reason="waiting_for_index", poll=POLL_AFTER_SECONDS)
                if waited < grace:
                    return respond(in_progress, "The ingestion job is complete. Waiting for the Knowledge Base to list this document as indexed.", reason="waiting_for_index", poll=POLL_AFTER_SECONDS)
                listed = kb_status or "not listed"
                return respond(
                    failed,
                    f"The ingestion job finished, but the Knowledge Base does not show this document as indexed (it is {listed}). Start ingestion again.",
                    reason="document_not_indexed",
                )
            if job.status == "FAILED":
                return respond(failed, "The ingestion job failed.", reason="ingestion_failed")
            return respond(failed, "The ingestion job was stopped before it finished. Start ingestion again.", reason="ingestion_stopped")

        # 3. No job to follow: what the Knowledge Base says about the document decides.
        if kb_status in DOCUMENT_FAILED_STATUSES:
            return respond(failed, f"The Knowledge Base could not index this document (status {kb_status}).", reason="document_failed")
        if kb_status in DOCUMENT_WORKING_STATUSES:
            reference = kb.updated_at if kb and kb.updated_at else now
            if now - reference > timeout:
                return respond(failed, "The Knowledge Base has been processing this document for too long. Check again later.", reason="ingestion_timeout")
            return respond(in_progress, "The Knowledge Base is processing this document.", poll=POLL_AFTER_SECONDS)
        if busy is not None:
            return respond(
                ProcessingStatus.UPLOADED,
                "Another ingestion job, started before this upload, is running and will not include this document. Start ingestion when it has finished.",
                reason="ingestion_busy",
            )
        return respond(ProcessingStatus.UPLOADED, "This document is stored in S3 and has not been ingested yet. Start ingestion to make it searchable.")
