"""SQLite storage for document deletion operations and their audit trail (``backend/data/operations.db``).

Two tables: ``deletion_operations`` (one row per operation, with the status of each step) and ``deletion_events`` (an
append-only audit trail: every step result, error and retry). Nothing here stores AWS credentials, presigned URLs or document
content: free text is cut to a short length and any presigned link in it is replaced before it is written.

A second operation for the same S3 key cannot start while one is active: the check and the insert happen in one
``BEGIN IMMEDIATE`` transaction, so two requests that arrive together cannot both pass.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import BACKEND_DIR
from app.schemas.cleanup import CLEANUP_ACTIVE, CleanupPlan, CleanupStatus
from app.schemas.deletion import (
    ACTIVE_STATUSES,
    FINAL_STATUSES,
    AuditEvent,
    DeletionContextStatus,
    CleanupInfo,
    ContextStep,
    DeletionOperation,
    DeletionKnowledgeBaseStatus,
    KnowledgeBaseStep,
    OperationError,
    OrphanCandidate,
    DeletionStatus,
    DeletionS3Status,
    S3Step,
)
from app.services.retrieval_common import redact_links
from app.utils.exceptions import Conflict, NotFound

SCHEMA = """
CREATE TABLE IF NOT EXISTS deletion_operations (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    document_name TEXT NOT NULL,
    s3_bucket TEXT NOT NULL,
    s3_key TEXT NOT NULL,
    status TEXT NOT NULL,
    s3_status TEXT NOT NULL,
    s3_deleted_at TEXT,
    kb_status TEXT NOT NULL,
    ingestion_job_id TEXT,
    ingestion_job_status TEXT,
    documents_deleted INTEGER,
    context_status TEXT NOT NULL,
    context_node_id TEXT,
    context_node_found_before INTEGER,
    orphan_json TEXT NOT NULL DEFAULT '[]',
    reconciliation_note TEXT,
    error_step TEXT,
    error_code TEXT,
    error_message TEXT,
    message TEXT NOT NULL DEFAULT '',
    retry_count INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE TABLE IF NOT EXISTS deletion_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id TEXT NOT NULL REFERENCES deletion_operations(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    step TEXT NOT NULL,
    event TEXT NOT NULL,
    status TEXT,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS cleanup_plans (
    id TEXT PRIMARY KEY,
    plan_hash TEXT NOT NULL,
    operation_id TEXT,
    status TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    backup_file TEXT,
    backup_sha256 TEXT,
    change_set_id TEXT,
    proposal_id TEXT,
    revision_id TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cleanup_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL REFERENCES cleanup_plans(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    event TEXT NOT NULL,
    status TEXT,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_deletion_key ON deletion_operations (s3_key, status);
CREATE INDEX IF NOT EXISTS idx_deletion_events ON deletion_events (operation_id, id);
"""

# Columns that ``update`` may change. Anything else is a programming error.
_UPDATABLE = frozenset(
    {
        "status", "s3_status", "s3_deleted_at", "kb_status", "ingestion_job_id", "ingestion_job_status", "documents_deleted",
        "context_status", "context_node_id", "context_node_found_before", "orphan_json", "reconciliation_note", "error_step",
        "error_code", "error_message", "message", "completed_at", "cleanup_plan_id",
    }
)
_PLAN_UPDATABLE = frozenset(
    {"status", "backup_file", "backup_sha256", "change_set_id", "proposal_id", "revision_id", "error_code", "error_message"}
)
# Columns added after the first release: (name, definition). Applied to a database that already exists.
_MIGRATIONS = (
    ("deletion_operations", "origin", "TEXT NOT NULL DEFAULT 'application'"),
    ("deletion_operations", "cleanup_plan_id", "TEXT"),
)
MAX_TEXT = 400
HISTORY_LIMIT = 100


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_operation_id() -> str:
    return uuid.uuid4().hex


def clean_text(value: object, limit: int = MAX_TEXT) -> str | None:
    """Short, single-line text without presigned links, for the audit trail and error fields."""
    if value is None:
        return None
    text = " ".join(str(redact_links(str(value)) or "").split())
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def resolve_path(configured: str) -> Path:
    path = Path(configured)
    return path if path.is_absolute() else BACKEND_DIR / path


class DeletionStore:
    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._ready = False

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if not self._ready:
            self._path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._path, timeout=15)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            if not self._ready:
                connection.executescript(SCHEMA)
                for table, column, definition in _MIGRATIONS:
                    if column not in {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                self._ready = True
            with connection:
                yield connection

    # ------------------------------------------------------------------ #
    def create(self, *, document_id: str, document_name: str, s3_bucket: str, s3_key: str, context_node_id: str | None = None) -> str:
        """Record a new operation, or raise ``Conflict`` when one for the same key is still active."""
        operation_id = new_operation_id()
        now = _now()
        marks = ",".join("?" for _ in ACTIVE_STATUSES)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            running = db.execute(
                f"SELECT id FROM deletion_operations WHERE s3_key = ? AND status IN ({marks}) LIMIT 1",
                (s3_key, *[s.value for s in ACTIVE_STATUSES]),
            ).fetchone()
            if running is not None:
                raise Conflict(
                    "A deletion of this document is already in progress.",
                    details={"reason": "deletion_in_progress", "operation_id": running["id"]},
                )
            db.execute(
                "INSERT INTO deletion_operations (id, document_id, document_name, s3_bucket, s3_key, status, s3_status, kb_status, "
                "context_status, context_node_id, message, started_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    operation_id, document_id, clean_text(document_name, 255), s3_bucket, s3_key, DeletionStatus.PENDING.value,
                    DeletionS3Status.PENDING.value, DeletionKnowledgeBaseStatus.NOT_STARTED.value, DeletionContextStatus.NOT_STARTED.value, context_node_id,
                    "The deletion is queued.", now, now,
                ),
            )
            self._event(db, operation_id, "operation", "created", DeletionStatus.PENDING.value, None)
        return operation_id

    def create_external(self, *, document_id: str, document_name: str, s3_bucket: str, s3_key: str) -> str:
        """Record an operation for a document that was deleted from S3 outside the application. S3 is recorded as deleted (by
        someone else); the operation then runs the Knowledge Base and Context steps. Raises ``Conflict`` while one is active."""
        operation_id = self.create(document_id=document_id, document_name=document_name, s3_bucket=s3_bucket, s3_key=s3_key)
        now = _now()
        with self._connect() as db:
            db.execute(
                "UPDATE deletion_operations SET origin = 's3_direct', status = ?, s3_status = ?, s3_deleted_at = ?, message = ?, updated_at = ? WHERE id = ?",
                (DeletionStatus.S3_DELETED.value, DeletionS3Status.DELETED.value, now, "The document was deleted from S3 outside the application. Syncing the Knowledge Base.", now, operation_id),
            )
            self._event(db, operation_id, "s3", "deleted_externally", DeletionS3Status.DELETED.value, "The object is not in S3; it was not deleted by this application.")
        return operation_id

    def latest_for_key(self, s3_key: str) -> DeletionOperation | None:
        with self._connect() as db:
            row = db.execute("SELECT id FROM deletion_operations WHERE s3_key = ? ORDER BY started_at DESC LIMIT 1", (s3_key,)).fetchone()
        return self.get(row["id"]) if row else None

    # ---- graph cleanup plans (same database, same audit trail) ------------------------------------------------ #
    def save_plan(self, plan: CleanupPlan) -> None:
        body = plan.model_dump(mode="json", exclude={"history"})
        with self._connect() as db:
            db.execute(
                "INSERT INTO cleanup_plans (id, plan_hash, operation_id, status, plan_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (plan.plan_id, plan.plan_hash, plan.operation_id, plan.status.value, json.dumps(body), plan.created_at, plan.updated_at),
            )
        if plan.operation_id:
            self.update(plan.operation_id, cleanup_plan_id=plan.plan_id)

    def get_plan(self, plan_id: str) -> CleanupPlan:
        with self._connect() as db:
            row = db.execute("SELECT * FROM cleanup_plans WHERE id = ?", (plan_id,)).fetchone()
            if row is None:
                raise NotFound("Cleanup plan not found.", details={"plan_id": plan_id})
            events = db.execute("SELECT at, event, status, detail FROM cleanup_events WHERE plan_id = ? ORDER BY id DESC LIMIT ?", (plan_id, HISTORY_LIMIT)).fetchall()
        return self._plan_model(row, [dict(event) for event in reversed(events)])

    def latest_plan(self, agent_context_id: str | None = None) -> CleanupPlan | None:
        """The newest plan, or the newest one made for ``agent_context_id`` (a plan of a deleted context is not shown)."""
        with self._connect() as db:
            rows = db.execute("SELECT id FROM cleanup_plans ORDER BY created_at DESC LIMIT 50").fetchall()
        for row in rows:
            plan = self.get_plan(row["id"])
            if agent_context_id is None or plan.agent_context_id == agent_context_id:
                return plan
        return None

    @staticmethod
    def _plan_model(row: sqlite3.Row, history: list[dict[str, Any]]) -> CleanupPlan:
        plan = CleanupPlan(**json.loads(row["plan_json"]))
        plan.status = CleanupStatus(row["status"])
        plan.updated_at = row["updated_at"]
        plan.backup_file, plan.backup_sha256 = row["backup_file"], row["backup_sha256"]
        plan.change_set_id, plan.proposal_id = row["change_set_id"], row["proposal_id"]
        plan.error_code, plan.error_message = row["error_code"], row["error_message"]
        plan.history = history
        return plan

    def plan_revision(self, plan_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT revision_id FROM cleanup_plans WHERE id = ?", (plan_id,)).fetchone()
        return (row["revision_id"] or None) if row else None

    def update_plan(self, plan_id: str, **fields: Any) -> None:
        unknown = set(fields) - _PLAN_UPDATABLE
        if unknown:
            raise ValueError(f"cannot update {sorted(unknown)}")
        for name in ("error_message",):
            if name in fields:
                fields[name] = clean_text(fields[name])
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._connect() as db:
            db.execute(f"UPDATE cleanup_plans SET {assignments}, updated_at = ? WHERE id = ?", (*fields.values(), _now(), plan_id))

    def claim_plan(self, plan_id: str, expected: CleanupStatus, new: CleanupStatus) -> bool:
        """Atomically move a plan from ``expected`` to ``new``. For BACKED_UP also refuses while another plan is in flight."""
        active = [s.value for s in CLEANUP_ACTIVE]
        marks = ",".join("?" for _ in active)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if new is CleanupStatus.BACKED_UP and db.execute(f"SELECT 1 FROM cleanup_plans WHERE status IN ({marks}) AND id != ? LIMIT 1", (*active, plan_id)).fetchone():
                return False
            cursor = db.execute("UPDATE cleanup_plans SET status = ?, updated_at = ? WHERE id = ? AND status = ?", (new.value, _now(), plan_id, expected.value))
            return cursor.rowcount == 1

    def add_plan_event(self, plan_id: str, event: str, status: str | None, detail: object) -> None:
        """One audit entry for the plan; mirrored into the deletion operation's trail when the plan belongs to one."""
        with self._connect() as db:
            db.execute("INSERT INTO cleanup_events (plan_id, at, event, status, detail) VALUES (?, ?, ?, ?, ?)", (plan_id, _now(), event, status, clean_text(detail, 600)))
            row = db.execute("SELECT operation_id FROM cleanup_plans WHERE id = ?", (plan_id,)).fetchone()
            if row and row["operation_id"]:
                self._event(db, row["operation_id"], "context_cleanup", event, status, detail)

    def update(self, operation_id: str, **fields: Any) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"cannot update {sorted(unknown)}")
        for name in ("error_message", "message", "reconciliation_note"):
            if name in fields:
                fields[name] = clean_text(fields[name])
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._connect() as db:
            db.execute(f"UPDATE deletion_operations SET {assignments}, updated_at = ? WHERE id = ?", (*fields.values(), _now(), operation_id))

    def add_event(self, operation_id: str, step: str, event: str, status: str | None = None, detail: object = None) -> None:
        with self._connect() as db:
            self._event(db, operation_id, step, event, status, detail)

    @staticmethod
    def _event(db: sqlite3.Connection, operation_id: str, step: str, event: str, status: str | None, detail: object) -> None:
        db.execute(
            "INSERT INTO deletion_events (operation_id, at, step, event, status, detail) VALUES (?, ?, ?, ?, ?, ?)",
            (operation_id, _now(), step, event, status, clean_text(detail, 600)),
        )

    def claim_retry(self, operation_id: str, *, step: str, status: DeletionStatus) -> bool:
        """Atomically turn a finished, retryable operation back into a running one. False when it is not eligible.

        Eligible: the operation is partially completed or failed AND S3 is recorded as deleted. A retry never touches S3.
        """
        finals = [s.value for s in FINAL_STATUSES - {DeletionStatus.COMPLETED}]
        marks = ",".join("?" for _ in finals)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                f"UPDATE deletion_operations SET status = ?, retry_count = retry_count + 1, completed_at = NULL, error_step = NULL, "
                f"error_code = NULL, error_message = NULL, updated_at = ? WHERE id = ? AND s3_status = ? AND status IN ({marks})",
                (status.value, _now(), operation_id, DeletionS3Status.DELETED.value, *finals),
            )
            if cursor.rowcount != 1:
                return False
            self._event(db, operation_id, step, "retry", status.value, "Retry requested. S3 is not touched again.")
            return True

    # ------------------------------------------------------------------ #
    def get(self, operation_id: str) -> DeletionOperation:
        with self._connect() as db:
            row = db.execute("SELECT * FROM deletion_operations WHERE id = ?", (operation_id,)).fetchone()
            if row is None:
                raise NotFound("Deletion operation not found.", details={"operation_id": operation_id})
            events = db.execute(
                "SELECT at, step, event, status, detail FROM deletion_events WHERE operation_id = ? ORDER BY id DESC LIMIT ?",
                (operation_id, HISTORY_LIMIT),
            ).fetchall()
            plan_row = (
                db.execute("SELECT id, plan_hash, status, plan_json FROM cleanup_plans WHERE id = ?", (row["cleanup_plan_id"],)).fetchone()
                if row["cleanup_plan_id"]
                else None
            )
        return self._model(row, [AuditEvent(**dict(event)) for event in reversed(events)], self._cleanup_info(plan_row))

    @staticmethod
    def _cleanup_info(row: sqlite3.Row | None) -> CleanupInfo | None:
        if row is None:
            return None
        body = json.loads(row["plan_json"])
        return CleanupInfo(
            plan_id=row["id"], plan_hash=row["plan_hash"], status=row["status"], to_delete=len(body.get("to_delete", [])),
            to_retain=len(body.get("to_retain", [])), blockers=list(body.get("blockers", [])),
        )

    @staticmethod
    def _model(row: sqlite3.Row, history: list[AuditEvent], cleanup: CleanupInfo | None = None) -> DeletionOperation:
        status = DeletionStatus(row["status"])
        s3_status, kb_status, context_status = DeletionS3Status(row["s3_status"]), DeletionKnowledgeBaseStatus(row["kb_status"]), DeletionContextStatus(row["context_status"])
        retry_step = None
        if status in (DeletionStatus.PARTIALLY_COMPLETED, DeletionStatus.FAILED) and s3_status is DeletionS3Status.DELETED:
            if kb_status is not DeletionKnowledgeBaseStatus.VERIFIED:
                retry_step = "knowledge_base"
            elif context_status is not DeletionContextStatus.VERIFIED:
                retry_step = "context"
        return DeletionOperation(
            operation_id=row["id"],
            document_id=row["document_id"],
            document_name=row["document_name"],
            s3_bucket=row["s3_bucket"],
            s3_key=row["s3_key"],
            origin=row["origin"],
            status=status,
            s3=S3Step(status=s3_status, bucket=row["s3_bucket"], key=row["s3_key"], deleted_at=row["s3_deleted_at"]),
            knowledge_base=KnowledgeBaseStep(
                status=kb_status, ingestion_job_id=row["ingestion_job_id"], ingestion_job_status=row["ingestion_job_status"],
                documents_deleted=row["documents_deleted"],
            ),
            context=ContextStep(
                status=context_status,
                document_node_id=row["context_node_id"],
                node_found_before=None if row["context_node_found_before"] is None else bool(row["context_node_found_before"]),
                orphan_candidates=[OrphanCandidate(**item) for item in json.loads(row["orphan_json"])],
                reconciliation_note=row["reconciliation_note"],
                cleanup=cleanup,
            ),
            error=OperationError(step=row["error_step"], code=row["error_code"] or "error", message=row["error_message"] or "")
            if row["error_step"]
            else None,
            message=row["message"],
            retry_count=row["retry_count"],
            can_retry=retry_step is not None,
            retry_step=retry_step,
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            history=history,
        )

    def active_ids(self) -> list[str]:
        marks = ",".join("?" for _ in ACTIVE_STATUSES)
        with self._connect() as db:
            rows = db.execute(f"SELECT id FROM deletion_operations WHERE status IN ({marks})", [s.value for s in ACTIVE_STATUSES]).fetchall()
        return [row["id"] for row in rows]
