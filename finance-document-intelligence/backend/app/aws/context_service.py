"""AWS Context access (read-only).

Only ``GetAgentContext``, ``ListConnections``, ``ListOntologies``, ``GetOntology``,
``SearchAgentContext`` and ``TraverseAgentContext`` are available, and only through the guarded
client in ``app.aws.aws_clients`` (everything else is rejected before it is sent).

How the graph is read (all verified live in Milestone 2)
--------------------------------------------------------
* There is no "list all nodes" operation. ``SearchAgentContext`` needs a query and a
  ``searchType``. Searching with a ``nodeType`` filter returns only data nodes and excludes the
  ontology-schema nodes (``AWS::CONTEXT::ONTOLOGY_*``) that an unfiltered search returns first.
* Page until ``nextToken`` is absent (sparse pages can still carry a token), up to the 5-page cap
  of AUTO/SEMANTIC searches. If page 1 is EMPTY, do not follow its token: the service rejects it
  with ``ValidationException: Invalid nextToken``.
* Edges are only available through ``TraverseAgentContext``. An edge has no id: it is
  ``(from, to)`` plus ``properties.edgeType``.
* Property values are typed unions (``{"stringValue": "x"}``) and are unwrapped here.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from app.aws.aws_clients import AwsClients
from app.config import Settings
from app.utils.exceptions import AwsServiceUnavailable, translate_aws_error

logger = logging.getLogger("finance_intelligence.context")

SEARCH_PAGE_SIZE = 50
# The service stops AUTO/SEMANTIC searches after 5 pages; the extra allowance only guards against a loop.
MAX_SEARCH_PAGES = 8
# Generic queries for the unfiltered searches that find node types; the text does not select data, because
# the searches only read the nodeType of what comes back.
DISCOVERY_QUERIES = ("entity", "ontology")
TRAVERSE_PAGE_SIZE = 200
MAX_TRAVERSE_PAGES = 5

_UNION_KEYS = {
    "stringValue", "intValue", "longValue", "boolValue", "floatValue", "doubleValue",
    "stringListValue", "intListValue", "longListValue", "floatListValue", "doubleListValue", "boolListValue",
}


def unwrap_value(value: Any) -> Any:
    """Turn an AWS Context ``AnyValue`` union (``{"stringValue": "x"}``) into a plain value."""
    if isinstance(value, dict) and len(value) == 1:
        (key, inner), = value.items()
        if key in _UNION_KEYS:
            return inner
    return value


def unwrap_properties(properties: dict[str, Any] | None) -> dict[str, Any]:
    return {name: unwrap_value(value) for name, value in (properties or {}).items()}


@dataclass(frozen=True)
class ContextNode:
    id: str
    properties: dict[str, Any]


@dataclass(frozen=True)
class ContextEdge:
    source: str
    target: str
    type: str | None
    properties: dict[str, Any]


@dataclass
class SearchOutcome:
    nodes: list[ContextNode] = field(default_factory=list)
    truncated: bool = False


@dataclass
class TraverseOutcome:
    neighbors: list[ContextNode] = field(default_factory=list)
    edges: list[ContextEdge] = field(default_factory=list)
    truncated: bool = False


@dataclass(frozen=True)
class NodeLookup:
    """Result of a targeted node lookup.

    ``exhaustive`` is False when the search could not rule the node out (page cap reached, or the
    service withheld results that need authorization). A not-found result is only conclusive when it is exhaustive.
    """

    found: bool
    node_id: str | None = None
    exhaustive: bool = True


def equal_filter(key: str, value: str) -> dict[str, Any]:
    return {"equalTo": {"key": key, "value": {"stringValue": value}}}


def _matching_node_id(item: Any, node_type: str, property_name: str, expected: str) -> str | None:
    """The node id when ``item`` is a well-formed node of ``node_type`` whose property equals ``expected``."""
    if not isinstance(item, dict):
        return None
    node_id = item.get("nodeId")
    if not isinstance(node_id, str) or not node_id:
        return None
    if item.get("entityType", "NODE") != "NODE":
        return None
    raw = item.get("properties")
    if not isinstance(raw, dict):
        return None
    properties = unwrap_properties(raw)
    if properties.get("nodeType") != node_type:
        return None
    value = properties.get(property_name)
    if isinstance(value, str) and value == expected:
        return node_id
    return None


class ContextService:
    def __init__(self, clients: AwsClients, settings: Settings) -> None:
        self._clients = clients
        self._settings = settings

    @property
    def agent_context_id(self) -> str:
        return self._settings.aws_context_agent_context_id

    # ------------------------------------------------------------------ #
    # Agent context and ontology
    # ------------------------------------------------------------------ #
    def get_agent_context(self) -> dict[str, Any]:
        try:
            response = self._clients.context.get_agent_context(agentContextId=self.agent_context_id)
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "GetAgentContext") from exc
        response.pop("ResponseMetadata", None)
        return response

    def ontology_node_types(self, agent_context: dict[str, Any]) -> list[str]:
        """Every node type defined by the ontologies mapped to the agent context (full, namespaced names)."""
        ontology_ids: list[str] = []
        for mapping in agent_context.get("connectionMappings", []) or []:
            for ontology in mapping.get("ontologyMappings", []) or []:
                ontology_id = ontology.get("ontologyId")
                if ontology_id and ontology_id not in ontology_ids:
                    ontology_ids.append(ontology_id)

        node_types: list[str] = []
        for ontology_id in ontology_ids:
            try:
                response = self._clients.context.get_ontology(ontologyId=ontology_id)
            except (ClientError, BotoCoreError) as exc:
                raise translate_aws_error(exc, "GetOntology") from exc
            template = response.get("template")
            if not template:
                logger.warning("Ontology %s returned no template; its node types are unknown", ontology_id)
                continue
            try:
                definitions = json.loads(template).get("Ontology", {}).get("NodeTypeDefs", [])
            except ValueError:
                logger.warning("Ontology %s has an unreadable template", ontology_id)
                continue
            for definition in definitions:
                name = definition.get("typeName")
                if name and name not in node_types:
                    node_types.append(name)
        return node_types

    # ------------------------------------------------------------------ #
    # Search
    # ------------------------------------------------------------------ #
    def search_nodes_of_type(self, node_type: str, query: str) -> SearchOutcome:
        """All nodes of one type, following pagination rules verified in Milestone 2."""
        outcome = SearchOutcome()
        seen: set[str] = set()
        token: str | None = None
        for page in range(1, MAX_SEARCH_PAGES + 1):
            request: dict[str, Any] = {
                "agentContextId": self.agent_context_id,
                "query": query,
                "searchType": "AUTO",
                "maxResults": SEARCH_PAGE_SIZE,
                "filter": equal_filter("nodeType", node_type),
            }
            if token:
                request["nextToken"] = token
            try:
                response = self._clients.context.search_agent_context(**request)
            except (ClientError, BotoCoreError) as exc:
                raise translate_aws_error(exc, "SearchAgentContext") from exc

            items = response.get("items", [])
            for item in items:
                node_id = item.get("nodeId")
                if node_id and node_id not in seen:
                    seen.add(node_id)
                    outcome.nodes.append(ContextNode(id=node_id, properties=unwrap_properties(item.get("properties"))))

            token = response.get("nextToken")
            if page == 1 and not items:
                break  # an empty first page's token is rejected by the service
            if not token:
                break
            if page == MAX_SEARCH_PAGES:
                outcome.truncated = True
        return outcome

    def find_node_by_property(self, node_type: str, property_name: str, expected: str, query: str) -> NodeLookup:
        """Find the node of ``node_type`` whose ``property_name`` equals ``expected`` exactly (case-sensitive).

        The search is filtered by ``nodeType`` only; the property is compared here on the unwrapped value,
        so an unrelated node of the same type never matches. Stops at the first match. A response without a
        list of ``items`` is not "node missing": it raises ``AwsServiceUnavailable``.
        """
        token: str | None = None
        exhaustive = True
        for page in range(1, MAX_SEARCH_PAGES + 1):
            request: dict[str, Any] = {
                "agentContextId": self.agent_context_id,
                "query": query,
                "searchType": "AUTO",
                "maxResults": SEARCH_PAGE_SIZE,
                "filter": equal_filter("nodeType", node_type),
            }
            if token:
                request["nextToken"] = token
            try:
                response = self._clients.context.search_agent_context(**request)
            except (ClientError, BotoCoreError) as exc:
                raise translate_aws_error(exc, "SearchAgentContext") from exc
            items = response.get("items") if isinstance(response, dict) else None
            if not isinstance(items, list):
                raise AwsServiceUnavailable(
                    "AWS Context returned a search response without a list of items.",
                    details={"operation": "SearchAgentContext", "reason": "unexpected_response"},
                )
            if response.get("authorizationRequired"):
                exhaustive = False
            for item in items:
                node_id = _matching_node_id(item, node_type, property_name, expected)
                if node_id:
                    return NodeLookup(found=True, node_id=node_id, exhaustive=exhaustive)
            token = response.get("nextToken")
            if page == 1 and not items:
                break  # the token of an empty first page is rejected by the service
            if not token:
                break
            if page == MAX_SEARCH_PAGES:
                exhaustive = False
        return NodeLookup(found=False, exhaustive=exhaustive)

    def discover_node_types(self, queries: tuple[str, ...] = DISCOVERY_QUERIES) -> tuple[list[str], bool]:
        """Node types that unfiltered searches return, for types the ontology does not list.

        The ontology only lists the entity types of the data. The context also holds service-defined nodes
        (ontology classes and properties, the API node, the retrieval instruction...) that only show up in an
        unfiltered search. This reads the ``nodeType`` of every result, so a type is never named in code.
        Returns ``(types, truncated)``. The caller then searches each type with a ``nodeType`` filter, which
        pages the full set of that type.
        """
        found: list[str] = []
        truncated = False
        for query in queries:
            token: str | None = None
            for page in range(1, MAX_SEARCH_PAGES + 1):
                request: dict[str, Any] = {
                    "agentContextId": self.agent_context_id,
                    "query": query,
                    "searchType": "AUTO",
                    "maxResults": SEARCH_PAGE_SIZE,
                }
                if token:
                    request["nextToken"] = token
                try:
                    response = self._clients.context.search_agent_context(**request)
                except (ClientError, BotoCoreError) as exc:
                    raise translate_aws_error(exc, "SearchAgentContext") from exc
                items = response.get("items", [])
                for item in items:
                    node_type = unwrap_value((item.get("properties") or {}).get("nodeType"))
                    if isinstance(node_type, str) and node_type not in found:
                        found.append(node_type)
                token = response.get("nextToken")
                if not items or not token:
                    break
                if page == MAX_SEARCH_PAGES:
                    truncated = True
        return found, truncated

    # ------------------------------------------------------------------ #
    # Traversal
    # ------------------------------------------------------------------ #
    def traverse(self, node_id: str) -> TraverseOutcome:
        """The neighbours of one node (depth 1, both directions) and the edges that connect them."""
        outcome = TraverseOutcome()
        neighbor_ids: set[str] = set()
        edge_keys: set[tuple[str, str, str | None]] = set()
        token: str | None = None
        for page in range(1, MAX_TRAVERSE_PAGES + 1):
            request: dict[str, Any] = {
                "agentContextId": self.agent_context_id,
                "nodeId": node_id,
                "traversalStrategy": {"direction": "BOTH", "maxDepth": 1},
                "maxResults": TRAVERSE_PAGE_SIZE,
            }
            if token:
                request["nextToken"] = token
            try:
                response = self._clients.context.traverse_agent_context(**request)
            except (ClientError, BotoCoreError) as exc:
                raise translate_aws_error(exc, "TraverseAgentContext") from exc

            for item in response.get("items", []):
                neighbor = item["nodeId"]
                if neighbor not in neighbor_ids:
                    neighbor_ids.add(neighbor)
                    outcome.neighbors.append(ContextNode(id=neighbor, properties=unwrap_properties(item.get("properties"))))
                for path_edge in item.get("pathEdges", []):
                    properties = unwrap_properties(path_edge.get("properties"))
                    edge_type = properties.get("edgeType")
                    source, target = path_edge["edgeId"]["from"], path_edge["edgeId"]["to"]
                    key = (source, target, edge_type if isinstance(edge_type, str) else None)
                    if key not in edge_keys:
                        edge_keys.add(key)
                        outcome.edges.append(ContextEdge(source=source, target=target, type=key[2], properties=properties))

            token = response.get("nextToken")
            if not token:
                break
            if page == MAX_TRAVERSE_PAGES:
                outcome.truncated = True
        return outcome
