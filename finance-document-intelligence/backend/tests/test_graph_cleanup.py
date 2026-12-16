"""Graph cleanup: the dry-run decisions, the guard, the held change set, the approval, the verification and the reconciliation.

No AWS call is made. The change-set history, S3, the Knowledge Base and the Context client are scripted fakes that record every
call, so the tests can say exactly what was and was not sent.
"""

from __future__ import annotations

import json
import urllib.parse
from types import SimpleNamespace
from typing import Any

import boto3
import pytest

from app.aws.aws_clients import AwsClients
from app.aws.context_service import ContextNode, TraverseOutcome
from app.aws.read_only_guard import BUSINESS_NODE_ID, ContextWriteScope, ReadOnlyViolation
from app.schemas.cleanup import CleanupStatus, Decision, ReasonCode
from app.schemas.deletion import DeletionContextStatus, DeletionStatus
from app.services.deletion_store import DeletionStore
from app.services.graph_cleanup import GraphCleanupService, plan_decisions
from app.services.graph_ledger import GraphLedger, LedgerEdge, LedgerNode, document_key
from app.utils.exceptions import Conflict, GraphDeletionDisabled, ValidationFailed
from tests.helpers import BUCKET, DS_ID, KB_ID, PREFIX, make_settings

CONTEXT_ID = "ac-test-context"
EXTRACTED = "CUSTOM::AWS_AMAZON_COM_CONTEXT_INDUCED_OI_TEST::V::"


def doc_id(name: str) -> str:
    return "document:" + urllib.parse.quote(f"{KB_ID}:{DS_ID}:s3://{BUCKET}/{PREFIX}invoices/{name}", safe="")


def key_of(name: str) -> str:
    return f"{PREFIX}invoices/{name}"


def ent(kind: str, digit: str, label: str, generated_by=("DATA_SOURCE_EXTRACTION",), type_name: str | None = None) -> LedgerNode:
    return LedgerNode(
        node_id=f"{kind}:{digit * 16}",
        raw_properties={"name": {"stringValue": label}, "nodeType": {"stringValue": EXTRACTED + (type_name or kind.upper())}},
        generated_by=set(generated_by), first_change_set="cs-1", first_written_at="2026-12-09T17:44:20",
    )


def system_node(node_id: str, node_type: str) -> LedgerNode:
    return LedgerNode(node_id=node_id, raw_properties={"nodeType": {"stringValue": node_type}}, generated_by={"DIRECT_MODIFICATION"})


def ledger_of(nodes: list[LedgerNode], edges: list[tuple[str, str]], documents: list[str] = ()) -> GraphLedger:
    ledger = GraphLedger(change_sets_read=3)
    for node in nodes:
        ledger.nodes[node.node_id] = node
    for name in documents:
        ledger.nodes[doc_id(name)] = LedgerNode(node_id=doc_id(name), raw_properties={"nodeType": {"stringValue": "AWS::BEDROCK_KNOWLEDGE_BASE::DOCUMENT"}}, generated_by={"DATA_SOURCE_EXTRACTION"})
    for source, target in edges:
        ledger.edges[(source, target)] = LedgerEdge(source, target, "AWS::CONTEXT::RELATED_TO")
    return ledger


def decide(ledger: GraphLedger, s3_names: list[str], **kwargs):
    return plan_decisions(ledger, {key_of(n) for n in s3_names}, BUCKET, **kwargs)


def by_id(decisions) -> dict[str, Any]:
    return {item.node_id: item for item in (*decisions.to_delete, *decisions.to_retain)}


# --------------------------------------------------------------------------- #
# The decision
# --------------------------------------------------------------------------- #
def test_an_entity_only_removed_documents_referenced_is_deleted():
    supplier = ent("supplier", "a", "Only Here Ltd")
    ledger = ledger_of([supplier], [(supplier.node_id, doc_id("gone.pdf"))], ["gone.pdf"])
    result = decide(ledger, [])
    assert [i.node_id for i in result.to_delete] == [supplier.node_id]
    item = result.to_delete[0]
    assert item.decision is Decision.DELETE and item.reason_code is ReasonCode.ONLY_REMOVED_DOCUMENTS
    assert item.removed_documents == ["gone.pdf"] and item.provenance.generated_by == ["DATA_SOURCE_EXTRACTION"]


def test_an_entity_still_referenced_by_a_document_that_exists_is_kept():
    shared = ent("supplier", "b", "Shared Ltd")
    ledger = ledger_of([shared], [(shared.node_id, doc_id("gone.pdf")), (shared.node_id, doc_id("alive.pdf"))], ["gone.pdf", "alive.pdf"])
    result = decide(ledger, ["alive.pdf"])
    assert result.to_delete == []
    kept = by_id(result)[shared.node_id]
    assert kept.reason_code is ReasonCode.SHARED_WITH_LIVE_DOCUMENT and kept.live_documents == ["alive.pdf"] and kept.removed_documents == ["gone.pdf"]


def test_a_missing_document_node_alone_never_makes_an_entity_deletable():
    """The entity has no recorded document at all: the history cannot show it belonged to a deleted one."""
    loose = ent("contract", "c", "Loose Contract")
    ledger = ledger_of([loose], [])
    result = decide(ledger, [])
    assert result.to_delete == [] and by_id(result)[loose.node_id].reason_code is ReasonCode.NO_DOCUMENT_REFERENCE


def test_an_entity_of_a_document_that_was_uploaded_again_is_kept():
    supplier = ent("supplier", "d", "Back Again")
    ledger = ledger_of([supplier], [(supplier.node_id, doc_id("same.pdf"))], [])  # the Document node is gone, the file is back in S3
    assert decide(ledger, ["same.pdf"]).to_delete == []


def test_an_entity_that_was_not_written_only_by_the_extraction_is_kept():
    edited = ent("supplier", "e", "Edited", generated_by=("DATA_SOURCE_EXTRACTION", "DIRECT_MODIFICATION"))
    ledger = ledger_of([edited], [(edited.node_id, doc_id("gone.pdf"))], ["gone.pdf"])
    assert by_id(decide(ledger, []))[edited.node_id].reason_code is ReasonCode.NOT_EXTRACTED


def test_an_entity_related_to_a_kept_entity_is_kept_and_a_pair_that_is_wholly_orphaned_goes_together():
    a, b = ent("supplier", "1", "A"), ent("contract", "2", "B")
    kept, live_doc = ent("paymentPolicy", "3", "Kept Policy"), "alive.pdf"
    ledger = ledger_of(
        [a, b, kept],
        [(a.node_id, doc_id("gone.pdf")), (b.node_id, doc_id("gone.pdf")), (a.node_id, b.node_id), (kept.node_id, doc_id(live_doc)), (b.node_id, kept.node_id)],
        ["gone.pdf", live_doc],
    )
    result = decide(ledger, [live_doc])
    assert by_id(result)[b.node_id].reason_code is ReasonCode.LINKED_TO_RETAINED_ENTITY
    assert by_id(result)[a.node_id].reason_code is ReasonCode.LINKED_TO_RETAINED_ENTITY  # linked to b, which is kept: kept in the next round
    assert result.to_delete == []
    pair = ledger_of([a, b], [(a.node_id, doc_id("gone.pdf")), (b.node_id, doc_id("gone.pdf")), (a.node_id, b.node_id)], ["gone.pdf"])
    assert sorted(i.node_id for i in decide(pair, []).to_delete) == sorted([a.node_id, b.node_id])


def test_system_nodes_are_never_candidates():
    api = system_node("https://ontology.context.aws.dev/api:X:UNKNOWN", "AWS::CONTEXT::API")
    instruction = system_node("https://ontology.context.aws.dev/retrievalInstruction:default", "AWS::CONTEXT::RETRIEVAL_INSTRUCTION")
    ledger = ledger_of([api, instruction], [])
    result = decide(ledger, [])
    assert result.to_delete == [] and {i.reason_code for i in result.to_retain} == {ReasonCode.PROTECTED_TYPE} and result.other_system_nodes == 2


def test_the_live_graph_can_veto_a_candidate():
    supplier = ent("supplier", "f", "Surprise")
    ledger = ledger_of([supplier], [(supplier.node_id, doc_id("gone.pdf"))], ["gone.pdf"])
    result = decide(ledger, [], live_check=lambda node_id, explained: (ReasonCode.LIVE_RELATIONSHIP, "unexplained"))
    assert result.to_delete == [] and by_id(result)[supplier.node_id].reason_code is ReasonCode.LIVE_RELATIONSHIP


def test_a_scoped_plan_leaves_entities_of_other_removed_documents_alone():
    mine, other = ent("supplier", "1", "Mine"), ent("supplier", "2", "Other")
    ledger = ledger_of([mine, other], [(mine.node_id, doc_id("mine.pdf")), (other.node_id, doc_id("other.pdf"))], ["mine.pdf", "other.pdf"])
    result = decide(ledger, [], scope_keys={key_of("mine.pdf")})
    assert [i.node_id for i in result.to_delete] == [mine.node_id] and by_id(result)[other.node_id].reason_code is ReasonCode.OUT_OF_SCOPE


def test_a_document_of_another_bucket_counts_as_live():
    supplier = ent("supplier", "9", "Foreign")
    foreign = "document:" + urllib.parse.quote(f"{KB_ID}:{DS_ID}:s3://other-bucket/x.pdf", safe="")
    ledger = ledger_of([supplier], [(supplier.node_id, foreign)])
    assert decide(ledger, []).to_delete == [] and document_key(foreign, BUCKET) is None


# --------------------------------------------------------------------------- #
# The SDK guard
# --------------------------------------------------------------------------- #
GOOD = [{"delete": {"entity": {"nodeId": "supplier:3ecd33af1f94bafb"}}}]
SCOPE = ContextWriteScope(CONTEXT_ID, 3)


def params(operations=GOOD, **extra):
    return {"agentContextId": CONTEXT_ID, "operations": operations, **extra}


def test_the_scope_allows_only_delete_operations_on_business_nodes_of_the_configured_context():
    assert SCOPE.allows("CreateChangeSet", params(clientToken="t" * 20))
    bad_ids = [
        "document:KB%3ADS%3As3%3A%2F%2Fb%2Fk.pdf", "ontology-schema:http://aws.amazon.com/context/induced/oi-1#Supplier", "canonical:abc",
        "https://ontology.context.aws.dev/retrievalInstruction:default", "supplier:xyz", "Supplier:3ecd33af1f94bafb", "supplier:3ecd33af1f94baf",
    ]
    for node_id in bad_ids:
        assert not SCOPE.allows("CreateChangeSet", params([{"delete": {"entity": {"nodeId": node_id}}}])), node_id
    assert BUSINESS_NODE_ID.match("purchaseOrder:f347cf6817453fb9")


@pytest.mark.parametrize(
    "bad",
    [
        {"agentContextId": "ac-other", "operations": GOOD},
        params([{"put": {"entity": {"nodeId": "supplier:3ecd33af1f94bafb"}, "properties": {}}}]),
        params([{"update": {"entity": {"nodeId": "supplier:3ecd33af1f94bafb"}, "properties": {}}}]),
        params([{"delete": {"entity": {"edgeId": {"from": "supplier:3ecd33af1f94bafb", "to": "supplier:3ecd33af1f94bafc"}}}}]),
        params([{"delete": {"entity": {"nodeId": "supplier:3ecd33af1f94bafb"}, "properties": {}}}]),
        params(GOOD + GOOD),  # the same node twice
        params([{"delete": {"entity": {"nodeId": f"supplier:{i:016x}"}}} for i in range(4)]),  # over the limit of 3
        params([]),
        params(accessControlConfig={"accessControlList": []}),
        {"agentContextId": CONTEXT_ID},
    ],
)
def test_the_scope_refuses_anything_else(bad):
    assert not SCOPE.allows("CreateChangeSet", bad)


def test_the_scope_only_lets_proposals_be_decided_in_the_configured_context():
    assert SCOPE.allows("AcceptCurationProposal", {"agentContextId": CONTEXT_ID, "curationProposalId": "cp-1", "revisionId": "r"})
    assert not SCOPE.allows("AcceptCurationProposal", {"agentContextId": "ac-x", "curationProposalId": "cp-1"})
    assert not SCOPE.allows("RejectCurationProposal", {"agentContextId": CONTEXT_ID})
    assert not SCOPE.allows("AcceptCurationProposal", {"agentContextId": CONTEXT_ID, "curationProposalId": "cp-1", "extra": 1})


def _context_client(enabled: bool):
    settings = make_settings(context_graph_deletion_enabled=enabled)
    session = boto3.session.Session(aws_access_key_id="AKIAFAKEFAKEFAKEFAKE", aws_secret_access_key="fake", region_name="us-east-1")
    return AwsClients(settings, session=session).context


@pytest.mark.parametrize("call", ["create_change_set", "accept_curation_proposal", "reject_curation_proposal"])
def test_graph_writes_are_blocked_while_graph_deletion_is_off(call):
    client = _context_client(False)
    arguments = {"create_change_set": {"agentContextId": CONTEXT_ID, "operations": GOOD}}.get(call, {"agentContextId": CONTEXT_ID, "curationProposalId": "cp-1"})
    with pytest.raises(ReadOnlyViolation):
        getattr(client, call)(**arguments)


def test_when_on_the_client_still_refuses_an_ontology_node_before_anything_is_sent():
    client = _context_client(True)
    bad = [{"delete": {"entity": {"nodeId": "ontology-schema:http://aws.amazon.com/context/induced/oi-1#Supplier"}}}]
    with pytest.raises(ReadOnlyViolation):
        client.create_change_set(agentContextId=CONTEXT_ID, operations=bad)


# --------------------------------------------------------------------------- #
# The service: dry run, held change set, approval, verification
# --------------------------------------------------------------------------- #
GONE_DOC, LIVE_DOC = "gone.pdf", "alive.pdf"


class FakeContextClient:
    """The guarded Context client, scripted. Records every call; the tests assert what was and was not sent."""

    def __init__(self, ids: list[str], *, status: str = "PENDING", extra_operation: dict | None = None, policy: bool = True) -> None:
        self.ids, self.status, self.extra, self.policy = ids, status, extra_operation, policy
        self.calls: list[tuple[str, dict]] = []
        self.change_set_status = "PUBLISHED"
        self.on_create = None  # called when a change set is created (AWS applying it at once)

    def _log(self, name: str, **kwargs: Any) -> None:
        self.calls.append((name, kwargs))

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def list_curation_policies(self, **kw):
        self._log("list_curation_policies", **kw)
        return {"items": [{"id": "p-hold", "name": "hold-direct", "status": "ACTIVE", "lastPublishedVersion": "1"}]}

    def get_curation_policy(self, **kw):
        self._log("get_curation_policy", **kw)
        document = 'forbid (principal, action == AWS::Context::Action::"PublishChangeSet", resource) when { resource.generatedBy == AWS::Context::Activity::"DIRECT_MODIFICATION" };'
        return {"policyDocument": document if self.policy else "permit (principal, action, resource);"}

    def create_change_set(self, **kw):
        self._log("create_change_set", **kw)
        if self.on_create:
            self.on_create()
        return {"id": "cs-new", "status": self.status}

    def list_curation_proposals(self, **kw):
        self._log("list_curation_proposals", **kw)
        return {"items": [{"id": "cp-1", "changeSetId": "cs-new", "revisionId": "rev-1"}]}

    def list_change_set_operations(self, **kw):
        self._log("list_change_set_operations", **kw)
        items = [{"delete": {"entity": {"nodeId": i}}} for i in self.ids]
        return {"items": items + ([self.extra] if self.extra else [])}

    def accept_curation_proposal(self, **kw):
        self._log("accept_curation_proposal", **kw)
        return {"status": "APPROVED"}

    def reject_curation_proposal(self, **kw):
        self._log("reject_curation_proposal", **kw)
        return {"status": "REJECTED"}

    def get_change_set(self, **kw):
        self._log("get_change_set", **kw)
        return {"status": self.change_set_status}


class FakeContextService:
    def __init__(self) -> None:
        self.counts = {"AWS::CONTEXT::ONTOLOGY_CLASS": 11, "AWS::CONTEXT::ONTOLOGY_PROPERTY": 99, "AWS::CONTEXT::RETRIEVAL_INSTRUCTION": 1}

    def traverse(self, node_id: str) -> TraverseOutcome:
        return TraverseOutcome()  # an orphan has no neighbour

    def search_nodes_of_type(self, node_type: str, query: str):
        return SimpleNamespace(nodes=[ContextNode(id=f"{node_type}:{i}", properties={}) for i in range(self.counts[node_type])], truncated=False)


class Rig:
    def __init__(self, tmp_path, *, enabled=True, hold=True, status="PENDING", extra_operation=None, policy=True) -> None:
        self.orphan = ent("supplier", "a", "Only Here Ltd")
        self.shared = ent("supplier", "b", "Shared Ltd")
        self.live_nodes = [self.orphan, self.shared]
        self.ledger = ledger_of(
            self.live_nodes,
            [(self.orphan.node_id, doc_id(GONE_DOC)), (self.shared.node_id, doc_id(GONE_DOC)), (self.shared.node_id, doc_id(LIVE_DOC))],
            [GONE_DOC, LIVE_DOC],
        )
        self.settings = make_settings(
            context_graph_deletion_enabled=enabled, context_review_hold_confirmed=hold, graph_backup_dir=str(tmp_path / "backups"),
            operations_db_path=str(tmp_path / "ops.db"),
        )
        self.client = FakeContextClient([self.orphan.node_id], status=status, extra_operation=extra_operation, policy=policy)
        self.context = FakeContextService()
        self.store = DeletionStore(tmp_path / "ops.db")
        self.verified: list[str] = []
        s3 = SimpleNamespace(list_pdfs=lambda: ([SimpleNamespace(key=key_of(LIVE_DOC))], False))
        kb = SimpleNamespace(recent_jobs=lambda: [])
        self.service = GraphCleanupService(
            clients=SimpleNamespace(context=self.client), context=self.context, s3=s3, knowledge_base=kb, store=self.store, settings=self.settings,
            ledger_builder=lambda: self.ledger, run=lambda work: work(), sleep=lambda _s: None,
        )
        self.service.on_verified = self.verified.append

    def writes(self) -> list[str]:
        return [n for n in self.client.names() if n in ("create_change_set", "accept_curation_proposal", "reject_curation_proposal")]


def test_the_dry_run_lists_exactly_what_would_be_deleted_and_kept_and_sends_nothing(tmp_path):
    rig = Rig(tmp_path, enabled=False, hold=False)
    plan = rig.service.dry_run()
    assert [i.node_id for i in plan.to_delete] == [rig.orphan.node_id]
    assert [i.node_id for i in plan.to_retain] == [rig.shared.node_id]
    assert plan.status is CleanupStatus.DRY_RUN and plan.executable is False and plan.blockers == []
    assert plan.preserved.ontology_classes == 11 and plan.preserved.ontology_properties == 99 and plan.preserved.retrieval_instructions == 1
    assert rig.writes() == []  # the dry run only reads: the policies and nothing else go through the Context client
    assert set(rig.client.names()) <= {"list_curation_policies", "get_curation_policy"}
    assert plan.review_hold and plan.review_hold.held  # read from the policy document, not assumed


def test_the_draft_is_refused_while_graph_deletion_is_off(tmp_path):
    rig = Rig(tmp_path, enabled=False)
    plan = rig.service.dry_run()
    with pytest.raises(GraphDeletionDisabled):
        rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert rig.writes() == []


def test_the_draft_is_refused_without_the_review_hold_confirmation(tmp_path):
    rig = Rig(tmp_path, hold=False)
    plan = rig.service.dry_run()
    with pytest.raises(GraphDeletionDisabled):
        rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert rig.writes() == []


def test_the_draft_is_refused_when_no_policy_holds_direct_changes(tmp_path):
    rig = Rig(tmp_path, policy=False)
    plan = rig.service.dry_run()
    with pytest.raises(Conflict) as caught:
        rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert caught.value.details["reason"] == "no_holding_policy" and rig.writes() == []
    assert rig.service.get(plan.plan_id).status is CleanupStatus.DRY_RUN  # nothing was sent: it can be tried again


def test_a_wrong_hash_is_refused_before_anything_happens(tmp_path):
    rig = Rig(tmp_path)
    plan = rig.service.dry_run()
    with pytest.raises(ValidationFailed):
        rig.service.create_draft(plan.plan_id, "0" * 64)
    assert rig.writes() == []


def test_the_backup_is_written_before_the_change_set_is_created_and_the_change_set_only_deletes_the_planned_node(tmp_path):
    rig = Rig(tmp_path)
    plan = rig.service.dry_run()
    done = rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert done.status is CleanupStatus.AWAITING_APPROVAL and done.change_set_id == "cs-new" and done.proposal_id == "cp-1"
    created = [kw for name, kw in rig.client.calls if name == "create_change_set"]
    assert len(created) == 1 and created[0]["operations"] == [{"delete": {"entity": {"nodeId": rig.orphan.node_id}}}]
    assert rig.writes() == ["create_change_set"]  # held: nothing was accepted
    backup = json.loads(open(done.backup_file, encoding="utf-8").read())
    assert [n["node_id"] for n in backup["nodes"]] == [rig.orphan.node_id] and backup["nodes"][0]["properties"]["name"] == {"stringValue": "Only Here Ltd"}
    assert backup["edges"] and done.backup_sha256
    events = [e["event"] for e in done.history]
    assert events.index("backup_written") < events.index("change_set_created") < events.index("awaiting_approval")


def test_a_held_change_set_with_an_extra_operation_is_rejected_not_accepted(tmp_path):
    rig = Rig(tmp_path, extra_operation={"delete": {"entity": {"nodeId": "supplier:bbbbbbbbbbbbbbbb"}}})
    plan = rig.service.dry_run()
    done = rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert done.status is CleanupStatus.REJECTED and done.error_code == "operations_differ"
    assert rig.writes() == ["create_change_set", "reject_curation_proposal"]


def test_a_held_change_set_with_a_put_is_rejected(tmp_path):
    rig = Rig(tmp_path, extra_operation={"put": {"entity": {"nodeId": "supplier:cccccccccccccccc"}, "properties": {}}})
    plan = rig.service.dry_run()
    assert rig.service.create_draft(plan.plan_id, plan.plan_hash).status is CleanupStatus.REJECTED


def test_a_change_set_that_aws_applied_without_holding_it_is_reported_loudly_and_verified(tmp_path):
    rig = Rig(tmp_path, status="PUBLISHED")
    plan = rig.service.dry_run()
    rig.client.on_create = lambda: rig.ledger.nodes.pop(rig.orphan.node_id)
    done = rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert "applied_without_review" in [e["event"] for e in done.history]
    assert done.status is CleanupStatus.VERIFIED and rig.writes() == ["create_change_set"]  # nothing was accepted: there was nothing held


def test_a_plan_made_stale_by_a_change_in_the_graph_is_not_sent(tmp_path):
    rig = Rig(tmp_path)
    plan = rig.service.dry_run()
    rig.ledger.nodes[rig.orphan.node_id].raw_properties["name"] = {"stringValue": "Renamed"}  # the graph changed since the dry run
    with pytest.raises(Conflict) as caught:
        rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert caught.value.details["reason"] == "plan_stale" and rig.writes() == []
    assert rig.service.get(plan.plan_id).status is CleanupStatus.STALE


def test_a_plan_is_blocked_while_a_document_has_not_been_processed_yet(tmp_path):
    rig = Rig(tmp_path)
    rig.service._s3 = SimpleNamespace(list_pdfs=lambda: ([SimpleNamespace(key=key_of(LIVE_DOC)), SimpleNamespace(key=key_of("new-upload.pdf"))], False))
    plan = rig.service.dry_run()
    assert plan.blockers and "new-upload.pdf" in plan.blockers[0] and plan.executable is False
    with pytest.raises(Conflict):
        rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert rig.writes() == []


def test_a_plan_is_blocked_while_a_change_set_is_still_in_flight(tmp_path):
    rig = Rig(tmp_path)
    rig.ledger.in_flight = ["cs-pending"]
    assert "still being processed" in rig.service.dry_run().blockers[0]


def test_publishing_needs_the_held_change_set_the_right_hash_and_inspects_it_again(tmp_path):
    rig = Rig(tmp_path)
    plan = rig.service.dry_run()
    with pytest.raises(Conflict):
        rig.service.publish(plan.plan_id, plan.plan_hash)  # nothing is held yet
    drafted = rig.service.create_draft(plan.plan_id, plan.plan_hash)
    with pytest.raises(ValidationFailed):
        rig.service.publish(plan.plan_id, "f" * 64)
    del rig.ledger.nodes[rig.orphan.node_id]  # AWS applies the change set
    done = rig.service.publish(plan.plan_id, drafted.plan_hash)
    assert done.status is CleanupStatus.VERIFIED
    accept = [kw for name, kw in rig.client.calls if name == "accept_curation_proposal"]
    assert len(accept) == 1 and accept[0]["curationProposalId"] == "cp-1" and accept[0]["revisionId"] == "rev-1"
    assert rig.client.names().count("list_change_set_operations") == 2  # inspected at the draft and again before the approval


def test_verification_fails_when_a_kept_node_disappeared_or_the_ontology_changed(tmp_path):
    rig = Rig(tmp_path)
    plan = rig.service.dry_run()
    drafted = rig.service.create_draft(plan.plan_id, plan.plan_hash)
    del rig.ledger.nodes[rig.orphan.node_id]
    del rig.ledger.nodes[rig.shared.node_id]  # a shared entity vanished too
    assert rig.service.publish(plan.plan_id, drafted.plan_hash).status is CleanupStatus.FAILED
    assert rig.service.get(plan.plan_id).error_code == "verification_failed"
    rig2 = Rig(tmp_path / "second")
    plan2 = rig2.service.dry_run()
    drafted2 = rig2.service.create_draft(plan2.plan_id, plan2.plan_hash)
    del rig2.ledger.nodes[rig2.orphan.node_id]
    rig2.context.counts["AWS::CONTEXT::ONTOLOGY_PROPERTY"] = 98
    assert rig2.service.publish(plan2.plan_id, drafted2.plan_hash).status is CleanupStatus.FAILED


def test_a_dry_run_can_be_discarded_and_a_held_change_set_rejected_by_the_operator(tmp_path):
    rig = Rig(tmp_path)
    plan = rig.service.dry_run()
    assert rig.service.reject(plan.plan_id).status is CleanupStatus.REJECTED and rig.writes() == []
    plan = rig.service.dry_run()
    rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert rig.service.reject(plan.plan_id).status is CleanupStatus.REJECTED
    assert rig.writes() == ["create_change_set", "reject_curation_proposal"]


def test_only_one_cleanup_can_be_in_flight(tmp_path):
    rig = Rig(tmp_path)
    first, second = rig.service.dry_run(), rig.service.dry_run()
    rig.service.create_draft(first.plan_id, first.plan_hash)
    with pytest.raises(Conflict) as caught:
        rig.service.create_draft(second.plan_id, second.plan_hash)
    assert caught.value.details["reason"] == "cleanup_in_progress"
    assert rig.writes() == ["create_change_set"]


# --------------------------------------------------------------------------- #
# The deletion operation: audit trail, status, and the other services
# --------------------------------------------------------------------------- #
def make_operation(rig: Rig) -> str:
    return rig.store.create(document_id="doc", document_name=GONE_DOC, s3_bucket=BUCKET, s3_key=key_of(GONE_DOC))


def test_a_plan_made_for_an_operation_is_shown_on_it_and_mirrored_into_its_audit_trail(tmp_path):
    rig = Rig(tmp_path)
    operation_id = make_operation(rig)
    plan = rig.service.dry_run(scope_key=key_of(GONE_DOC), operation_id=operation_id)
    operation = rig.store.get(operation_id)
    assert operation.context.cleanup and operation.context.cleanup.plan_id == plan.plan_id
    assert operation.context.cleanup.to_delete == 1 and operation.context.cleanup.to_retain == 1
    assert "context_cleanup" in [event.step for event in operation.history]


def test_the_operation_is_completed_only_after_the_cleanup_is_verified(tmp_path):
    rig = Rig(tmp_path)
    operation_id = make_operation(rig)
    plan = rig.service.dry_run(scope_key=key_of(GONE_DOC), operation_id=operation_id)
    drafted = rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert rig.store.get(operation_id).status is not DeletionStatus.COMPLETED
    del rig.ledger.nodes[rig.orphan.node_id]
    rig.service.publish(plan.plan_id, drafted.plan_hash)
    assert rig.verified == [operation_id]


def test_the_operations_database_of_an_older_release_is_migrated(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.executescript(
            "CREATE TABLE deletion_operations (id TEXT PRIMARY KEY, document_id TEXT NOT NULL, document_name TEXT NOT NULL, s3_bucket TEXT NOT NULL, "
            "s3_key TEXT NOT NULL, status TEXT NOT NULL, s3_status TEXT NOT NULL, s3_deleted_at TEXT, kb_status TEXT NOT NULL, ingestion_job_id TEXT, "
            "ingestion_job_status TEXT, documents_deleted INTEGER, context_status TEXT NOT NULL, context_node_id TEXT, context_node_found_before INTEGER, "
            "orphan_json TEXT NOT NULL DEFAULT '[]', reconciliation_note TEXT, error_step TEXT, error_code TEXT, error_message TEXT, "
            "message TEXT NOT NULL DEFAULT '', retry_count INTEGER NOT NULL DEFAULT 0, started_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT);"
            "CREATE TABLE deletion_events (id INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL REFERENCES deletion_operations(id) ON DELETE CASCADE, "
            "at TEXT NOT NULL, step TEXT NOT NULL, event TEXT NOT NULL, status TEXT, detail TEXT);"
            "INSERT INTO deletion_operations VALUES ('oldoperation1','d','n','b','k','completed','deleted',NULL,'verified',NULL,NULL,NULL,'verified',NULL,NULL,'[]',NULL,NULL,NULL,NULL,'',0,'2026-12-01T00:00:00+00:00','2026-12-01T00:00:00+00:00',NULL);"
        )
    store = DeletionStore(path)
    operation = store.get("oldoperation1")
    assert operation.origin == "application" and operation.context.cleanup is None
    assert operation.context.status is DeletionContextStatus.VERIFIED
