"""Does a curation policy really hold direct changes for review? Answered from the policy documents, read only, before any write.

AWS Context applies a change set at once unless a curation policy associated with the agent context forbids publishing it, which
puts it in the PENDING state as a curation proposal. A direct change set (``generatedBy`` DIRECT_MODIFICATION) is only held when a
published, ACTIVE, associated policy has a Cedar ``forbid`` rule for ``PublishChangeSet`` that covers DIRECT_MODIFICATION.

This is a conservative reading of the policy text, not a Cedar evaluator. A rule counts only when it is one of these shapes, and
anything it cannot read counts as "does not hold":

    forbid (principal, action == AWS::Context::Action::"PublishChangeSet", resource [is AWS::Context::ChangeSet])
    [when { [resource has generatedBy &&] [(] resource.generatedBy == AWS::Context::Activity::"X" [|| ...] [)] }];

with DIRECT_MODIFICATION among the named activities (or no ``when`` clause at all, which forbids every publication). A principal
that is narrowed, an ``unless`` clause, a ``!=`` or any extra condition is not accepted, because it could leave the cleanup's change
set unheld. The only way to be certain is to create a change set, which is a write; this check lowers the risk, it does not remove it.
"""

from __future__ import annotations

import re
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from app.schemas.cleanup import ReviewHold, ReviewHoldPolicy
from app.utils.exceptions import translate_aws_error

TARGET = "DIRECT_MODIFICATION"
_COMMENT = re.compile(r"//[^\n]*")
_STATEMENT = re.compile(r"\b(permit|forbid)\s*\((?P<scope>.*?)\)\s*(?P<conditions>(?:(?:when|unless)\s*\{.*?\}\s*)*);", re.DOTALL)
_CONDITION = re.compile(r"\b(when|unless)\s*\{(?P<body>.*?)\}", re.DOTALL)
_ACTIVITY = re.compile(r'resource\.generatedBy\s*==\s*AWS::Context::Activity::"([A-Z_]+)"')
_ACTION_PUBLISH = re.compile(r'^action\s*==\s*AWS::Context::Action::"PublishChangeSet"$')


def _scope_parts(scope: str) -> list[str]:
    return [part.strip() for part in re.sub(r"\s+", " ", scope).split(",")]


def _activities(body: str) -> list[str] | None:
    """The activities named by a condition of the accepted shape, or None for any other shape."""
    text = re.sub(r"\s+", " ", body).strip()
    text = re.sub(r"^resource has generatedBy\s*&&\s*", "", text).strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    terms = [term.strip() for term in text.split("||")]
    names: list[str] = []
    for term in terms:
        match = _ACTIVITY.fullmatch(term)
        if not match:
            return None
        names.append(match.group(1))
    return names


def policy_holds_direct_changes(document: str) -> tuple[bool, str]:
    """(holds, why) for one policy document."""
    text = _COMMENT.sub("", document or "")
    statements = list(_STATEMENT.finditer(text))
    if not statements:
        return False, "no policy rule could be read"
    reasons: list[str] = []
    for match in statements:
        if match.group(1) != "forbid":
            continue
        parts = _scope_parts(match.group("scope"))
        if len(parts) != 3 or parts[0] != "principal":
            reasons.append("a forbid rule narrows the principal or is not in the expected form")
            continue
        if not (_ACTION_PUBLISH.match(parts[1]) or parts[1] == "action"):
            reasons.append("a forbid rule is for another action")
            continue
        if parts[2] not in ("resource", "resource is AWS::Context::ChangeSet"):
            reasons.append("a forbid rule narrows the resource")
            continue
        conditions = list(_CONDITION.finditer(match.group("conditions")))
        if any(c.group(1) == "unless" for c in conditions):
            reasons.append("a forbid rule has an unless clause")
            continue
        if not conditions:
            return True, "a forbid rule holds every change set"
        if len(conditions) > 1:
            reasons.append("a forbid rule has several conditions")
            continue
        names = _activities(conditions[0].group("body"))
        if names is None:
            reasons.append("a forbid rule has a condition that is not a plain list of activities")
        elif TARGET in names:
            return True, f"a forbid rule holds {', '.join(names)}"
        else:
            reasons.append("the forbid rule holds only " + ", ".join(names))
    return False, "; ".join(dict.fromkeys(reasons)) or "no forbid rule for PublishChangeSet"


def inspect_review_hold(context_client: Any, agent_context_id: str) -> ReviewHold:
    """Read the policies associated with the agent context and say whether one holds DIRECT_MODIFICATION change sets."""
    policies: list[ReviewHoldPolicy] = []
    try:
        listed: list[dict[str, Any]] = []
        token: str | None = None
        for _ in range(10):
            page = context_client.list_curation_policies(agentContextId=agent_context_id, **({"nextToken": token} if token else {}))
            listed += page.get("items", [])
            token = page.get("nextToken")
            if not token:
                break
        for item in listed:
            version = item.get("lastPublishedVersion")
            if item.get("status") != "ACTIVE" or not version:
                policies.append(ReviewHoldPolicy(id=str(item.get("id")), name=item.get("name"), version=version, holds=False, why="not ACTIVE or never published"))
                continue
            document = context_client.get_curation_policy(curationPolicyId=item["id"], version=str(version)).get("policyDocument", "")
            holds, why = policy_holds_direct_changes(document)
            policies.append(ReviewHoldPolicy(id=str(item["id"]), name=item.get("name"), version=str(version), holds=holds, why=why))
    except (ClientError, BotoCoreError) as exc:
        raise translate_aws_error(exc, "ListCurationPolicies") from exc
    held = any(policy.holds for policy in policies)
    if held:
        reason = "An ACTIVE policy associated with the agent context holds DIRECT_MODIFICATION change sets for review."
    elif not policies:
        reason = "No curation policy is associated with the agent context, so a direct change set would be applied at once."
    else:
        reason = "No associated ACTIVE policy holds DIRECT_MODIFICATION change sets, so a direct change set would be applied at once."
    return ReviewHold(held=held, reason=reason, policies=policies)
