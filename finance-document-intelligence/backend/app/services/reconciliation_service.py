"""Documents deleted straight from S3 (outside the application): find them, and run the same Knowledge Base and Context steps.

Why a reconciliation and not only an event: the application cannot see an S3 deletion made in the console, by a script or by a
lifecycle rule. Three ways to learn about it were considered.

1. Event-driven: S3 -> EventBridge (``Object Deleted``) -> a call to ``POST /api/documents/reconciliation/run``. Immediate, but it
   needs an EventBridge rule, a target and a way to reach a local backend, all AWS changes that were not approved. The route below is
   the target such a rule would call.
2. Scheduled: EventBridge Scheduler or a cron job calling the same route. Also needs AWS-side setup, or only a local scheduler.
3. Reconciliation on demand (built): compare S3, the Knowledge Base listing and the AWS Context history, report the differences,
   and run the steps for the documents that need them. It is idempotent and read-only until ``run`` is called, so it is safe to
   call from the Documents page, from a scheduler or from an event target.

The scan reads only. ``run`` is the only part that writes, and only through ``DeletionService.reconcile`` (an ingestion job and
the read-only Context check), so it needs DOCUMENT_DELETION_ENABLED. It never deletes in S3.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.aws.knowledge_base_ingestion import KnowledgeBaseIngestion
from app.aws.s3_service import S3Service
from app.config import Settings
from app.schemas.cleanup import ReconciliationFinding, ReconciliationReport, ReconciliationRun
from app.schemas.deletion import ACTIVE_STATUSES
from app.services.deletion_service import DeletionService
from app.services.deletion_store import DeletionStore
from app.services.graph_cleanup import GraphCleanupService
from app.services.graph_ledger import DOCUMENT_PREFIX, document_key
from app.utils.exceptions import AppError, DeletionDisabled

REMOVED = "NOT_FOUND"
MAX_STARTED_PER_RUN = 5


class ReconciliationService:
    def __init__(
        self, *, s3: S3Service, knowledge_base: KnowledgeBaseIngestion, cleanup: GraphCleanupService, deletion: DeletionService,
        store: DeletionStore, settings: Settings,
    ) -> None:
        self._s3 = s3
        self._kb = knowledge_base
        self._cleanup = cleanup
        self._deletion = deletion
        self._store = store
        self._settings = settings

    def scan(self) -> ReconciliationReport:
        """Compare S3 with the Knowledge Base and the Context history. Reads only."""
        s = self._settings
        pdfs, truncated = self._s3.list_pdfs()
        s3_keys = {obj.key for obj in pdfs}
        kb = self._kb.list_documents()
        plan, ledger = self._cleanup.compute()
        context_keys = {document_key(d, s.s3_bucket_name) for d in ledger.nodes if d.startswith(DOCUMENT_PREFIX)} - {None}
        warnings = ["The S3 listing was cut short; documents may be missing from this report."] if truncated else []
        findings: list[ReconciliationFinding] = []
        for key in sorted((set(kb) | context_keys) - s3_keys):  # in the KB or the graph, but not in S3
            kb_status = kb.get(key)
            kb_stale = kb_status is not None and kb_status != REMOVED
            context_stale = key in context_keys
            if not (kb_stale or context_stale):
                continue
            previous = self._store.latest_for_key(key)
            in_progress = previous is not None and previous.status in ACTIVE_STATUSES
            findings.append(
                ReconciliationFinding(
                    key=key, name=key.rsplit("/", 1)[-1], s3="missing", knowledge_base=kb_status or "not_listed",
                    context="document_node_present" if context_stale else "document_node_absent",
                    operation_id=previous.operation_id if previous else None,
                    action="in_progress" if in_progress else ("sync_knowledge_base" if kb_stale else "check_context"),
                )
            )
        return ReconciliationReport(
            checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), s3_documents=len(s3_keys), findings=findings,
            orphan_entities=len(plan.to_delete), warnings=warnings, deletion_enabled=s.document_deletion_enabled,
        )

    def run(self) -> ReconciliationRun:
        """Start the Knowledge Base and Context steps for every document found deleted outside the application."""
        if not self._settings.document_deletion_enabled:
            raise DeletionDisabled("Document deletion is switched off, so nothing was started.", details={"setting": "DOCUMENT_DELETION_ENABLED"})
        report = self.scan()
        result = ReconciliationRun()
        for finding in report.findings:
            if finding.action == "in_progress" or len(result.started) >= MAX_STARTED_PER_RUN:
                result.skipped.append(finding.key)
                continue
            try:
                result.started.append(self._deletion.reconcile(finding.key, knowledge_base_done=finding.action == "check_context").operation_id)
            except AppError:
                result.skipped.append(finding.key)
        return result
