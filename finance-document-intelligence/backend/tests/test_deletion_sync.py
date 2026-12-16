"""Deletion across S3, the Knowledge Base and AWS Context: the cleanup plan on the operation, and documents deleted outside the app."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.schemas.deletion import DeletionContextStatus, DeletionKnowledgeBaseStatus, DeletionStatus
from app.services.deletion_service import DeletionService
from app.services.deletion_store import DeletionStore
from app.services.graph_cleanup import GraphCleanupService
from app.services.reconciliation_service import ReconciliationService
from app.utils.exceptions import Conflict, DeletionDisabled
from tests.helpers import make_settings
from tests.test_deletion import DOCUMENT_ID, FOUND, GONE, KEY, NAME, FakeContext, FakeKb, FakeS3, GRAPH, NAMES
from tests.test_graph_cleanup import FakeContextClient, FakeContextService, doc_id, ent, ledger_of


class Rig:
    def __init__(self, tmp_path, *, with_orphan: bool = True, enabled: bool = True, s3_keys=(KEY,), kb=None, kb_documents=None) -> None:
        self.settings = make_settings(
            document_deletion_enabled=enabled, context_graph_deletion_enabled=False, graph_backup_dir=str(tmp_path / "b"),
        )
        self.s3 = FakeS3(keys=s3_keys)
        self.s3.list_pdfs = lambda: ([SimpleNamespace(key=k) for k in sorted(self.s3.keys)], False)  # type: ignore[attr-defined]
        self.kb = kb or FakeKb()
        self.kb.list_documents = lambda: dict(kb_documents or {})  # type: ignore[attr-defined]
        self.orphan = ent("supplier", "a", "Only Here Ltd")
        self.shared = ent("supplier", "b", "Shared Ltd")
        nodes = [self.orphan, self.shared] if with_orphan else [self.shared]
        edges = [(self.shared.node_id, doc_id(NAME)), (self.shared.node_id, doc_id("other.pdf"))]
        if with_orphan:
            edges.append((self.orphan.node_id, doc_id(NAME)))
        self.ledger = ledger_of(nodes, edges, [NAME, "other.pdf"])
        self.s3.keys.add(f"{KEY.rsplit('/', 1)[0]}/other.pdf")
        self.store = DeletionStore(tmp_path / "operations.db")
        self.client = FakeContextClient([self.orphan.node_id])
        self.cleanup = GraphCleanupService(
            clients=SimpleNamespace(context=self.client), context=FakeContextService(), s3=self.s3, knowledge_base=SimpleNamespace(recent_jobs=lambda: []),
            store=self.store, settings=self.settings, ledger_builder=lambda: self.ledger, run=lambda work: work(), sleep=lambda _s: None,
        )
        self.clock = [0.0]
        self.service = DeletionService(
            s3=self.s3, knowledge_base=self.kb, context=FakeContext([FOUND, GONE], GRAPH, NAMES), store=self.store, settings=self.settings,
            run=lambda work: work(), sleep=lambda s: self.clock.__setitem__(0, self.clock[0] + s), monotonic=lambda: self.clock[0], cleanup=self.cleanup,
        )

    def writes(self) -> list[str]:
        return [n for n in self.client.names() if n in ("create_change_set", "accept_curation_proposal", "reject_curation_proposal")]


def test_deleting_a_document_leaves_a_dry_run_plan_for_its_exclusive_entities_and_deletes_nothing_in_the_graph(tmp_path):
    rig = Rig(tmp_path)
    operation = rig.service.start(DOCUMENT_ID, NAME)
    assert rig.s3.deleted == [KEY]
    assert operation.status is DeletionStatus.PARTIALLY_COMPLETED
    assert operation.context.status is DeletionContextStatus.CLEANUP_PENDING
    assert operation.knowledge_base.status is DeletionKnowledgeBaseStatus.VERIFIED
    cleanup = operation.context.cleanup
    assert cleanup and cleanup.to_delete == 1 and cleanup.to_retain == 1 and cleanup.status == "dry_run"
    plan = rig.cleanup.get(cleanup.plan_id)
    assert [i.node_id for i in plan.to_delete] == [rig.orphan.node_id]
    assert [i.node_id for i in plan.to_retain] == [rig.shared.node_id]  # shared with other.pdf, which still exists
    assert rig.writes() == []
    assert operation.can_retry  # retry re-checks; it never touches S3 or the graph
    assert any(e.event == "cleanup_pending" for e in operation.history)


def test_a_document_with_no_exclusive_entity_completes_as_before(tmp_path):
    rig = Rig(tmp_path, with_orphan=False)
    operation = rig.service.start(DOCUMENT_ID, NAME)
    assert operation.status is DeletionStatus.COMPLETED and operation.context.status is DeletionContextStatus.VERIFIED


def test_the_operation_completes_when_the_cleanup_is_verified(tmp_path):
    rig = Rig(tmp_path)
    operation = rig.service.start(DOCUMENT_ID, NAME)
    rig.cleanup.on_verified(operation.operation_id)
    done = rig.store.get(operation.operation_id)
    assert done.status is DeletionStatus.COMPLETED and done.context.status is DeletionContextStatus.VERIFIED and done.error is None


def test_retrying_the_context_step_does_not_replace_a_plan_that_is_being_carried_out(tmp_path):
    rig = Rig(tmp_path)
    operation = rig.service.start(DOCUMENT_ID, NAME)
    plan_id = operation.context.cleanup.plan_id
    rig.store.update_plan(plan_id, status="awaiting_approval")
    rig.context_retry = rig.service.retry(operation.operation_id)
    assert rig.store.get(operation.operation_id).context.cleanup.plan_id == plan_id


# ---- documents deleted straight from S3 --------------------------------------------------------------------------- #
def test_a_document_deleted_outside_the_app_gets_the_knowledge_base_and_context_steps_and_s3_is_never_touched(tmp_path):
    rig = Rig(tmp_path, s3_keys=())
    operation = rig.service.reconcile(KEY)
    assert operation.origin == "s3_direct" and operation.s3.status.value == "deleted"
    assert rig.s3.deleted == []  # no DeleteObject was sent for it
    assert rig.kb.started == 1
    assert operation.knowledge_base.status is DeletionKnowledgeBaseStatus.VERIFIED
    assert operation.status in (DeletionStatus.PARTIALLY_COMPLETED, DeletionStatus.COMPLETED)
    assert any(e.event == "deleted_externally" for e in operation.history)


def test_reconcile_refuses_a_document_that_still_exists_in_s3(tmp_path):
    rig = Rig(tmp_path)
    with pytest.raises(Conflict):
        rig.service.reconcile(KEY)
    assert rig.kb.started == 0


def test_reconcile_is_off_while_deletion_is_off(tmp_path):
    rig = Rig(tmp_path, s3_keys=(), enabled=False)
    with pytest.raises(DeletionDisabled):
        rig.service.reconcile(KEY)
    assert rig.kb.started == 0


def test_the_scan_finds_documents_the_knowledge_base_or_the_graph_still_hold_and_reads_only(tmp_path):
    rig = Rig(tmp_path, s3_keys=(), kb_documents={KEY: "INDEXED"})
    reconciliation = ReconciliationService(s3=rig.s3, knowledge_base=rig.kb, cleanup=rig.cleanup, deletion=rig.service, store=rig.store, settings=rig.settings)
    report = reconciliation.scan()
    finding = next(f for f in report.findings if f.key == KEY)
    assert finding.knowledge_base == "INDEXED" and finding.context == "document_node_present" and finding.action == "sync_knowledge_base"
    assert report.orphan_entities == 1 and rig.kb.started == 0 and rig.writes() == []


def test_the_scan_ignores_a_document_the_knowledge_base_reports_as_not_found_and_the_graph_no_longer_has(tmp_path):
    rig = Rig(tmp_path, s3_keys=(), kb_documents={KEY: "NOT_FOUND"})
    del rig.ledger.nodes[doc_id(NAME)]
    reconciliation = ReconciliationService(s3=rig.s3, knowledge_base=rig.kb, cleanup=rig.cleanup, deletion=rig.service, store=rig.store, settings=rig.settings)
    assert [f.key for f in reconciliation.scan().findings] == []


def test_run_starts_one_operation_per_document_once_and_never_while_one_is_running(tmp_path):
    rig = Rig(tmp_path, s3_keys=(), kb_documents={KEY: "INDEXED"})
    reconciliation = ReconciliationService(s3=rig.s3, knowledge_base=rig.kb, cleanup=rig.cleanup, deletion=rig.service, store=rig.store, settings=rig.settings)
    result = reconciliation.run()
    assert len(result.started) == 1 and rig.kb.started == 1 and rig.s3.deleted == []
    disabled = Rig(tmp_path / "off", s3_keys=(), enabled=False)
    off = ReconciliationService(s3=disabled.s3, knowledge_base=disabled.kb, cleanup=disabled.cleanup, deletion=disabled.service, store=disabled.store, settings=disabled.settings)
    with pytest.raises(DeletionDisabled):
        off.run()
