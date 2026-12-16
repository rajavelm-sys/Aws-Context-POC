"""Removal of document-derived entities from the AWS Context graph: a dry-run plan, a backup, a held change set, an approval.

What the AWS Context connection does by itself (observed 15 December 2026): when a document leaves the Knowledge Base it deletes the
Document node. The entities that were extracted from the document (suppliers, contracts, payment policies...) are NOT deleted. They
keep existing without any relationship, which no search or traversal can reach. This module finds those entities and removes them,
and only those.

Safety rules, each enforced in code and covered by tests
--------------------------------------------------------
* An entity is deleted only when ALL of these hold: it is a business node written only by the data-source extraction, the history
  shows at least one Document node it belonged to, EVERY such document is gone from S3, it has no relationship to any entity that
  is kept, and a live traversal shows nothing the history does not explain. Anything else is kept, with the reason recorded.
* "The Document node is missing" never means "its entities can go": a missing node is only a reason to look at the history.
* Ontology classes and properties, datatype nodes, the retrieval instruction, the API node, canonical (entity resolution) nodes and
  Document nodes are never candidates, and the SDK guard refuses a request that names one.
* The plan is a dry run until the operator switches ``CONTEXT_GRAPH_DELETION_ENABLED`` on and approves the plan by its hash.
* The nodes to delete are written to a backup file BEFORE the change set is created.
* AWS Context applies a direct change set at once unless a curation policy holds it. This module therefore refuses to create one
  unless the operator confirms a holding policy (``CONTEXT_REVIEW_HOLD_CONFIRMED``) and an ACTIVE policy that holds direct changes
  exists; it then expects the status PENDING, lists every operation of the held change set, and compares them with the plan. A
  change set that differs in any way is rejected, not accepted. Only a second, explicit approval accepts it.
* Afterwards the graph is read again: the nodes are gone, every node that was kept is still there, and the ontology counts are
  unchanged.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from botocore.exceptions import BotoCoreError, ClientError

from app.aws.aws_clients import AwsClients
from app.aws.context_service import ContextService
from app.aws.knowledge_base_ingestion import KnowledgeBaseIngestion
from app.aws.read_only_guard import BUSINESS_NODE_ID
from app.aws.s3_service import S3Service
from app.config import BACKEND_DIR, Settings
from app.schemas.cleanup import (
    CLEANUP_ACTIVE,
    CleanupPlan,
    CleanupStatus,
    Decision,
    PlanDocument,
    PlanItem,
    PreservedSummary,
    Provenance,
    ReasonCode,
    ReviewHold,
    SourceDocument,
)
from app.services.curation_policy import inspect_review_hold
from app.services.deletion_store import DeletionStore
from app.services.graph_ledger import DOCUMENT_PREFIX, GraphLedger, LedgerBuilder, LedgerNode, document_key
from app.utils.exceptions import AppError, Conflict, GraphDeletionDisabled, ValidationFailed, translate_aws_error

EXTRACTION = "DATA_SOURCE_EXTRACTION"
HOLD_STATUS = "PENDING"
PROPOSAL_REVIEW_STATUS = "PENDING_REVIEW"
APPLY_POLL_SECONDS = 15.0
ONTOLOGY_TYPES = {
    "ontology_classes": "AWS::CONTEXT::ONTOLOGY_CLASS",
    "ontology_properties": "AWS::CONTEXT::ONTOLOGY_PROPERTY",
    "retrieval_instructions": "AWS::CONTEXT::RETRIEVAL_INSTRUCTION",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _thread_runner(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="graph-cleanup", daemon=True).start()


# ---------------------------------------------------------------------------------------------------------------------- #
# The decision (pure: no AWS call)
# ---------------------------------------------------------------------------------------------------------------------- #
@dataclass
class Decisions:
    documents: list[PlanDocument]
    to_delete: list[PlanItem]
    to_retain: list[PlanItem]
    other_system_nodes: int


def _label(node: LedgerNode) -> str:
    for key in ("name", "title"):
        value = node.properties.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:160]
    return node.node_id


def _is_business(node: LedgerNode) -> bool:
    return bool(BUSINESS_NODE_ID.match(node.node_id)) and (node.node_type or "").startswith("CUSTOM::")


def plan_decisions(
    ledger: GraphLedger,
    s3_keys: set[str],
    bucket: str,
    *,
    scope_keys: set[str] | None = None,
    live_check: Callable[[str, set[str]], tuple[ReasonCode, str] | None] | None = None,
) -> Decisions:
    """Decide, for every entity the history shows, whether it may be deleted. ``live_check(node_id, explained_ids)`` may veto."""
    # ---- documents: removed (not in S3) or live. A document of another bucket, or one that cannot be read, counts as live. ----
    referenced = {end for edge in ledger.edges.values() for end in (edge.source, edge.target) if end.startswith(DOCUMENT_PREFIX)}
    referenced |= set(ledger.documents())
    doc_state: dict[str, str] = {}
    doc_name: dict[str, str] = {}
    documents: list[PlanDocument] = []
    for doc_id in sorted(referenced):
        key = document_key(doc_id, bucket)
        removed = key is not None and key not in s3_keys
        doc_state[doc_id] = "removed" if removed else "live"
        doc_name[doc_id] = key.rsplit("/", 1)[-1] if key else doc_id[:60]
        documents.append(PlanDocument(name=doc_name[doc_id], key=key or doc_id, state=doc_state[doc_id], node_in_graph=doc_id in ledger.nodes))

    def sources(ids: set[str]) -> list[SourceDocument]:
        return [
            SourceDocument(name=doc_name[d], key=document_key(d, bucket) or d, node_id=d, state=doc_state[d])
            for d in sorted(ids, key=lambda d: (doc_name[d], d))
        ]

    def retain(node: LedgerNode, code: ReasonCode, reason: str, removed: list[str] | None = None, live: list[str] | None = None, edges: int = 0, docs: set[str] | None = None) -> PlanItem:
        return _item(node, Decision.RETAIN, code, reason, removed, live, edges, sources(docs or set()))

    to_retain: list[PlanItem] = []
    candidates: dict[str, tuple[LedgerNode, list[str], set[str]]] = {}  # id -> (node, removed document names, entity neighbours)
    candidate_docs: dict[str, set[str]] = {}
    other_system = 0
    for node_id in sorted(ledger.nodes):
        node = ledger.nodes[node_id]
        if node_id.startswith(DOCUMENT_PREFIX):
            continue
        if not _is_business(node):
            other_system += 1
            to_retain.append(retain(node, ReasonCode.PROTECTED_TYPE, "A system node (API, retrieval instruction, ontology or canonical node). Never deleted."))
            continue
        edges = ledger.edges_of(node_id)
        removed_docs: set[str] = set()
        live_docs: set[str] = set()
        entity_links: set[str] = set()
        other_links: set[str] = set()
        for edge in edges:
            other = edge.target if edge.source == node_id else edge.source
            if other.startswith(DOCUMENT_PREFIX):
                (removed_docs if doc_state.get(other) == "removed" else live_docs).add(other)
            elif other in ledger.nodes:
                (entity_links if _is_business(ledger.nodes[other]) else other_links).add(other)
            # an end that the history deleted is a past reference and says nothing about the entity now
        all_docs = removed_docs | live_docs
        removed_names = sorted(doc_name[d] for d in removed_docs)
        live_names = sorted(doc_name[d] for d in live_docs)
        n = len(edges)
        if node.generated_by != {EXTRACTION}:
            to_retain.append(retain(node, ReasonCode.NOT_EXTRACTED, f"Not written only by the data-source extraction ({', '.join(sorted(node.generated_by))}). It may have been edited by hand.", removed_names, live_names, n, all_docs))
        elif live_docs:
            to_retain.append(retain(node, ReasonCode.SHARED_WITH_LIVE_DOCUMENT, "Still referenced by a document that exists: " + ", ".join(live_names) + ".", removed_names, live_names, n, all_docs))
        elif not removed_docs:
            to_retain.append(retain(node, ReasonCode.NO_DOCUMENT_REFERENCE, "The history shows no document it came from, so it cannot be shown to belong to a deleted one.", [], [], n))
        elif other_links:
            to_retain.append(retain(node, ReasonCode.LIVE_RELATIONSHIP, "Related to a node that is neither a document nor a business entity.", removed_names, [], n, all_docs))
        elif scope_keys is not None and not any((document_key(d, bucket) in scope_keys) for d in removed_docs):
            to_retain.append(retain(node, ReasonCode.OUT_OF_SCOPE, "Not connected to the document this plan is about.", removed_names, [], n, all_docs))
        else:
            candidates[node_id] = (node, removed_names, entity_links)
            candidate_docs[node_id] = all_docs

    # ---- the live graph may veto a candidate (a relationship the history does not explain, or one that cannot be read) ----
    if live_check is not None:
        explained_documents = {d for d, state in doc_state.items() if state == "removed"}
        for node_id in sorted(candidates):
            node, removed_names, entity_links = candidates[node_id]
            veto = live_check(node_id, explained_documents | set(candidates))
            if veto is not None:
                to_retain.append(retain(node, veto[0], veto[1], removed_names, [], len(ledger.edges_of(node_id)), candidate_docs[node_id]))
                del candidates[node_id]

    # ---- an entity linked to an entity that is kept is kept too (repeat until nothing changes) ----
    changed = True
    while changed:
        changed = False
        for node_id in sorted(candidates):
            node, removed_names, entity_links = candidates[node_id]
            kept_links = sorted(link for link in entity_links if link not in candidates)
            if kept_links:
                to_retain.append(retain(node, ReasonCode.LINKED_TO_RETAINED_ENTITY, "Related to an entity that is kept: " + ", ".join(_label(ledger.nodes[k]) for k in kept_links) + ".", removed_names, [], len(ledger.edges_of(node_id)), candidate_docs[node_id]))
                del candidates[node_id]
                changed = True
    to_delete = [
        _item(node, Decision.DELETE, ReasonCode.ONLY_REMOVED_DOCUMENTS, "Every document it came from is gone from S3, and nothing else refers to it: " + ", ".join(names) + ".", names, [], len(ledger.edges_of(node_id)), sources(candidate_docs[node_id]))
        for node_id, (node, names, _links) in sorted(candidates.items())
    ]
    return Decisions(documents=documents, to_delete=to_delete, to_retain=sorted(to_retain, key=lambda i: (i.reason_code.value, i.label)), other_system_nodes=other_system)


def _item(node: LedgerNode, decision: Decision, code: ReasonCode, reason: str, removed: list[str] | None, live: list[str] | None, edges: int, sources: list[SourceDocument] | None = None) -> PlanItem:
    return PlanItem(
        node_id=node.node_id, node_type=node.node_type, label=_label(node), decision=decision, reason_code=code, reason=reason,
        provenance=Provenance(change_set_id=node.first_change_set, generated_by=sorted(node.generated_by), first_written_at=node.first_written_at),
        source_documents=sources or [], removed_documents=removed or [], live_documents=live or [], relationships=edges,
    )


def plan_hash(ledger: GraphLedger, ids: list[str]) -> str:
    material = [[node_id, ledger.nodes[node_id].raw_properties] for node_id in sorted(ids)]
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------------------------------------------------- #
# The service
# ---------------------------------------------------------------------------------------------------------------------- #
class GraphCleanupService:
    def __init__(
        self,
        *,
        clients: AwsClients,
        context: ContextService,
        s3: S3Service,
        knowledge_base: KnowledgeBaseIngestion,
        store: DeletionStore,
        settings: Settings,
        ledger_builder: Callable[[], GraphLedger] | None = None,
        run: Callable[[Callable[[], None]], None] = _thread_runner,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clients = clients
        self._context = context
        self._s3 = s3
        self._kb = knowledge_base
        self._store = store
        self._settings = settings
        self._ledger = ledger_builder or LedgerBuilder(clients, settings.aws_context_agent_context_id).build
        self._run = run
        self._sleep = sleep
        self._monotonic = monotonic
        self.on_verified: Callable[[str], None] | None = None  # called with the deletion operation id once the graph is verified

    # ------------------------------------------------------------------ #
    # Read only
    # ------------------------------------------------------------------ #
    def compute(self, scope_key: str | None = None, operation_id: str | None = None) -> tuple[CleanupPlan, GraphLedger]:
        """Build a plan from the graph as it is now. Reads only; nothing is stored."""
        s = self._settings
        ledger = self._ledger()
        pdfs, truncated = self._s3.list_pdfs()
        s3_keys = {obj.key for obj in pdfs}
        decisions = plan_decisions(
            ledger, s3_keys, s.s3_bucket_name, scope_keys={scope_key} if scope_key else None, live_check=self._live_check
        )
        blockers: list[str] = []
        warnings: list[str] = []
        if truncated:
            blockers.append("The S3 listing was cut short, so a document that exists could be taken for a removed one.")
        if ledger.in_flight:
            blockers.append(f"{len(ledger.in_flight)} change set(s) are still being processed by AWS Context.")
        known_docs = {document_key(d, s.s3_bucket_name) for d in ledger.nodes if d.startswith(DOCUMENT_PREFIX)} | {
            document_key(d, s.s3_bucket_name) for d in ledger.deleted if d.startswith(DOCUMENT_PREFIX)
        }
        waiting = sorted(key.rsplit("/", 1)[-1] for key in s3_keys - known_docs)
        if waiting:
            blockers.append("Documents in S3 that AWS Context has not processed yet (their entities may still link to existing ones): " + ", ".join(waiting[:5]) + ".")
        if any(job.active for job in self._kb.recent_jobs()):
            blockers.append("A Knowledge Base ingestion job is running.")
        if not decisions.to_delete:
            warnings.append("Nothing in the graph can be shown to belong only to deleted documents.")
        if len(decisions.to_delete) > s.graph_cleanup_max_nodes:
            blockers.append(f"The plan deletes {len(decisions.to_delete)} nodes; the limit is {s.graph_cleanup_max_nodes}. Nothing is truncated: narrow the scope or raise GRAPH_CLEANUP_MAX_NODES.")
        preserved = self._preserved(decisions.other_system_nodes)
        review_hold = self._review_hold()
        ids = [item.node_id for item in decisions.to_delete]
        now = _now()
        plan = CleanupPlan(
            plan_id=uuid.uuid4().hex, plan_hash=plan_hash(ledger, ids), operation_id=operation_id, status=CleanupStatus.DRY_RUN,
            created_at=now, updated_at=now, agent_context_id=s.aws_context_agent_context_id,
            scope=scope_key.rsplit("/", 1)[-1] if scope_key else "all removed documents", scope_key=scope_key, documents=decisions.documents,
            to_delete=decisions.to_delete, to_retain=decisions.to_retain, preserved=preserved, blockers=blockers, warnings=warnings,
            change_sets_read=ledger.change_sets_read, review_hold=review_hold,
        )
        return self._decorate(plan), ledger

    def _review_hold(self) -> ReviewHold | None:
        """Read only. None when the policies could not be read (counts as "not held")."""
        try:
            return inspect_review_hold(self._clients.context, self._settings.aws_context_agent_context_id)
        except AppError:
            return None

    def readiness(self) -> ReviewHold:
        """Whether a policy holds direct changes, from the policy documents. Reads only; raises when they cannot be read."""
        return inspect_review_hold(self._clients.context, self._settings.aws_context_agent_context_id)

    def _decorate(self, plan: CleanupPlan) -> CleanupPlan:
        s = self._settings
        plan.graph_deletion_enabled = s.context_graph_deletion_enabled
        plan.review_hold_confirmed = s.context_review_hold_confirmed
        held = bool(plan.review_hold and plan.review_hold.held)
        plan.executable = bool(s.context_graph_deletion_enabled and s.context_review_hold_confirmed and held and not plan.blockers and plan.to_delete)
        return plan

    def _live_check(self, node_id: str, explained: set[str]) -> tuple[ReasonCode, str] | None:
        try:
            around = self._context.traverse(node_id)
        except AppError as exc:
            return ReasonCode.UNREADABLE, f"Its relationships could not be read ({exc.code})."
        if around.truncated:
            return ReasonCode.UNREADABLE, "Its relationships could not be read completely."
        unexplained = sorted(n.id for n in around.neighbors if n.id not in explained and n.id != node_id)
        if unexplained:
            return ReasonCode.LIVE_RELATIONSHIP, "The graph shows a relationship the history does not explain: " + ", ".join(i[:60] for i in unexplained[:3]) + "."
        return None

    def _preserved(self, other_system_nodes: int) -> PreservedSummary:
        counts = {name: len(self._context.search_nodes_of_type(node_type, name.replace("_", " ")).nodes) for name, node_type in ONTOLOGY_TYPES.items()}
        return PreservedSummary(**counts, other_system_nodes=other_system_nodes)

    def dry_run(self, *, scope_key: str | None = None, operation_id: str | None = None) -> CleanupPlan:
        """Compute a plan and keep it, so it can be reviewed and approved by its hash. No AWS write."""
        plan, _ledger = self.compute(scope_key, operation_id)
        self._store.save_plan(plan)
        self._event(plan.plan_id, "dry_run", CleanupStatus.DRY_RUN.value, f"{len(plan.to_delete)} to delete, {len(plan.to_retain)} to retain, {len(plan.blockers)} blocker(s).")
        return self.get(plan.plan_id)

    def get(self, plan_id: str) -> CleanupPlan:
        return self._decorate(self._store.get_plan(plan_id))

    def latest(self) -> CleanupPlan | None:
        plan = self._store.latest_plan(self._settings.aws_context_agent_context_id)
        return self._decorate(plan) if plan else None

    # ------------------------------------------------------------------ #
    # Writes (all gated)
    # ------------------------------------------------------------------ #
    def _require_enabled(self) -> None:
        s = self._settings
        if not s.context_graph_deletion_enabled:
            raise GraphDeletionDisabled("Graph deletion is switched off (CONTEXT_GRAPH_DELETION_ENABLED). Nothing was changed.", details={"setting": "CONTEXT_GRAPH_DELETION_ENABLED"})
        if not s.context_review_hold_confirmed:
            raise GraphDeletionDisabled(
                "Graph deletion needs a curation policy that holds direct changes for review, and CONTEXT_REVIEW_HOLD_CONFIRMED=true says that one exists. Nothing was changed.",
                details={"setting": "CONTEXT_REVIEW_HOLD_CONFIRMED"},
            )

    def _require_holding_policy(self) -> None:
        """Read the policies associated with the agent context. Without an ACTIVE one that holds DIRECT_MODIFICATION change sets,
        a change set would be applied at once and could not be inspected first, so nothing is created."""
        hold = self.readiness()
        if not hold.held:
            raise Conflict(
                hold.reason + " Nothing was created. Associate a curation policy that holds direct changes in AWS first.",
                details={"reason": "no_holding_policy", "policies": [p.model_dump() for p in hold.policies]},
            )

    def create_draft(self, plan_id: str, plan_hash_value: str) -> CleanupPlan:
        """Back up the nodes, create ONE change set of delete operations, and check that it is held and matches the plan exactly."""
        self._require_enabled()
        plan = self._store.get_plan(plan_id)
        self._require_hash(plan, plan_hash_value)
        if plan.status is not CleanupStatus.DRY_RUN:
            raise Conflict("Only a plan that is still a dry run can be sent.", details={"reason": "not_a_dry_run", "status": plan.status.value})
        if not plan.to_delete:
            raise Conflict("The plan has nothing to delete.", details={"reason": "empty_plan"})
        if not self._store.claim_plan(plan_id, CleanupStatus.DRY_RUN, CleanupStatus.BACKED_UP):
            raise Conflict("Another cleanup is in progress, or this plan was already used.", details={"reason": "cleanup_in_progress"})
        try:
            self._require_holding_policy()
            fresh, ledger = self.compute(scope_key=plan.scope_key, operation_id=plan.operation_id)
            if fresh.blockers:
                raise Conflict("The graph is not ready: " + " ".join(fresh.blockers), details={"reason": "blocked", "blockers": fresh.blockers})
            if fresh.plan_hash != plan.plan_hash or [i.node_id for i in fresh.to_delete] != [i.node_id for i in plan.to_delete]:
                self._store.update_plan(plan_id, status=CleanupStatus.STALE.value, error_code="plan_stale", error_message="The graph changed since the dry run. Make a new plan.")
                self._event(plan_id, "stale", CleanupStatus.STALE.value, "The graph changed since the dry run.")
                raise Conflict("The graph changed since the dry run. Nothing was changed; make a new plan.", details={"reason": "plan_stale"})
            backup_file, digest = self._write_backup(plan, ledger)
            self._store.update_plan(plan_id, backup_file=str(backup_file), backup_sha256=digest)
            self._event(plan_id, "backup_written", CleanupStatus.BACKED_UP.value, f"{backup_file.name} sha256 {digest[:16]}")
            ids = [item.node_id for item in plan.to_delete]
            created = self._create_change_set(plan, ids)
        except AppError as exc:
            if self._store.get_plan(plan_id).status is CleanupStatus.BACKED_UP:
                self._store.update_plan(plan_id, status=CleanupStatus.DRY_RUN.value)  # nothing was sent: the plan can be tried again
            self._event(plan_id, "not_created", None, f"{exc.code}: {exc.message}")
            raise
        change_set_id, status = str(created["id"]), str(created.get("status"))
        self._store.update_plan(plan_id, change_set_id=change_set_id)
        self._event(plan_id, "change_set_created", status, change_set_id)
        if status != HOLD_STATUS:
            # AWS applied (or is applying) it without holding it. It cannot be undone from here: say so and verify the result.
            self._store.update_plan(
                plan_id, status=CleanupStatus.PUBLISHING.value, error_code="applied_without_review",
                error_message=f"AWS Context returned the status {status}, not {HOLD_STATUS}: the change set was not held for review. The backup file lists what it deletes.",
            )
            self._event(plan_id, "applied_without_review", status, "No review hold: verifying the result.")
            self._run(lambda: self._await_and_verify(plan_id, change_set_id))
            return self.get(plan_id)
        proposal = self._find_proposal(change_set_id)
        if proposal is None:
            self._store.update_plan(plan_id, status=CleanupStatus.FAILED.value, error_code="proposal_not_found", error_message="The change set is held, but its curation proposal was not found. Inspect it in the AWS Context console.")
            return self.get(plan_id)
        mismatch = self._compare_operations(change_set_id, set(ids))
        if mismatch:
            self._reject_proposal(plan_id, proposal)
            self._store.update_plan(plan_id, status=CleanupStatus.REJECTED.value, error_code="operations_differ", error_message=mismatch)
            self._event(plan_id, "operations_differ", CleanupStatus.REJECTED.value, mismatch)
            return self.get(plan_id)
        self._store.update_plan(plan_id, status=CleanupStatus.AWAITING_APPROVAL.value, proposal_id=str(proposal["id"]), revision_id=str(proposal.get("revisionId") or ""))
        self._event(plan_id, "awaiting_approval", CleanupStatus.AWAITING_APPROVAL.value, f"{len(ids)} delete operation(s) inspected and equal to the plan.")
        return self.get(plan_id)

    def publish(self, plan_id: str, plan_hash_value: str) -> CleanupPlan:
        """Accept the held change set after inspecting its operations once more. The explicit second approval."""
        self._require_enabled()
        plan = self._store.get_plan(plan_id)
        self._require_hash(plan, plan_hash_value)
        if plan.status is not CleanupStatus.AWAITING_APPROVAL or not (plan.change_set_id and plan.proposal_id):
            raise Conflict("There is no held change set to approve for this plan.", details={"reason": "not_awaiting_approval", "status": plan.status.value})
        ids = {item.node_id for item in plan.to_delete}
        mismatch = self._compare_operations(plan.change_set_id, ids)
        if mismatch:
            self._reject_proposal(plan_id, {"id": plan.proposal_id, "revisionId": self._store.plan_revision(plan_id)})
            self._store.update_plan(plan_id, status=CleanupStatus.REJECTED.value, error_code="operations_differ", error_message=mismatch)
            raise Conflict("The held change set no longer matches the plan, so it was rejected: " + mismatch, details={"reason": "operations_differ"})
        if not self._store.claim_plan(plan_id, CleanupStatus.AWAITING_APPROVAL, CleanupStatus.PUBLISHING):
            raise Conflict("This plan is already being published.", details={"reason": "not_awaiting_approval"})
        try:
            request: dict[str, Any] = {"agentContextId": self._settings.aws_context_agent_context_id, "curationProposalId": plan.proposal_id, "clientToken": f"fdi-accept-{plan.plan_hash[:40]}"}
            revision = self._store.plan_revision(plan_id)
            if revision:
                request["revisionId"] = revision
            self._clients.context.accept_curation_proposal(**request)
        except (ClientError, BotoCoreError) as exc:
            self._store.update_plan(plan_id, status=CleanupStatus.AWAITING_APPROVAL.value)  # AWS refused: still held, can be approved again
            raise translate_aws_error(exc, "AcceptCurationProposal") from exc
        self._event(plan_id, "approved", CleanupStatus.PUBLISHING.value, "The held change set was accepted.")
        change_set_id = plan.change_set_id
        self._run(lambda: self._await_and_verify(plan_id, change_set_id))
        return self.get(plan_id)

    def reject(self, plan_id: str) -> CleanupPlan:
        plan = self._store.get_plan(plan_id)
        if plan.status in (CleanupStatus.DRY_RUN,):
            self._store.update_plan(plan_id, status=CleanupStatus.REJECTED.value)
            self._event(plan_id, "discarded", CleanupStatus.REJECTED.value, "The dry run was discarded. Nothing was sent.")
            return self.get(plan_id)
        if plan.status is not CleanupStatus.AWAITING_APPROVAL or not plan.proposal_id:
            raise Conflict("This plan has nothing held that can be rejected.", details={"reason": "not_rejectable", "status": plan.status.value})
        self._require_enabled()
        self._reject_proposal(plan_id, {"id": plan.proposal_id, "revisionId": self._store.plan_revision(plan_id)})
        self._store.update_plan(plan_id, status=CleanupStatus.REJECTED.value)
        self._event(plan_id, "rejected", CleanupStatus.REJECTED.value, "The held change set was rejected by the operator.")
        return self.get(plan_id)

    def verify(self, plan_id: str) -> CleanupPlan:
        """Read the graph again and check the result of an applied plan. Read only, safe to repeat."""
        plan = self._store.get_plan(plan_id)
        if plan.status not in (CleanupStatus.PUBLISHING, CleanupStatus.FAILED, CleanupStatus.VERIFIED) or not plan.change_set_id:
            raise Conflict("Only a plan whose change set was accepted can be verified.", details={"reason": "not_applied", "status": plan.status.value})
        self._verify(plan_id)
        return self.get(plan_id)

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _require_hash(plan: CleanupPlan, supplied: str) -> None:
        if supplied != plan.plan_hash:
            raise ValidationFailed("The plan hash does not match this plan. Nothing was changed.", details={"reason": "hash_mismatch"})

    def _event(self, plan_id: str, event: str, status: str | None, detail: str | None) -> None:
        self._store.add_plan_event(plan_id, event, status, detail)

    def _create_change_set(self, plan: CleanupPlan, ids: list[str]) -> dict[str, Any]:
        operations = [{"delete": {"entity": {"nodeId": node_id}}} for node_id in sorted(ids)]
        try:
            return self._clients.context.create_change_set(
                agentContextId=self._settings.aws_context_agent_context_id, operations=operations, clientToken=f"fdi-cleanup-{plan.plan_hash[:40]}"
            )
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "CreateChangeSet") from exc

    def _find_proposal(self, change_set_id: str) -> dict[str, Any] | None:
        token: str | None = None
        for _ in range(20):
            try:
                response = self._clients.context.list_curation_proposals(
                    agentContextId=self._settings.aws_context_agent_context_id, status=PROPOSAL_REVIEW_STATUS, **({"nextToken": token} if token else {})
                )
            except (ClientError, BotoCoreError) as exc:
                raise translate_aws_error(exc, "ListCurationProposals") from exc
            for item in response.get("items", []):
                if item.get("changeSetId") == change_set_id:
                    return item
            token = response.get("nextToken")
            if not token:
                return None
        return None

    def _compare_operations(self, change_set_id: str, expected: set[str]) -> str | None:
        """Every operation of the held change set must be a `delete` of one planned node, and all of them must be there."""
        seen: list[str] = []
        token: str | None = None
        for _ in range(50):
            try:
                response = self._clients.context.list_change_set_operations(
                    agentContextId=self._settings.aws_context_agent_context_id, changeSetId=change_set_id, **({"nextToken": token} if token else {})
                )
            except (ClientError, BotoCoreError) as exc:
                raise translate_aws_error(exc, "ListChangeSetOperations") from exc
            for operation in response.get("items", []):
                if set(operation) != {"delete"}:
                    return f"The change set contains an operation that is not a delete ({', '.join(sorted(operation))})."
                entity = operation["delete"].get("entity") or {}
                if set(entity) != {"nodeId"}:
                    return "The change set deletes something other than a node."
                seen.append(entity["nodeId"])
            token = response.get("nextToken")
            if not token:
                break
        extra, missing = sorted(set(seen) - expected), sorted(expected - set(seen))
        if len(seen) != len(set(seen)):
            return "The change set names a node twice."
        if extra:
            return f"The change set deletes {len(extra)} node(s) that are not in the plan, for example {extra[0][:70]}."
        if missing:
            return f"The change set lacks {len(missing)} node(s) of the plan."
        return None

    def _reject_proposal(self, plan_id: str, proposal: dict[str, Any]) -> None:
        request: dict[str, Any] = {"agentContextId": self._settings.aws_context_agent_context_id, "curationProposalId": proposal["id"]}
        if proposal.get("revisionId"):
            request["revisionId"] = proposal["revisionId"]
        try:
            self._clients.context.reject_curation_proposal(**request)
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "RejectCurationProposal") from exc

    def _write_backup(self, plan: CleanupPlan, ledger: GraphLedger) -> tuple[Path, str]:
        """Everything needed to restore the nodes (their typed properties) and the relationships that go with them."""
        directory = Path(self._settings.graph_backup_dir)
        directory = directory if directory.is_absolute() else BACKEND_DIR / directory
        directory.mkdir(parents=True, exist_ok=True)
        ids = {item.node_id for item in plan.to_delete}
        body = {
            "plan_id": plan.plan_id, "plan_hash": plan.plan_hash, "created_at": _now(), "agent_context_id": plan.agent_context_id,
            "note": "Typed properties as AWS Context returned them. To restore, send each node as a `put` operation with these properties.",
            "nodes": [
                {"node_id": node_id, "properties": ledger.nodes[node_id].raw_properties, "generated_by": sorted(ledger.nodes[node_id].generated_by), "first_change_set": ledger.nodes[node_id].first_change_set}
                for node_id in sorted(ids)
            ],
            "edges": [{"from": e.source, "to": e.target, "edge_type": e.edge_type} for e in ledger.edges.values() if e.source in ids or e.target in ids],
            "retained": [{"node_id": i.node_id, "reason_code": i.reason_code.value} for i in plan.to_retain],
        }
        payload = json.dumps(body, indent=1, sort_keys=True, default=str).encode("utf-8")
        digest = hashlib.sha256(payload).hexdigest()
        path = directory / f"graph-backup-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{plan.plan_hash[:12]}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(payload)
        os.replace(temporary, path)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValidationFailed("The backup file could not be verified after writing, so nothing was sent.", details={"reason": "backup_unverified"})
        return path, digest

    def _await_and_verify(self, plan_id: str, change_set_id: str) -> None:
        deadline = self._monotonic() + self._settings.context_verification_timeout_seconds
        while True:
            try:
                status = str(self._clients.context.get_change_set(agentContextId=self._settings.aws_context_agent_context_id, changeSetId=change_set_id).get("status"))
            except (ClientError, BotoCoreError) as exc:
                status = "UNKNOWN"
                self._event(plan_id, "poll_error", None, translate_aws_error(exc, "GetChangeSet").code)
            if status == "PUBLISHED":
                break
            if status in ("FAILED", "SUPPRESSED"):
                self._store.update_plan(plan_id, status=CleanupStatus.FAILED.value, error_code="change_set_" + status.lower(), error_message=f"AWS Context ended the change set as {status}. Nothing else was changed.")
                self._event(plan_id, "apply_failed", CleanupStatus.FAILED.value, status)
                return
            if self._monotonic() >= deadline:
                self._event(plan_id, "apply_timeout", CleanupStatus.PUBLISHING.value, f"Still {status}. Use verify later; nothing was repeated.")
                return
            self._sleep(APPLY_POLL_SECONDS)
        self._verify(plan_id)

    def _verify(self, plan_id: str) -> None:
        plan = self._store.get_plan(plan_id)
        try:
            ledger = self._ledger()
            ids = {item.node_id for item in plan.to_delete}
            still = sorted(i for i in ids if i in ledger.nodes)
            kept_missing = sorted(i.node_id for i in plan.to_retain if i.node_id not in ledger.nodes)
            after = self._preserved(plan.preserved.other_system_nodes)
            problems: list[str] = []
            if still:
                problems.append(f"{len(still)} planned node(s) are still in the graph.")
            if kept_missing:
                problems.append(f"{len(kept_missing)} node(s) that should have been kept are missing, for example {kept_missing[0][:60]}.")
            if after.model_dump() != plan.preserved.model_dump():
                problems.append(f"The ontology counts changed: {plan.preserved.model_dump()} -> {after.model_dump()}.")
        except AppError as exc:
            self._event(plan_id, "verify_error", None, f"{exc.code}: {exc.message}")
            return  # stays as it was: verify can be run again
        if problems:
            self._store.update_plan(plan_id, status=CleanupStatus.FAILED.value, error_code="verification_failed", error_message=" ".join(problems))
            self._event(plan_id, "verification_failed", CleanupStatus.FAILED.value, " ".join(problems))
            return
        if plan.error_code == "applied_without_review":
            self._store.update_plan(plan_id, status=CleanupStatus.VERIFIED.value)  # the warning stays on the record
        else:
            self._store.update_plan(plan_id, status=CleanupStatus.VERIFIED.value, error_code=None, error_message=None)
        self._event(plan_id, "verified", CleanupStatus.VERIFIED.value, "The nodes are gone; every kept node and the ontology are unchanged.")
        if plan.operation_id and self.on_verified:
            self.on_verified(plan.operation_id)
