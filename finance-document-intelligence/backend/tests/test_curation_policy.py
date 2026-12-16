"""Does a policy really hold DIRECT_MODIFICATION change sets? The reading of the policy text, and the refusal to write without one."""

from __future__ import annotations

import pytest

from app.services.curation_policy import inspect_review_hold, policy_holds_direct_changes

HOLD = 'forbid (principal, action == AWS::Context::Action::"PublishChangeSet", resource is AWS::Context::ChangeSet) when { resource.generatedBy == AWS::Context::Activity::"DIRECT_MODIFICATION" };'
# The account's real policy (system-default-curation-policy, read on 15 December 2026).
SYSTEM_DEFAULT = (
    'forbid (\n    principal,\n    action == AWS::Context::Action::"PublishChangeSet",\n    resource is AWS::Context::ChangeSet\n)\n'
    'when { resource has generatedBy && (resource.generatedBy == AWS::Context::Activity::"TRACE_ANALYSIS" || '
    'resource.generatedBy == AWS::Context::Activity::"ONTOLOGY_GROUNDING") };'
)


def test_the_accounts_real_policy_does_not_hold_direct_changes():
    holds, why = policy_holds_direct_changes(SYSTEM_DEFAULT)
    assert holds is False and "TRACE_ANALYSIS" in why and "ONTOLOGY_GROUNDING" in why


@pytest.mark.parametrize(
    "document",
    [
        HOLD,
        'forbid (principal, action == AWS::Context::Action::"PublishChangeSet", resource) when { resource has generatedBy && (resource.generatedBy == AWS::Context::Activity::"TRACE_ANALYSIS" || resource.generatedBy == AWS::Context::Activity::"DIRECT_MODIFICATION") };',
        'forbid (principal, action == AWS::Context::Action::"PublishChangeSet", resource);',  # holds every change set
        '// hold direct changes\n' + HOLD,
        HOLD + '\npermit (principal, action, resource);',  # a permit never overrides a forbid
    ],
)
def test_a_forbid_rule_that_names_direct_modification_holds(document):
    assert policy_holds_direct_changes(document)[0] is True


@pytest.mark.parametrize(
    "document",
    [
        "",
        "permit (principal, action, resource);",
        'forbid (principal, action == AWS::Context::Action::"PublishChangeSet", resource) when { resource.generatedBy == AWS::Context::Activity::"TRACE_ANALYSIS" };',
        'forbid (principal, action == AWS::Context::Action::"GetChangeSet", resource);',  # another action
        'forbid (principal == AWS::Context::User::"someone", action == AWS::Context::Action::"PublishChangeSet", resource) when { resource.generatedBy == AWS::Context::Activity::"DIRECT_MODIFICATION" };',  # narrowed principal
        HOLD.replace("when {", "unless {"),  # inverted
        HOLD.replace(' };', ' && resource.accessControl == "NO_ACL" };'),  # an extra condition narrows it
        HOLD.replace("==", "!="),
        HOLD.replace(' };', ' }; ').replace('when {', 'when { true } when {'),  # several conditions
        'forbid (principal, action == AWS::Context::Action::"PublishChangeSet", resource is AWS::Context::Other) when { resource.generatedBy == AWS::Context::Activity::"DIRECT_MODIFICATION" };',
        "this is not cedar",
    ],
)
def test_anything_else_does_not_count_as_holding(document):
    assert policy_holds_direct_changes(document)[0] is False


class PolicyClient:
    def __init__(self, items, documents):
        self.items, self.documents, self.calls = items, documents, []

    def list_curation_policies(self, **kw):
        self.calls.append(("list", kw))
        return {"items": self.items}

    def get_curation_policy(self, **kw):
        self.calls.append(("get", kw))
        return {"policyDocument": self.documents[kw["curationPolicyId"]]}


def test_only_policies_associated_with_the_agent_context_are_read_and_the_published_version_is_used():
    client = PolicyClient([{"id": "p1", "name": "hold", "status": "ACTIVE", "lastPublishedVersion": "3"}], {"p1": HOLD})
    hold = inspect_review_hold(client, "ac-1")
    assert hold.held and hold.policies[0].version == "3"
    assert client.calls[0] == ("list", {"agentContextId": "ac-1"}) and client.calls[1] == ("get", {"curationPolicyId": "p1", "version": "3"})


@pytest.mark.parametrize(
    "items",
    [
        [],  # none associated
        [{"id": "p1", "status": "INACTIVE", "lastPublishedVersion": "1"}],
        [{"id": "p1", "status": "ACTIVE"}],  # a draft that was never published is not enforced
    ],
)
def test_no_active_published_associated_policy_means_not_held(items):
    hold = inspect_review_hold(PolicyClient(items, {"p1": HOLD}), "ac-1")
    assert hold.held is False and "applied at once" in hold.reason


def test_the_real_account_state_is_reported_as_not_held():
    client = PolicyClient([{"id": "system-default-curation-policy", "name": "Review-trace-and-grounding-changes", "status": "ACTIVE", "lastPublishedVersion": "1"}], {"system-default-curation-policy": SYSTEM_DEFAULT})
    hold = inspect_review_hold(client, "ac-1")
    assert hold.held is False and hold.policies[0].holds is False
