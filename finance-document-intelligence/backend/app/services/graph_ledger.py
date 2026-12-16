"""A read-only ledger of the AWS Context graph, replayed from its published change sets.

Why this exists: AWS Context has no "list all nodes" call. When a Document node is deleted the entities that hung off it lose their
only relationship, and a search plus traversal can no longer reach them even though they are still stored (found on 15 December
2026: the console showed 144 entities, a search-and-traverse read 116). The change-set history still records every node and edge
that was written, by whom (``generatedBy``) and when, so replaying the PUBLISHED change sets in order gives the nodes and edges
that exist, with their provenance. Only ``ListChangeSets`` and ``ListChangeSetOperations`` are used.

Limits, stated plainly: the ledger is an inference from the history, not a read of the store. It cannot see nodes that were never
written through a change set, and it does not model access control. The planner therefore cross-checks every node it would
delete against a live traversal, and keeps the node when the two disagree.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from app.aws.aws_clients import AwsClients
from app.aws.context_service import unwrap_properties
from app.utils.exceptions import translate_aws_error

CHANGE_SET_STATUSES = ("PUBLISHED", "PENDING", "DRAFT", "AUTHORIZED")
IN_FLIGHT = ("PENDING", "DRAFT", "AUTHORIZED")
MAX_CHANGE_SETS = 500
MAX_OPERATION_PAGES = 200
DOCUMENT_PREFIX = "document:"


@dataclass
class LedgerNode:
    node_id: str
    raw_properties: dict[str, Any] = field(default_factory=dict)  # as the service returned them (typed unions): enough to restore the node
    generated_by: set[str] = field(default_factory=set)
    first_change_set: str | None = None
    first_written_at: str | None = None

    @property
    def properties(self) -> dict[str, Any]:
        return unwrap_properties(self.raw_properties)

    @property
    def node_type(self) -> str | None:
        value = self.properties.get("nodeType")
        return value if isinstance(value, str) else None


@dataclass(frozen=True)
class LedgerEdge:
    source: str
    target: str
    edge_type: str | None
    raw_properties: tuple[tuple[str, str], ...] = ()


@dataclass
class GraphLedger:
    nodes: dict[str, LedgerNode] = field(default_factory=dict)  # live nodes only
    deleted: set[str] = field(default_factory=set)  # node ids the history deleted (and did not write again later)
    edges: dict[tuple[str, str], LedgerEdge] = field(default_factory=dict)  # every edge the history wrote, including past references
    change_sets_read: int = 0
    in_flight: list[str] = field(default_factory=list)  # ids of change sets that are not final yet

    def edges_of(self, node_id: str) -> list[LedgerEdge]:
        return [edge for edge in self.edges.values() if edge.source == node_id or edge.target == node_id]

    def documents(self) -> dict[str, LedgerNode]:
        return {node_id: node for node_id, node in self.nodes.items() if node_id.startswith(DOCUMENT_PREFIX)}


def document_uri(node_id: str) -> str | None:
    """``document:KB%3ADS%3As3%3A%2F%2Fbucket%2Fkey`` -> ``s3://bucket/key``."""
    if not node_id.startswith(DOCUMENT_PREFIX):
        return None
    parts = urllib.parse.unquote(node_id[len(DOCUMENT_PREFIX):]).split(":", 2)
    return parts[2] if len(parts) == 3 and parts[2].startswith("s3://") else None


def document_key(node_id: str, bucket: str) -> str | None:
    """The S3 key of a Document node, or None for a node of another bucket or an unreadable id."""
    uri = document_uri(node_id)
    head = f"s3://{bucket}/"
    return uri[len(head):] if uri and uri.startswith(head) else None


class LedgerBuilder:
    def __init__(self, clients: AwsClients, agent_context_id: str) -> None:
        self._clients = clients
        self._agent_context_id = agent_context_id

    def _pages(self, call: str, **kwargs: Any) -> list[dict[str, Any]]:
        token: str | None = None
        pages: list[dict[str, Any]] = []
        for _ in range(MAX_OPERATION_PAGES):
            try:
                response = getattr(self._clients.context, call)(**kwargs, **({"nextToken": token} if token else {}))
            except (ClientError, BotoCoreError) as exc:
                raise translate_aws_error(exc, call) from exc
            pages.append(response)
            token = response.get("nextToken")
            if not token:
                break
        return pages

    def build(self) -> GraphLedger:
        change_sets: list[dict[str, Any]] = []
        ledger = GraphLedger()
        for status in CHANGE_SET_STATUSES:
            for page in self._pages("list_change_sets", agentContextId=self._agent_context_id, status=status):
                items = next((value for value in page.values() if isinstance(value, list)), [])
                for item in items:
                    if status == "PUBLISHED":
                        change_sets.append(item)
                    elif status in IN_FLIGHT:
                        ledger.in_flight.append(str(item.get("id")))
        change_sets.sort(key=lambda item: item["createdAt"])
        change_sets = change_sets[-MAX_CHANGE_SETS:]
        for change_set in change_sets:
            for page in self._pages("list_change_set_operations", agentContextId=self._agent_context_id, changeSetId=change_set["id"]):
                for operation in page.get("items", []):
                    self._apply(ledger, change_set, operation)
            ledger.change_sets_read += 1
        return ledger

    @staticmethod
    def _apply(ledger: GraphLedger, change_set: dict[str, Any], operation: dict[str, Any]) -> None:
        kinds = [kind for kind in ("put", "update", "delete") if kind in operation]
        if len(kinds) != 1:
            return
        kind = kinds[0]
        body = operation[kind] or {}
        entity = body.get("entity") or {}
        node_id = entity.get("nodeId")
        generated_by = str(change_set.get("generatedBy") or "UNKNOWN")
        if node_id:
            if kind == "delete":
                ledger.nodes.pop(node_id, None)
                ledger.deleted.add(node_id)
                # The edges are kept on purpose: the history of which document an entity came from is what shows that the entity
                # is an orphan once its Document node is gone. An edge whose end is in `deleted` is a past reference.
                return
            node = ledger.nodes.get(node_id)
            if node is None:
                node = LedgerNode(node_id=node_id, first_change_set=str(change_set["id"]), first_written_at=str(change_set.get("createdAt"))[:19])
                ledger.nodes[node_id] = node
                ledger.deleted.discard(node_id)
            node.raw_properties.update(body.get("properties") or {})
            node.generated_by.add(generated_by)
            return
        edge_id = entity.get("edgeId")
        if isinstance(edge_id, dict) and edge_id.get("from") and edge_id.get("to"):
            key = (str(edge_id["from"]), str(edge_id["to"]))
            if kind == "delete":
                ledger.edges.pop(key, None)
            else:
                properties = unwrap_properties(body.get("properties"))
                ledger.edges[key] = LedgerEdge(key[0], key[1], properties.get("edgeType") if isinstance(properties.get("edgeType"), str) else None)
