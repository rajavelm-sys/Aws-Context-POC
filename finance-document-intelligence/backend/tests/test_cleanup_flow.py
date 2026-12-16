"""The two-stage review and approval, end to end, without AWS.

Part 1 runs the whole workflow against the REAL guarded Context client with botocore's Stubber, so every request is validated
against the AWS Context service model (parameter names, types, enum values) and passes through the SDK guard. A request the model
or the guard would refuse fails the test. Part 2 drives the same workflow through the HTTP API.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app import dependencies
from app.aws.read_only_guard import ReadOnlyViolation
from app.schemas.cleanup import CleanupStatus
from app.services.deletion_store import DeletionStore
from app.services.graph_cleanup import GraphCleanupService
from tests.helpers import CONTEXT_ID, app_with, make_clients, make_settings, stub
from tests.test_graph_cleanup import (
    GONE_DOC,
    LIVE_DOC,
    FakeContextService,
    Rig,
    doc_id,
    ent,
    key_of,
    ledger_of,
)

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
HOLD_DOC = 'forbid (principal, action == AWS::Context::Action::"PublishChangeSet", resource) when { resource.generatedBy == AWS::Context::Activity::"DIRECT_MODIFICATION" };'
POLICIES = {"items": [{"id": "p-hold", "name": "hold-direct", "status": "ACTIVE", "lastPublishedVersion": "1", "arn": "arn:aws:context:us-east-1:111122223333:curation-policy/p-hold", "createdAt": NOW, "updatedAt": NOW, "autoRejectAfterSeconds": 86400, "revisionId": "rev-p"}]}


class StubbedRig:
    def __init__(self, tmp_path, *, policies=POLICIES, document=HOLD_DOC, operations=None) -> None:
        self.settings = make_settings(
            context_graph_deletion_enabled=True, context_review_hold_confirmed=True, graph_backup_dir=str(tmp_path / "b"), operations_db_path=str(tmp_path / "o.db"),
        )
        self.clients = make_clients(self.settings)
        self.stubber = stub(self.clients.context)
        self.orphan = ent("supplier", "a", "Only Here Ltd")
        self.shared = ent("supplier", "b", "Shared Ltd")
        self.ledger = ledger_of(
            [self.orphan, self.shared],
            [(self.orphan.node_id, doc_id(GONE_DOC)), (self.shared.node_id, doc_id(GONE_DOC)), (self.shared.node_id, doc_id(LIVE_DOC))],
            [GONE_DOC, LIVE_DOC],
        )
        self.policies, self.document = policies, document
        self.operations = operations if operations is not None else [{"delete": {"entity": {"nodeId": self.orphan.node_id}}}]
        self.service = GraphCleanupService(
            clients=self.clients, context=FakeContextService(), s3=SimpleNamespace(list_pdfs=lambda: ([SimpleNamespace(key=key_of(LIVE_DOC))], False)),
            knowledge_base=SimpleNamespace(recent_jobs=lambda: []), store=DeletionStore(tmp_path / "o.db"), settings=self.settings,
            ledger_builder=lambda: self.ledger, run=lambda work: work(), sleep=lambda _s: None,
        )

    def policy_reads(self) -> None:
        self.stubber.add_response("list_curation_policies", self.policies, {"agentContextId": CONTEXT_ID})
        if self.policies["items"] and self.policies["items"][0].get("lastPublishedVersion"):
            self.stubber.add_response(
                "get_curation_policy",
                {"id": "p-hold", "arn": "arn:aws:context:us-east-1:111122223333:curation-policy/p-hold", "name": "hold-direct", "createdAt": NOW, "updatedAt": NOW, "status": "ACTIVE", "revisionId": "rev-p", "policyDocument": self.document},
                {"curationPolicyId": "p-hold", "version": "1"},
            )

    def change_set(self, status: str = "PENDING") -> None:
        self.stubber.add_response("create_change_set", {"id": "cs-new", "status": status, "accessControl": "NO_ACL"})

    def held_proposal_and_operations(self) -> None:
        self.stubber.add_response(
            "list_curation_proposals",
            {"items": [{"id": "cp-1", "changeSetId": "cs-new", "revisionId": "rev-1", "status": "PENDING_REVIEW", "agentContextId": CONTEXT_ID, "createdAt": NOW, "updatedAt": NOW}]},
            {"agentContextId": CONTEXT_ID, "status": "PENDING_REVIEW"},
        )
        self.operations_read()

    def operations_read(self) -> None:
        self.stubber.add_response("list_change_set_operations", {"items": self.operations}, {"agentContextId": CONTEXT_ID, "changeSetId": "cs-new"})

    def names(self) -> list[str]:
        return [name for name, _ in self.recorded()]

    def recorded(self) -> list[tuple[str, dict]]:
        return [(call.operation_name if hasattr(call, "operation_name") else str(call), {}) for call in []]


def test_the_whole_two_stage_flow_sends_only_requests_the_service_model_and_the_guard_accept(tmp_path):
    rig = StubbedRig(tmp_path)
    rig.policy_reads()  # dry run: the policy is read
    plan = rig.service.dry_run()
    assert plan.review_hold.held and plan.executable and [i.node_id for i in plan.to_delete] == [rig.orphan.node_id]
    rig.policy_reads()  # before the write: the policy is read again
    rig.policy_reads()  # the plan is recomputed
    rig.change_set("PENDING")  # stage 1: created and HELD
    rig.held_proposal_and_operations()
    drafted = rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert drafted.status is CleanupStatus.AWAITING_APPROVAL and drafted.change_set_id == "cs-new" and drafted.proposal_id == "cp-1"
    assert drafted.backup_file and drafted.backup_sha256
    rig.operations_read()  # stage 2: inspected again before the approval
    rig.stubber.add_response("accept_curation_proposal", {"id": "cp-1", "changeSetId": "cs-new", "revisionId": "rev-2", "status": "APPROVED", "agentContextId": CONTEXT_ID, "createdAt": NOW, "updatedAt": NOW}, {"agentContextId": CONTEXT_ID, "curationProposalId": "cp-1", "revisionId": "rev-1", "clientToken": f"fdi-accept-{plan.plan_hash[:40]}"})
    rig.stubber.add_response("get_change_set", {"agentContextId": CONTEXT_ID, "status": "PUBLISHED", "createdAt": NOW, "updatedAt": NOW, "id": "cs-new", "changeSetVersion": 3}, {"agentContextId": CONTEXT_ID, "changeSetId": "cs-new"})
    del rig.ledger.nodes[rig.orphan.node_id]  # AWS applies it
    done = rig.service.publish(plan.plan_id, plan.plan_hash)
    assert done.status is CleanupStatus.VERIFIED
    rig.stubber.assert_no_pending_responses()


def test_the_change_set_is_not_created_when_the_policy_does_not_hold_direct_changes(tmp_path):
    rig = StubbedRig(tmp_path, document='forbid (principal, action == AWS::Context::Action::"PublishChangeSet", resource) when { resource.generatedBy == AWS::Context::Activity::"TRACE_ANALYSIS" };')
    rig.policy_reads()
    plan = rig.service.dry_run()
    assert plan.review_hold.held is False and plan.executable is False
    rig.policy_reads()
    with pytest.raises(Exception) as caught:
        rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert getattr(caught.value, "details", {}).get("reason") == "no_holding_policy"
    rig.stubber.assert_no_pending_responses()  # no create_change_set was queued, so any attempt would have failed the Stubber
    assert rig.service.get(plan.plan_id).status is CleanupStatus.DRY_RUN


def test_no_associated_policy_means_nothing_is_created(tmp_path):
    rig = StubbedRig(tmp_path, policies={"items": []})
    rig.policy_reads()
    plan = rig.service.dry_run()
    rig.policy_reads()
    with pytest.raises(Exception) as caught:
        rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert caught.value.details["reason"] == "no_holding_policy"
    rig.stubber.assert_no_pending_responses()


def test_a_held_change_set_whose_operations_differ_is_rejected_and_never_accepted(tmp_path):
    extra = [{"delete": {"entity": {"nodeId": "supplier:bbbbbbbbbbbbbbbb"}}}, {"delete": {"entity": {"nodeId": "supplier:aaaaaaaaaaaaaaaa"}}}]
    rig = StubbedRig(tmp_path, operations=extra)
    rig.policy_reads()
    plan = rig.service.dry_run()
    rig.policy_reads()
    rig.policy_reads()
    rig.change_set("PENDING")
    rig.held_proposal_and_operations()
    rig.stubber.add_response("reject_curation_proposal", {"id": "cp-1", "changeSetId": "cs-new", "revisionId": "rev-2", "status": "REJECTED", "agentContextId": CONTEXT_ID, "createdAt": NOW, "updatedAt": NOW}, {"agentContextId": CONTEXT_ID, "curationProposalId": "cp-1", "revisionId": "rev-1"})
    done = rig.service.create_draft(plan.plan_id, plan.plan_hash)
    assert done.status is CleanupStatus.REJECTED and done.error_code == "operations_differ"
    rig.stubber.assert_no_pending_responses()  # reject was sent, accept was never queued


def test_the_stubbed_client_refuses_a_write_while_graph_deletion_is_off(tmp_path):
    settings = make_settings(context_graph_deletion_enabled=False)
    clients = make_clients(settings)
    with pytest.raises(ReadOnlyViolation):
        clients.context.create_change_set(agentContextId=CONTEXT_ID, operations=[{"delete": {"entity": {"nodeId": "supplier:3ecd33af1f94bafb"}}}])


def test_a_failure_of_the_approval_leaves_the_change_set_held_and_can_be_approved_again(tmp_path):
    rig = StubbedRig(tmp_path)
    rig.policy_reads()
    plan = rig.service.dry_run()
    rig.policy_reads()
    rig.policy_reads()
    rig.change_set("PENDING")
    rig.held_proposal_and_operations()
    rig.service.create_draft(plan.plan_id, plan.plan_hash)
    rig.operations_read()
    rig.stubber.add_client_error("accept_curation_proposal", service_error_code="ThrottlingException", http_status_code=429)
    with pytest.raises(Exception):
        rig.service.publish(plan.plan_id, plan.plan_hash)
    assert rig.service.get(plan.plan_id).status is CleanupStatus.AWAITING_APPROVAL  # still held: nothing was applied


# --------------------------------------------------------------------------- #
# The HTTP API
# --------------------------------------------------------------------------- #
def api_client(tmp_path, **kwargs):
    rig = Rig(tmp_path, **kwargs)
    return rig, app_with({dependencies.provide_cleanup_service: rig.service})


def test_the_api_runs_dry_run_draft_publish_and_reports_each_stage(tmp_path):
    rig, client = api_client(tmp_path)
    plan = client.post("/api/documents/cleanup/plans").json()
    assert plan["status"] == "dry_run" and len(plan["to_delete"]) == 1 and plan["to_delete"][0]["source_documents"][0]["name"] == GONE_DOC
    assert plan["to_delete"][0]["source_documents"][0]["node_id"] == doc_id(GONE_DOC)
    body = {"plan_hash": plan["plan_hash"]}
    drafted = client.post(f"/api/documents/cleanup/plans/{plan['plan_id']}/draft", json=body)
    assert drafted.status_code == 200 and drafted.json()["status"] == "awaiting_approval"
    assert client.get("/api/documents/cleanup/plans/latest").json()["plan_id"] == plan["plan_id"]
    del rig.ledger.nodes[rig.orphan.node_id]
    published = client.post(f"/api/documents/cleanup/plans/{plan['plan_id']}/publish", json=body)
    assert published.status_code == 202 and published.json()["status"] == "verified"
    assert rig.writes() == ["create_change_set", "accept_curation_proposal"]


def test_the_api_refuses_a_wrong_hash_a_bad_id_and_extra_fields(tmp_path):
    rig, client = api_client(tmp_path)
    plan = client.post("/api/documents/cleanup/plans").json()
    url = f"/api/documents/cleanup/plans/{plan['plan_id']}"
    assert client.post(url + "/draft", json={"plan_hash": "0" * 64}).status_code == 400  # the hash does not match this plan
    assert client.post(url + "/draft", json={"plan_hash": "xyz"}).status_code == 422
    assert client.post(url + "/draft", json={"plan_hash": plan["plan_hash"], "node_ids": ["supplier:aaaaaaaaaaaaaaaa"]}).status_code == 422
    assert client.get("/api/documents/cleanup/plans/not%20an%20id").status_code == 422
    assert client.get("/api/documents/cleanup/plans/doesnotexist1234").status_code == 404
    assert client.post(url + "/publish", json={"plan_hash": plan["plan_hash"]}).status_code == 409  # nothing is held yet
    assert rig.writes() == []


def test_the_api_says_graph_deletion_is_off_with_403_and_sends_nothing(tmp_path):
    rig, client = api_client(tmp_path, enabled=False)
    plan = client.post("/api/documents/cleanup/plans").json()
    assert plan["graph_deletion_enabled"] is False and plan["executable"] is False
    response = client.post(f"/api/documents/cleanup/plans/{plan['plan_id']}/draft", json={"plan_hash": plan["plan_hash"]})
    assert response.status_code == 403 and response.json()["error"]["code"] == "graph_deletion_disabled"
    assert rig.writes() == []


def test_the_readiness_route_reports_the_policy_state_and_reads_only(tmp_path):
    rig, client = api_client(tmp_path, policy=False)
    body = client.get("/api/documents/cleanup/readiness").json()
    assert body["held"] is False and "applied at once" in body["reason"] and rig.writes() == []
    rig2, client2 = api_client(tmp_path / "ok")
    assert client2.get("/api/documents/cleanup/readiness").json()["held"] is True
