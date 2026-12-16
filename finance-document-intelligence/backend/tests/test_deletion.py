"""Document deletion: S3 object, Knowledge Base sync, AWS Context check. No AWS call is made and nothing is really deleted.

The three AWS-facing helpers are replaced by scripted fakes that record every call, so the tests can say exactly what was and
was not done (for example "S3 was deleted once", "no ingestion job was started", "the graph was only read"). The real
S3Service and the SDK guard are exercised separately, against botocore's Stubber and the real client guard.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any

import pytest

from app import dependencies
from app.aws.context_service import ContextNode, ContextService, NodeLookup, TraverseOutcome
from app.aws.knowledge_base_ingestion import IngestionJob, IngestionJobConflict, KbDocument
from app.aws.read_only_guard import ReadOnlyViolation
from app.aws.s3_service import S3Service
from app.config import build_settings
from app.schemas.deletion import DeletionContextStatus, DeletionKnowledgeBaseStatus, DeletionStatus, DeletionS3Status
from app.services import deletion_service
from app.services.deletion_service import DeletionService
from app.services.deletion_store import DeletionStore
from app.utils.exceptions import AwsCredentialsError, AwsServiceUnavailable, AwsThrottled, Conflict, ConfigurationError, DeletionDisabled, NotFound, ValidationFailed
from app.utils.validators import encode_document_id
from tests.helpers import BUCKET, DS_ID, KB_ID, PREFIX, app_with, make_clients, make_settings, stub

KEY = f"{PREFIX}invoices/INV-001_supplier_invoice.pdf"
NAME = "INV-001_supplier_invoice.pdf"
DOCUMENT_ID = encode_document_id(KEY)
NODE_ID = f"document:{KB_ID}%3A{DS_ID}%3As3%3A%2F%2F{BUCKET}%2F{KEY}"
EXPECTED_BEDROCK_DOCUMENT = f"{KB_ID}:{DS_ID}:s3://{BUCKET}/{KEY}"


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #
class FakeS3:
    def __init__(self, keys=(KEY,), *, fail_delete: Exception | None = None, ghost: bool = False, exists_error: Exception | None = None) -> None:
        self.keys = set(keys)
        self.deleted: list[str] = []
        self.fail_delete, self.ghost, self.exists_error = fail_delete, ghost, exists_error

    def head(self, key: str):
        if key not in self.keys:
            raise NotFound("Document not found.")

    def exists(self, key: str) -> bool:
        if self.exists_error and self.deleted:
            raise self.exists_error
        return key in self.keys

    def delete_object(self, key: str) -> None:
        if self.fail_delete:
            raise self.fail_delete
        self.deleted.append(key)
        if not self.ghost:
            self.keys.discard(key)


class FakeKb:
    def __init__(self, *, jobs: list[str] | None = None, listed: list[Any] | None = None, conflicts: int = 0, stats: dict | None = None, reasons=()) -> None:
        self.job_statuses = list(jobs or ["COMPLETE"])  # what GetIngestionJob answers, one entry per call (the last repeats)
        self.listed = list(listed if listed is not None else [None])  # what ListKnowledgeBaseDocuments says about the key (the last repeats)
        self.conflicts = conflicts
        self.stats = stats if stats is not None else {"numberOfDocumentsDeleted": 1}
        self.reasons = tuple(reasons)
        self.started = 0
        self.get_job_calls = 0
        self.running_after_conflict = 2  # RecentJobs shows a running job this many times

    def document_uri(self, key: str) -> str:
        return f"s3://{BUCKET}/{key}"

    def start_job(self) -> IngestionJob:
        if self.conflicts > 0:
            self.conflicts -= 1
            raise IngestionJobConflict()
        self.started += 1
        return IngestionJob(job_id=f"JOB{self.started:07d}", status="STARTING")

    def recent_jobs(self) -> list[IngestionJob]:
        if self.running_after_conflict > 0:
            self.running_after_conflict -= 1
            return [IngestionJob(job_id="OTHERJOB01", status="IN_PROGRESS")]
        return [IngestionJob(job_id="OTHERJOB01", status="COMPLETE")]

    def get_job(self, job_id: str) -> IngestionJob:
        status = self.job_statuses[min(self.get_job_calls, len(self.job_statuses) - 1)]
        self.get_job_calls += 1
        done = status not in ("STARTING", "IN_PROGRESS", "STOPPING")
        return IngestionJob(job_id=job_id, status=status, statistics=self.stats if done else {}, failure_reasons=self.reasons if status == "FAILED" else ())

    def find_document(self, key: str):
        return self.listed.pop(0) if len(self.listed) > 1 else self.listed[0]


def node(node_id: str, name: str, node_type: str = "Supplier") -> ContextNode:
    return ContextNode(id=node_id, properties={"name": name, "nodeType": node_type})


class FakeContext:
    """Only the two read calls the deletion needs exist. Any other attribute (a write such as create_change_set) fails the test."""

    ALLOWED = {"find_node_by_property", "traverse"}

    def __init__(self, lookups: list[Any], graph: dict[str, list[str]], names: dict[str, str] | None = None) -> None:
        self.lookups = list(lookups)
        self.graph = {k: list(v) for k, v in graph.items()}  # node id -> ids of its neighbours
        self.names = names or {}
        self.calls: list[tuple[str, str]] = []

    def __getattr__(self, name: str):
        raise AssertionError(f"the deletion called ContextService.{name}, which is not one of the two read-only calls")

    def find_node_by_property(self, node_type, property_name, expected, query) -> NodeLookup:
        self.calls.append(("find", expected))
        assert property_name == "bedrockDocument" and expected == EXPECTED_BEDROCK_DOCUMENT
        item = self.lookups.pop(0) if len(self.lookups) > 1 else self.lookups[0]
        if isinstance(item, Exception):
            raise item
        return item

    def traverse(self, node_id: str) -> TraverseOutcome:
        self.calls.append(("traverse", node_id))
        if node_id not in self.graph:
            raise AwsServiceUnavailable("node not found", details={"operation": "TraverseAgentContext"})
        return TraverseOutcome(neighbors=[node(n, self.names.get(n, n)) for n in self.graph[node_id]])


FOUND = NodeLookup(found=True, node_id=NODE_ID)
GONE = NodeLookup(found=False, exhaustive=True)
UNSURE = NodeLookup(found=False, exhaustive=False)

# The document is linked to a supplier that only it mentions, and to a supplier that another document mentions too.
GRAPH = {
    NODE_ID: ["supplier-only-here", "supplier-shared"],
    "supplier-only-here": [NODE_ID],
    "supplier-shared": [NODE_ID, "document:other-invoice"],
    "document:other-invoice": ["supplier-shared"],
}
NAMES = {"supplier-only-here": "Only Here Ltd", "supplier-shared": "Shared Supplies Ltd"}


class Rig:
    def __init__(self, tmp_path, *, s3=None, kb=None, context=None, deferred=False, enabled=True, **settings_overrides) -> None:
        self.settings = make_settings(document_deletion_enabled=enabled, **settings_overrides)
        self.s3 = s3 or FakeS3()
        self.kb = kb or FakeKb()
        self.context = context or FakeContext([FOUND, GONE], GRAPH, NAMES)
        self.store = DeletionStore(tmp_path / "operations.db")
        self.clock = [0.0]
        self.queued: list[Any] = []

        def sleep(seconds: float) -> None:
            self.clock[0] += seconds

        self.service = DeletionService(
            s3=self.s3, knowledge_base=self.kb, context=self.context, store=self.store, settings=self.settings,
            run=(self.queued.append if deferred else (lambda work: work())), sleep=sleep, monotonic=lambda: self.clock[0],
        )

    def delete(self, document_id: str = DOCUMENT_ID, name: str = NAME):
        return self.service.start(document_id, name)

    def run_queued(self) -> None:
        while self.queued:
            self.queued.pop(0)()

    def events(self, operation_id: str, step: str | None = None) -> list[tuple[str, str]]:
        return [(e.step, e.event) for e in self.store.get(operation_id).history if step in (None, e.step)]


# --------------------------------------------------------------------------- #
# Switched off by default
# --------------------------------------------------------------------------- #
def test_deletion_is_off_by_default_in_the_settings_and_in_the_example_configuration():
    assert make_settings().document_deletion_enabled is False
    base = {"S3_BUCKET_NAME": BUCKET, "BEDROCK_KNOWLEDGE_BASE_ID": "k", "BEDROCK_DATA_SOURCE_ID": "d", "AWS_CONTEXT_AGENT_CONTEXT_ID": "a", "AWS_CONTEXT_CONNECTION_NAME": "c"}
    assert build_settings(env_file=None, environ=base).document_deletion_enabled is False
    assert build_settings(env_file=None, environ={**base, "DOCUMENT_DELETION_ENABLED": "true"}).document_deletion_enabled is True
    assert build_settings(env_file=None, environ={**base, "DOCUMENT_DELETION_ENABLED": "false"}).document_deletion_enabled is False
    with pytest.raises(ConfigurationError, match="DOCUMENT_DELETION_ENABLED"):
        build_settings(env_file=None, environ={**base, "DOCUMENT_DELETION_ENABLED": "maybe"})
    from pathlib import Path

    example = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
    assert not [line for line in example.splitlines() if line.strip().upper().startswith("DOCUMENT_DELETION_ENABLED") and "true" in line.lower()]


def test_when_disabled_nothing_is_deleted_and_no_operation_is_created(tmp_path):
    rig = Rig(tmp_path, enabled=False)
    assert rig.service.options().enabled is False
    with pytest.raises(DeletionDisabled):
        rig.delete()
    assert rig.s3.deleted == [] and rig.kb.started == 0 and rig.context.calls == []
    assert not (tmp_path / "operations.db").exists() or sqlite3.connect(tmp_path / "operations.db").execute("SELECT COUNT(*) FROM deletion_operations").fetchone()[0] == 0


def test_when_disabled_a_retry_is_refused_too(tmp_path):
    rig = Rig(tmp_path, kb=FakeKb(jobs=["FAILED"]))
    operation = rig.delete()
    assert operation.can_retry
    rig.settings = make_settings(document_deletion_enabled=False)
    rig.service._settings = rig.settings
    with pytest.raises(DeletionDisabled):
        rig.service.retry(operation.operation_id)
    assert rig.kb.started == 1  # no second job


# --------------------------------------------------------------------------- #
# The successful workflow
# --------------------------------------------------------------------------- #
def test_a_successful_deletion_goes_through_all_three_steps_and_is_completed(tmp_path):
    rig = Rig(tmp_path)
    operation = rig.delete()

    assert operation.status is DeletionStatus.COMPLETED
    assert operation.s3.status is DeletionS3Status.DELETED and operation.s3.key == KEY and operation.s3.bucket == BUCKET
    assert operation.knowledge_base.status is DeletionKnowledgeBaseStatus.VERIFIED and operation.knowledge_base.ingestion_job_id == "JOB0000001"
    assert operation.knowledge_base.documents_deleted == 1
    assert operation.context.status is DeletionContextStatus.VERIFIED and operation.context.document_node_id == NODE_ID
    assert operation.error is None and operation.completed_at and not operation.can_retry
    assert rig.s3.deleted == [KEY]  # exactly one object, once
    assert rig.kb.started == 1
    steps = [(s, e) for s, e in rig.events(operation.operation_id) if e in {"deleted", "job_started", "verified"}]
    assert steps == [("s3", "deleted"), ("knowledge_base", "job_started"), ("knowledge_base", "verified"), ("context", "verified")]
    # The order matters: nothing is looked up in the Knowledge Base before S3 has confirmed the deletion.
    names = [e for _, e in rig.events(operation.operation_id)]
    assert names.index("deleted") < names.index("job_started")


def test_the_status_moves_through_the_documented_values_in_order(tmp_path):
    rig = Rig(tmp_path)
    seen: list[str] = []
    original = rig.store.update

    def spy(operation_id, **fields):
        if "status" in fields and (not seen or seen[-1] != fields["status"]):
            seen.append(fields["status"])
        return original(operation_id, **fields)

    rig.store.update = spy
    rig.delete()
    assert seen == ["deleting_from_s3", "s3_deleted", "knowledge_base_syncing", "knowledge_base_updated", "context_updating", "completed"]


def test_completed_needs_all_three_steps_verified(tmp_path):
    for kb, context in [
        (FakeKb(jobs=["FAILED"]), FakeContext([FOUND, GONE], GRAPH, NAMES)),  # Knowledge Base failed
        (FakeKb(), FakeContext([FOUND, FOUND], GRAPH, NAMES)),  # Context pending
        (FakeKb(), FakeContext([FOUND, AwsThrottled("slow")], GRAPH, NAMES)),  # Context could not be checked
    ]:
        operation = Rig(tmp_path / str(id(kb)), kb=kb, context=context).delete()
        assert operation.status is not DeletionStatus.COMPLETED
        assert operation.status is DeletionStatus.PARTIALLY_COMPLETED


# --------------------------------------------------------------------------- #
# Validation before anything is deleted
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "document_id",
    [
        "",  # nothing
        "not base64!",  # not a document id
        encode_document_id("other-prefix/invoices/INV-001.pdf"),  # outside the configured prefix
        encode_document_id(f"{PREFIX}../secrets.pdf"),  # path traversal
        encode_document_id(f"{PREFIX}invoices/"),  # a folder
        encode_document_id(PREFIX),  # the prefix itself
        encode_document_id(f"{PREFIX}invoices/readme.txt"),  # not a PDF
        encode_document_id(f"/{PREFIX}invoices/a.pdf"),  # absolute
        "A" * 3000,  # absurdly long
    ],
)
def test_an_invalid_or_out_of_scope_document_id_deletes_nothing(tmp_path, document_id):
    rig = Rig(tmp_path, s3=FakeS3(keys=(KEY, "other-prefix/invoices/INV-001.pdf", f"{PREFIX}invoices/readme.txt")))
    with pytest.raises(ValidationFailed):
        rig.service.start(document_id, "anything.pdf")
    assert rig.s3.deleted == [] and rig.kb.started == 0 and rig.context.calls == []


def test_a_document_that_does_not_exist_is_a_404_and_deletes_nothing(tmp_path):
    rig = Rig(tmp_path, s3=FakeS3(keys=()))
    with pytest.raises(NotFound):
        rig.delete()
    assert rig.s3.deleted == [] and rig.kb.started == 0


def test_the_typed_name_must_match_exactly(tmp_path):
    rig = Rig(tmp_path)
    for typed in ["inv-001_supplier_invoice.pdf", NAME + " ", "INV-001", ""]:
        with pytest.raises(ValidationFailed):
            rig.delete(name=typed)
    assert rig.s3.deleted == [] and rig.kb.started == 0 and rig.context.calls == []


def test_a_request_cannot_choose_the_bucket_or_the_key(tmp_path):
    rig = Rig(tmp_path)
    client = app_with({dependencies.provide_deletion_service: rig.service})
    for extra in ({"bucket": "another-bucket"}, {"key": "other/x.pdf"}, {"s3_key": KEY}):
        response = client.post(f"/api/documents/{DOCUMENT_ID}/deletions", json={"confirm_name": NAME, **extra})
        assert response.status_code == 422
    assert rig.s3.deleted == []


# --------------------------------------------------------------------------- #
# S3 failures stop everything
# --------------------------------------------------------------------------- #
def test_if_s3_deletion_fails_the_workflow_stops_and_nothing_else_is_touched(tmp_path):
    rig = Rig(tmp_path, s3=FakeS3(fail_delete=AwsServiceUnavailable("S3 is down", details={"operation": "DeleteObject"})))
    operation = rig.delete()

    assert operation.status is DeletionStatus.FAILED and operation.s3.status is DeletionS3Status.FAILED
    assert operation.error.step == "s3" and "S3 is down" in operation.error.message
    assert operation.knowledge_base.status is DeletionKnowledgeBaseStatus.NOT_STARTED and operation.context.status is DeletionContextStatus.NOT_STARTED
    assert rig.kb.started == 0 and not any(call[0] == "find" and call[1] for call in rig.context.calls[1:])
    assert not operation.can_retry
    with pytest.raises(Conflict, match="S3 deletion is not recorded"):
        rig.service.retry(operation.operation_id)
    assert rig.s3.deleted == []  # not even a second attempt


def test_s3_that_says_yes_but_still_has_the_object_is_a_failure(tmp_path):
    rig = Rig(tmp_path, s3=FakeS3(ghost=True))
    operation = rig.delete()
    assert operation.status is DeletionStatus.FAILED and operation.error.code == "s3_object_still_exists"
    assert rig.s3.deleted == [KEY] and rig.kb.started == 0


def test_if_the_result_cannot_be_checked_after_the_delete_nothing_goes_on_and_nothing_is_repeated(tmp_path):
    rig = Rig(tmp_path, s3=FakeS3(exists_error=AwsThrottled("slow")))
    operation = rig.delete()
    assert operation.status is DeletionStatus.FAILED and operation.error.code == "s3_delete_unconfirmed" and not operation.can_retry
    assert rig.s3.deleted == [KEY] and rig.kb.started == 0


# --------------------------------------------------------------------------- #
# Knowledge Base
# --------------------------------------------------------------------------- #
def test_a_failed_ingestion_job_is_a_partial_completion_that_can_be_retried_without_touching_s3(tmp_path):
    kb = FakeKb(jobs=["FAILED"], reasons=("the connector failed",))
    rig = Rig(tmp_path, kb=kb)
    operation = rig.delete()

    assert operation.status is DeletionStatus.PARTIALLY_COMPLETED
    assert operation.s3.status is DeletionS3Status.DELETED and operation.knowledge_base.status is DeletionKnowledgeBaseStatus.FAILED
    assert operation.context.status is DeletionContextStatus.NOT_STARTED
    assert operation.error.step == "knowledge_base" and "the connector failed" in operation.error.message
    assert operation.can_retry and operation.retry_step == "knowledge_base"

    kb.job_statuses, kb.get_job_calls = ["COMPLETE"], 0
    retried = rig.service.retry(operation.operation_id)
    assert retried.status is DeletionStatus.COMPLETED and retried.retry_count == 1
    assert rig.s3.deleted == [KEY]  # S3 was deleted once, not again
    assert kb.started == 2  # a fresh job for the retry
    assert ("knowledge_base", "retry") in rig.events(operation.operation_id)


def test_an_ingestion_job_that_never_finishes_times_out(tmp_path):
    rig = Rig(tmp_path, kb=FakeKb(jobs=["IN_PROGRESS"]), ingestion_timeout_seconds=60)
    operation = rig.delete()
    assert operation.status is DeletionStatus.PARTIALLY_COMPLETED and operation.error.code == "ingestion_timeout"
    assert operation.knowledge_base.status is DeletionKnowledgeBaseStatus.FAILED and operation.can_retry


def test_a_document_the_knowledge_base_still_lists_is_not_reported_as_removed(tmp_path):
    still = KbDocument(status="INDEXED")
    rig = Rig(tmp_path, kb=FakeKb(listed=[still]), indexing_grace_seconds=30)
    operation = rig.delete()
    assert operation.status is DeletionStatus.PARTIALLY_COMPLETED and operation.error.code == "document_still_indexed"
    assert operation.context.status is DeletionContextStatus.NOT_STARTED  # the graph is only checked after the Knowledge Base is clean


def test_a_document_that_leaves_the_knowledge_base_a_moment_after_the_job_is_accepted(tmp_path):
    rig = Rig(tmp_path, kb=FakeKb(listed=[KbDocument(status="DELETING"), KbDocument(status="DELETING"), None]), indexing_grace_seconds=120)
    assert rig.delete().status is DeletionStatus.COMPLETED


def test_a_running_ingestion_job_is_waited_for_and_then_a_new_one_is_started(tmp_path):
    kb = FakeKb(conflicts=1)
    rig = Rig(tmp_path, kb=kb)
    operation = rig.delete()
    assert operation.status is DeletionStatus.COMPLETED and kb.started == 1
    assert ("knowledge_base", "waiting_for_running_job") in rig.events(operation.operation_id)


def test_aws_refusing_the_sync_is_recorded_as_a_failed_knowledge_base_step(tmp_path):
    class Refusing(FakeKb):
        def start_job(self):
            raise AwsServiceUnavailable("AccessDenied", details={"operation": "StartIngestionJob"})

    operation = Rig(tmp_path, kb=Refusing()).delete()
    assert operation.status is DeletionStatus.PARTIALLY_COMPLETED and operation.knowledge_base.status is DeletionKnowledgeBaseStatus.FAILED


# --------------------------------------------------------------------------- #
# AWS Context: read only, verified or pending, never a write
# --------------------------------------------------------------------------- #
def test_context_verified_lists_orphan_candidates_and_never_the_shared_entity(tmp_path):
    context = FakeContext([FOUND, GONE], GRAPH, NAMES)
    rig = Rig(tmp_path, context=context)
    # The Document node is gone after the sync, and so is its edge to the shared supplier; the exclusive supplier is now alone.
    original = context.find_node_by_property

    def after_sync(*args):
        result = original(*args)
        if result is GONE:
            context.graph[NODE_ID] = []
            context.graph["supplier-only-here"] = []
            context.graph["supplier-shared"] = ["document:other-invoice"]
        return result

    context.find_node_by_property = after_sync
    operation = rig.delete()

    assert operation.status is DeletionStatus.COMPLETED and operation.context.status is DeletionContextStatus.VERIFIED
    labels = [c.label for c in operation.context.orphan_candidates]
    assert labels == ["Only Here Ltd"]  # reported for review
    assert "Shared Supplies Ltd" not in labels  # still referenced by another document: preserved and not even suggested
    assert operation.context.orphan_candidates[0].node_id == "supplier-only-here"
    assert "none was deleted" in operation.context.reconciliation_note
    assert {call[0] for call in context.calls} <= {"find", "traverse"}  # reads only


def test_a_document_node_that_stays_is_pending_reconciliation_and_never_completed(tmp_path):
    context = FakeContext([FOUND], GRAPH, NAMES)
    rig = Rig(tmp_path, context=context, context_verification_timeout_seconds=60)
    operation = rig.delete()

    assert operation.status is DeletionStatus.PARTIALLY_COMPLETED
    assert operation.context.status is DeletionContextStatus.PENDING_RECONCILIATION
    assert operation.s3.status is DeletionS3Status.DELETED and operation.knowledge_base.status is DeletionKnowledgeBaseStatus.VERIFIED
    assert [c.label for c in operation.context.orphan_candidates] == ["Only Here Ltd"]
    assert "reconciliation" in operation.context.reconciliation_note.lower() and "Nothing was removed" in operation.context.reconciliation_note
    assert operation.can_retry and operation.retry_step == "context"
    assert operation.error.code == "context_pending_reconciliation"
    assert rig.context.calls.count(("find", EXPECTED_BEDROCK_DOCUMENT)) >= 3  # it kept checking until the limit


def test_context_that_cannot_be_checked_is_failed_and_retried_alone(tmp_path):
    context = FakeContext([FOUND, AwsThrottled("slow")], GRAPH, NAMES)
    kb = FakeKb()
    rig = Rig(tmp_path, kb=kb, context=context, context_verification_timeout_seconds=60)
    operation = rig.delete()
    assert operation.status is DeletionStatus.PARTIALLY_COMPLETED and operation.context.status is DeletionContextStatus.FAILED
    assert operation.retry_step == "context"

    context.lookups = [GONE]
    retried = rig.service.retry(operation.operation_id)
    assert retried.status is DeletionStatus.COMPLETED and retried.retry_count == 1
    assert rig.s3.deleted == [KEY] and kb.started == 1  # neither S3 nor the Knowledge Base was repeated


def test_a_pending_reconciliation_can_be_rechecked_later_and_completes_when_the_node_is_gone(tmp_path):
    context = FakeContext([FOUND], GRAPH, NAMES)
    kb = FakeKb()
    rig = Rig(tmp_path, kb=kb, context=context, context_verification_timeout_seconds=60)
    pending = rig.delete()
    assert pending.context.status is DeletionContextStatus.PENDING_RECONCILIATION
    context.lookups = [GONE]
    done = rig.service.retry(pending.operation_id)
    assert done.status is DeletionStatus.COMPLETED and done.context.status is DeletionContextStatus.VERIFIED
    assert kb.started == 1 and rig.s3.deleted == [KEY]


def test_an_inconclusive_search_never_counts_as_the_node_being_gone(tmp_path):
    rig = Rig(tmp_path, context=FakeContext([FOUND, UNSURE], GRAPH, NAMES), context_verification_timeout_seconds=60)
    operation = rig.delete()
    assert operation.status is not DeletionStatus.COMPLETED


def test_the_graph_is_only_read_if_the_snapshot_fails_the_deletion_still_goes_on(tmp_path):
    context = FakeContext([AwsThrottled("slow"), GONE], GRAPH, NAMES)
    rig = Rig(tmp_path, context=context)
    operation = rig.delete()
    assert operation.status is DeletionStatus.COMPLETED and operation.context.node_found_before is None
    assert ("context", "snapshot_failed") in rig.events(operation.operation_id)


def test_a_document_that_was_never_in_the_graph_is_verified_without_candidates(tmp_path):
    rig = Rig(tmp_path, context=FakeContext([GONE], GRAPH, NAMES))
    operation = rig.delete()
    assert operation.status is DeletionStatus.COMPLETED and operation.context.node_found_before is False and operation.context.orphan_candidates == []


def test_the_deletion_has_no_graph_write_it_touches_only_the_two_read_calls(tmp_path):
    rig = Rig(tmp_path, context=FakeContext([FOUND], GRAPH, NAMES), context_verification_timeout_seconds=60)
    rig.delete()  # FakeContext raises AssertionError for any other attribute
    assert not hasattr(deletion_service, "create_change_set")
    source = open(deletion_service.__file__, encoding="utf-8").read()
    assert "create_change_set" not in source and "CreateChangeSet" not in source.replace("no Context write", "")


def test_the_real_context_client_refuses_every_graph_write():
    clients = make_clients()
    for method, params in [
        ("create_change_set", {"agentContextId": "ac-test-context", "operations": []}),
        ("update_change_set", {"agentContextId": "ac-test-context", "changeSetId": "cs-1"}),
        ("accept_curation_proposal", {}),
        ("start_task", {}),
    ]:
        with pytest.raises(ReadOnlyViolation):
            getattr(clients.context, method)(**params)


# --------------------------------------------------------------------------- #
# Retry rules
# --------------------------------------------------------------------------- #
def test_a_completed_operation_has_nothing_to_retry(tmp_path):
    rig = Rig(tmp_path)
    operation = rig.delete()
    with pytest.raises(Conflict, match="no failed step"):
        rig.service.retry(operation.operation_id)


def test_a_running_operation_cannot_be_retried_and_a_second_deletion_of_the_same_document_is_refused(tmp_path):
    rig = Rig(tmp_path, deferred=True)
    first = rig.delete()
    assert first.status is DeletionStatus.PENDING
    with pytest.raises(Conflict) as duplicate:
        rig.delete()
    assert duplicate.value.details["operation_id"] == first.operation_id
    with pytest.raises(Conflict):
        rig.service.retry(first.operation_id)
    assert rig.s3.deleted == []  # nothing ran yet, and the second request deleted nothing
    rig.run_queued()
    assert rig.store.get(first.operation_id).status is DeletionStatus.COMPLETED
    assert rig.s3.deleted == [KEY]


def test_two_requests_at_the_same_moment_create_only_one_operation(tmp_path):
    store = DeletionStore(tmp_path / "operations.db")
    store.create(document_id="seed", document_name="seed.pdf", s3_bucket=BUCKET, s3_key=f"{PREFIX}seed.pdf")  # create the tables first
    results: list[object] = []
    barrier = threading.Barrier(6)

    def attempt() -> None:
        barrier.wait()
        try:
            results.append(store.create(document_id=DOCUMENT_ID, document_name=NAME, s3_bucket=BUCKET, s3_key=KEY))
        except Conflict as exc:
            results.append(exc)

    threads = [threading.Thread(target=attempt) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(isinstance(r, str) for r in results) == 1
    assert sum(isinstance(r, Conflict) for r in results) == 5


def test_two_retries_at_the_same_moment_start_only_one_run(tmp_path):
    kb = FakeKb(jobs=["FAILED"])
    rig = Rig(tmp_path, kb=kb, deferred=False)
    operation = rig.delete()
    kb.job_statuses, kb.get_job_calls = ["COMPLETE"], 0
    rig.queued = []
    rig.service._run = rig.queued.append
    first = rig.service.retry(operation.operation_id)
    with pytest.raises(Conflict):
        rig.service.retry(operation.operation_id)
    assert first.retry_count == 1 and len(rig.queued) == 1


def test_an_operation_interrupted_by_a_restart_is_recorded_and_can_be_retried(tmp_path, monkeypatch):
    rig = Rig(tmp_path)
    operation_id = rig.store.create(document_id=DOCUMENT_ID, document_name=NAME, s3_bucket=BUCKET, s3_key=KEY)
    rig.store.update(operation_id, status="knowledge_base_syncing", s3_status="deleted", kb_status="syncing")
    monkeypatch.setattr(deletion_service, "INTERRUPT_GRACE_SECONDS", 0)
    seen = rig.service.get(operation_id)  # no worker is running for it in this process
    assert seen.status is DeletionStatus.PARTIALLY_COMPLETED and seen.error.code == "interrupted" and seen.retry_step == "knowledge_base"
    assert rig.service.retry(operation_id).status is DeletionStatus.COMPLETED
    assert rig.s3.deleted == []  # the interrupted run had already deleted S3; the retry did not do it again


def test_an_unexpected_error_in_the_worker_is_recorded_not_swallowed(tmp_path):
    class Broken(FakeKb):
        def start_job(self):
            raise RuntimeError("secret internal detail")

    operation = Rig(tmp_path, kb=Broken()).delete()
    assert operation.status is DeletionStatus.PARTIALLY_COMPLETED and operation.error.code == "internal_error"
    assert "secret internal detail" not in operation.model_dump_json()


# --------------------------------------------------------------------------- #
# Audit trail and secrets
# --------------------------------------------------------------------------- #
def test_the_audit_trail_records_every_step_and_the_retry_history(tmp_path):
    kb = FakeKb(jobs=["FAILED"])
    rig = Rig(tmp_path, kb=kb)
    operation = rig.delete()
    kb.job_statuses, kb.get_job_calls = ["COMPLETE"], 0
    rig.service.retry(operation.operation_id)
    final = rig.store.get(operation.operation_id)
    events = [(e.step, e.event) for e in final.history]
    for expected in [("operation", "created"), ("s3", "delete_started"), ("s3", "deleted"), ("knowledge_base", "job_started"), ("knowledge_base", "failed"),
                     ("knowledge_base", "retry"), ("knowledge_base", "verified"), ("context", "verified")]:
        assert expected in events
    assert all(e.at for e in final.history)
    assert final.started_at and final.completed_at and final.document_id == DOCUMENT_ID and final.s3_key == KEY


def test_presigned_links_and_credentials_never_reach_the_database_or_the_response(tmp_path):
    signed = f"https://{BUCKET}.s3.amazonaws.com/{KEY}?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Security-Token=SECRETTOKEN&X-Amz-Signature=abc123"
    rig = Rig(tmp_path, s3=FakeS3(fail_delete=AwsServiceUnavailable(f"failed for {signed}")), )
    operation = rig.delete()
    with sqlite3.connect(tmp_path / "operations.db") as db:
        dump = " ".join(str(v) for table in ("deletion_operations", "deletion_events") for row in db.execute(f"SELECT * FROM {table}") for v in row)
    for text in (dump, operation.model_dump_json()):
        assert "SECRETTOKEN" not in text and "X-Amz-Signature" not in text and "AKIA" not in text
    assert "[temporary link removed]" in operation.error.message


# --------------------------------------------------------------------------- #
# The real S3Service, against botocore's Stubber
# --------------------------------------------------------------------------- #
def test_the_real_s3_delete_sends_one_exact_delete_for_the_configured_bucket_and_key():
    settings = make_settings()
    clients = make_clients(settings)
    stubber = stub(clients.s3)
    stubber.add_response("delete_object", {}, {"Bucket": BUCKET, "Key": KEY})
    S3Service(clients, settings).delete_object(KEY)
    stubber.assert_no_pending_responses()


@pytest.mark.parametrize("key", ["other-prefix/a.pdf", f"{PREFIX}", f"{PREFIX}invoices/", f"{PREFIX}../a.pdf", f"{PREFIX}a.txt", ""])
def test_the_real_s3_service_refuses_keys_outside_scope_before_calling_aws(key):
    settings = make_settings()
    clients = make_clients(settings)
    stubber = stub(clients.s3)  # no response is queued: any call would fail the test
    with pytest.raises(ValidationFailed):
        S3Service(clients, settings).delete_object(key)
    stubber.assert_no_pending_responses()


def test_without_credentials_the_real_delete_stops_at_signing_and_sends_nothing():
    settings = make_settings()
    from app.aws.aws_clients import AwsClients

    with pytest.raises(AwsCredentialsError):  # the SDK stops at signing for lack of credentials; the service reports it plainly
        S3Service(AwsClients(settings), settings).delete_object(KEY)


# --------------------------------------------------------------------------- #
# The HTTP API
# --------------------------------------------------------------------------- #
def test_the_api_start_poll_retry_flow(tmp_path):
    kb = FakeKb(jobs=["FAILED"])
    rig = Rig(tmp_path, kb=kb)
    client = app_with({dependencies.provide_deletion_service: rig.service})

    options = client.get("/api/documents/deletion-options")
    assert options.status_code == 200 and options.json() == {"enabled": True, "s3_bucket": BUCKET, "s3_prefix": PREFIX, "confirmation": "Type the file name to confirm."}

    started = client.post(f"/api/documents/{DOCUMENT_ID}/deletions", json={"confirm_name": NAME})
    assert started.status_code == 202, started.text
    body = started.json()
    assert body["s3"]["key"] == KEY and body["s3"]["bucket"] == BUCKET and body["status"] == "partially_completed"
    assert body["can_retry"] is True and body["retry_step"] == "knowledge_base"

    polled = client.get(f"/api/documents/deletions/{body['operation_id']}")
    assert polled.status_code == 200 and polled.json() == body | {"history": polled.json()["history"]}
    assert polled.headers["cache-control"] == "no-store"

    kb.job_statuses, kb.get_job_calls = ["COMPLETE"], 0
    retried = client.post(f"/api/documents/deletions/{body['operation_id']}/retry")
    assert retried.status_code == 202 and retried.json()["status"] == "completed" and retried.json()["retry_count"] == 1
    assert client.post(f"/api/documents/deletions/{body['operation_id']}/retry").status_code == 409


def test_the_api_refuses_when_disabled_and_validates_its_input(tmp_path):
    rig = Rig(tmp_path, enabled=False)
    client = app_with({dependencies.provide_deletion_service: rig.service})
    assert client.get("/api/documents/deletion-options").json()["enabled"] is False
    disabled = client.post(f"/api/documents/{DOCUMENT_ID}/deletions", json={"confirm_name": NAME})
    assert disabled.status_code == 403 and disabled.json()["error"]["code"] == "deletion_disabled"
    assert client.post("/api/documents/deletions/aaaaaaaa11111111/retry").status_code == 403

    rig = Rig(tmp_path / "on")
    client = app_with({dependencies.provide_deletion_service: rig.service})
    assert client.post(f"/api/documents/{DOCUMENT_ID}/deletions", json={}).status_code == 422
    assert client.post(f"/api/documents/{DOCUMENT_ID}/deletions", json={"confirm_name": "wrong.pdf"}).status_code == 400
    assert client.post("/api/documents/not*valid/deletions", json={"confirm_name": NAME}).status_code == 400
    assert client.get("/api/documents/deletions/bad id").status_code == 422
    assert client.get("/api/documents/deletions/ffffffffffffffff").status_code == 404
    assert rig.s3.deleted == []


def test_the_deletion_routes_do_not_shadow_the_document_routes(tmp_path):
    rig = Rig(tmp_path)
    client = app_with({dependencies.provide_deletion_service: rig.service})
    assert client.get("/api/documents/deletion-options").status_code == 200  # not read as a document id
    assert client.get("/api/documents/deletions/ffffffffffffffff").status_code == 404  # an operation id, not a document
    assert dependencies.provide_deletion_service is not None
    assert ContextService  # the real class is what the application wires in


def _forbidden(operation: str) -> dict:
    return {"Error": {"Code": "403", "Message": "Forbidden"}, "ResponseMetadata": {"HTTPStatusCode": 403}}


def test_the_existence_check_falls_back_to_a_listing_when_head_is_forbidden_for_a_missing_key():
    """With a policy that has no bucket-wide ListBucket, S3 answers HEAD for a missing key with 403. The listing settles it."""
    settings = make_settings()
    clients = make_clients(settings)
    stubber = stub(clients.s3)
    stubber.add_client_error("head_object", service_error_code="403", http_status_code=403, expected_params={"Bucket": BUCKET, "Key": KEY})
    stubber.add_response("list_objects_v2", {"KeyCount": 0}, {"Bucket": BUCKET, "Prefix": KEY, "MaxKeys": 1})
    assert S3Service(clients, settings).exists(KEY) is False

    stubber.add_client_error("head_object", service_error_code="403", http_status_code=403, expected_params={"Bucket": BUCKET, "Key": KEY})
    stubber.add_response("list_objects_v2", {"KeyCount": 1, "Contents": [{"Key": KEY}]}, {"Bucket": BUCKET, "Prefix": KEY, "MaxKeys": 1})
    assert S3Service(clients, settings).exists(KEY) is True

    # a different key that merely starts with the same text is not the object
    stubber.add_client_error("head_object", service_error_code="403", http_status_code=403, expected_params={"Bucket": BUCKET, "Key": KEY})
    stubber.add_response("list_objects_v2", {"KeyCount": 1, "Contents": [{"Key": KEY + ".bak"}]}, {"Bucket": BUCKET, "Prefix": KEY, "MaxKeys": 1})
    assert S3Service(clients, settings).exists(KEY) is False
    stubber.assert_no_pending_responses()


def test_a_not_found_record_in_the_knowledge_base_means_the_document_is_removed(tmp_path):
    """AWS keeps a record with the status NOT_FOUND for an object that is gone from S3. The document can no longer be retrieved,
    so that counts as removed (this is what the real Knowledge Base reported for a deleted test document)."""
    rig = Rig(tmp_path, kb=FakeKb(listed=[KbDocument(status="NOT_FOUND")]))
    operation = rig.delete()
    assert operation.status is DeletionStatus.COMPLETED and operation.knowledge_base.status is DeletionKnowledgeBaseStatus.VERIFIED


def test_other_statuses_still_count_as_indexed_and_are_not_taken_for_removed(tmp_path):
    for status in ["INDEXED", "PARTIALLY_INDEXED", "FAILED", "IGNORED"]:
        rig = Rig(tmp_path / status, kb=FakeKb(listed=[KbDocument(status=status)]), indexing_grace_seconds=30)
        operation = rig.delete()
        assert operation.status is DeletionStatus.PARTIALLY_COMPLETED and operation.error.code == "document_still_indexed", status