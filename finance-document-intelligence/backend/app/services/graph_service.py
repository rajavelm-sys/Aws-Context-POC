"""Graph formatting.

Turns AWS Context entities and relationships into ``GraphResponse`` nodes and edges without adding,
merging or inferring anything. Duplicate-looking entities (for example a supplier extracted several
times) are returned as AWS Context returns them.

Flow (see ``app/aws/context_service.py`` for why):
1. Read the agent context and the node types defined by its ontology. Unfiltered searches then reveal the
   node types the ontology does not list (ontology classes and properties, the API node, the retrieval
   instruction), so the graph holds the same nodes the AWS Context console shows.
2. Search each node type (plus the knowledge-base DOCUMENT type) in parallel, with a ``nodeType`` filter.
3. Traverse from every node found, in parallel, to collect the edges and any neighbours the searches did
   not return (for example ``canonical:`` nodes), then traverse those neighbours too, until no new node
   appears.
4. Format. Ontology types with no extracted entity are listed with a count of 0.
"""

from __future__ import annotations

import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.aws.context_service import ContextEdge, ContextNode, ContextService, SearchOutcome, TraverseOutcome
from app.schemas.graph import GraphEdge, GraphNode, GraphOntology, GraphResponse
from app.utils.cache import TTLCache
from app.utils.exceptions import AppError

logger = logging.getLogger("finance_intelligence.graph")

# Service-defined node type for the documents of a knowledge-base connection (seen in Milestone 2).
KB_DOCUMENT_NODE_TYPE = "AWS::BEDROCK_KNOWLEDGE_BASE::DOCUMENT"
_KEEP_UPPER = {"API", "ID", "URL", "KB"}
ONTOLOGY_SCHEMA_PREFIX = "ontology-schema:"
# Traversal runs until no new node appears; this only stops a runaway loop and is reported as truncation.
MAX_TRAVERSAL_ROUNDS = 5


def short_label(raw: str | None) -> str | None:
    """'CUSTOM::AWS_..._OI_ab12::V::PAYMENT_POLICY' -> 'Payment Policy'. 'SAME_AS' -> 'Same As'."""
    if not raw:
        return None
    last = re.split(r"::", str(raw))[-1]
    words = [w for w in last.split("_") if w]
    return " ".join(w if w.upper() in _KEEP_UPPER else w.capitalize() for w in words) or str(raw)


def node_name(node_id: str, properties: dict[str, Any]) -> str | None:
    """The node's own ``name``; for ontology-schema nodes the term it defines; else ``None`` (never invented)."""
    name = properties.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    if node_id.startswith(ONTOLOGY_SCHEMA_PREFIX) and "#" in node_id:
        term = node_id.rsplit("#", 1)[-1].strip()  # 'Invoice' for a class, 'Invoice/invoiceNumber' for a property
        if term:
            return term
    for key in ("classLabel", "retrievalInstructionId"):
        value = properties.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def ontologies_of(agent_context: dict[str, Any]) -> list[GraphOntology]:
    """The ontologies the Agent Context is mapped to, each once, in the order AWS Context lists them."""
    found: dict[str, GraphOntology] = {}
    for mapping in agent_context.get("connectionMappings") or []:
        for item in (mapping or {}).get("ontologyMappings") or []:
            arn = (item or {}).get("ontologyId")
            if isinstance(arn, str) and arn and arn not in found:
                found[arn] = GraphOntology(id=arn.rsplit("/", 1)[-1], arn=arn)
    return list(found.values())


class GraphService:
    def __init__(
        self,
        context: ContextService,
        *,
        cache: TTLCache[str, GraphResponse] | None = None,
        max_workers: int = 8,
        readiness: Any = None,
    ) -> None:
        self._context = context
        self._readiness = readiness  # optional ContextReadinessService: explains an empty graph
        self._cache: TTLCache[str, GraphResponse] = cache if cache is not None else TTLCache(120)
        self._max_workers = max_workers
        # Single flight: a graph build reads AWS Context for about 25 s. Requests that arrive while one runs wait for it and
        # share its result instead of starting their own (see get_graph).
        self._build_lock = threading.Lock()
        self._builds_finished = 0
        self._last_build: GraphResponse | None = None

    # ------------------------------------------------------------------ #
    def get_graph(self, refresh: bool = False) -> GraphResponse:
        if not refresh:
            cached = self._cache.get("graph")
            if cached is not None:
                return cached.model_copy(deep=True)
        # A build that FINISHES after this request arrived is at least as fresh as one this request would start, so it is
        # shared, also for refresh=true. Only one build runs at a time; a failed build shares nothing (the next waiter
        # builds again).
        ticket = self._builds_finished
        with self._build_lock:
            if self._builds_finished > ticket and self._last_build is not None:
                return self._last_build.model_copy(deep=True)
            if not refresh:
                cached = self._cache.get("graph")
                if cached is not None:
                    return cached.model_copy(deep=True)
            graph = self._build()
            if graph.complete:  # never cache a graph that may be missing data
                self._cache.set("graph", graph)
            self._last_build = graph
            self._builds_finished += 1
        return graph.model_copy(deep=True)

    # ------------------------------------------------------------------ #
    def _build(self) -> GraphResponse:
        context = self._context
        agent_context = context.get_agent_context()
        notes: list[str] = []
        if agent_context.get("status") != "ACTIVE":
            notes.append(f"The agent context status is {agent_context.get('status')}, not ACTIVE.")

        ontology_types = context.ontology_node_types(agent_context)
        search_types = list(ontology_types)
        if KB_DOCUMENT_NODE_TYPE not in search_types:
            search_types.append(KB_DOCUMENT_NODE_TYPE)

        truncated = False
        incomplete = False

        # 1b. node types the ontology does not list (ontology classes and properties, the API node...)
        try:
            discovered, discovery_truncated = context.discover_node_types()
            truncated |= discovery_truncated
            for node_type in discovered:
                if node_type not in search_types:
                    search_types.append(node_type)
        except AppError as exc:
            incomplete = True
            notes.append(f"Node types outside the ontology could not be discovered ({exc.message}); the graph may miss them.")

        # 2. search every node type
        def search(node_type: str) -> tuple[str, SearchOutcome | AppError]:
            try:
                return node_type, context.search_nodes_of_type(node_type, (short_label(node_type) or "entity").lower())
            except AppError as exc:
                return node_type, exc

        with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
            searched = list(pool.map(search, search_types))

        nodes: dict[str, ContextNode] = {}
        failed_types: list[str] = []
        errors: list[AppError] = []
        for node_type, outcome in searched:
            if isinstance(outcome, AppError):
                failed_types.append(short_label(node_type) or node_type)
                errors.append(outcome)
                continue
            truncated |= outcome.truncated
            for node in outcome.nodes:
                nodes.setdefault(node.id, node)
        if errors and len(errors) == len(searched):
            raise errors[0]  # nothing could be read at all (credentials, permissions...): surface it
        if failed_types:
            incomplete = True
            notes.append(f"These node types could not be searched: {', '.join(sorted(failed_types))}.")

        # 3. traverse from every node found, then from every neighbour that was not found by search, until a
        #    round brings in no new node (or the round limit is reached, which is reported as truncation)
        def traverse(node_id: str) -> tuple[str, TraverseOutcome | AppError]:
            try:
                return node_id, context.traverse(node_id)
            except AppError as exc:
                return node_id, exc

        edges: dict[tuple[str, str, str | None], ContextEdge] = {}
        failed_nodes = 0
        traversed_count = 0
        traversed_ids: set[str] = set()
        frontier = list(nodes)
        rounds = 0
        while frontier:
            if rounds == MAX_TRAVERSAL_ROUNDS:
                truncated = True
                break
            rounds += 1
            traversed_ids.update(frontier)
            with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
                traversed = list(pool.map(traverse, frontier))
            traversed_count += len(traversed)
            next_frontier: list[str] = []
            for node_id, outcome in traversed:
                if isinstance(outcome, AppError):
                    failed_nodes += 1
                    continue
                truncated |= outcome.truncated
                for neighbor in outcome.neighbors:
                    if neighbor.id not in nodes:
                        nodes[neighbor.id] = neighbor
                    if neighbor.id not in traversed_ids and neighbor.id not in next_frontier:
                        next_frontier.append(neighbor.id)
                for edge in outcome.edges:
                    edges.setdefault((edge.source, edge.target, edge.type), edge)
            frontier = next_frontier
        if failed_nodes:
            incomplete = True
            notes.append(f"Relationships could not be read for {failed_nodes} of {traversed_count} nodes.")
        if truncated:
            notes.append("A search or traversal hit a result limit, so the graph may not include every entity or relationship.")

        # 4. format
        graph_nodes = [self._format_node(n) for n in nodes.values()]
        graph_nodes.sort(key=lambda n: ((n.type_label or ""), (n.name or "").lower(), n.id))
        graph_edges = [self._format_edge(e) for e in edges.values()]
        graph_edges.sort(key=lambda e: (e.source, e.target, e.type or ""))

        # A type whose search failed is unknown, not empty: it gets no zero-fill and is not called out as
        # "no entities". (Nodes of that type that were reached by traversal are still counted as returned.)
        failed_labels = set(failed_types)
        ontology_labels = [short_label(raw) or raw for raw in ontology_types]
        searched_labels = [label for label in ontology_labels if label not in failed_labels]

        counts: dict[str, int] = {label: 0 for label in searched_labels}
        for node in graph_nodes:
            label = node.type_label or "Unknown"
            counts[label] = counts.get(label, 0) + 1

        empty = sorted(label for label in searched_labels if counts.get(label, 0) == 0)
        if empty:
            scope = "ontology node types" if len(searched_labels) == len(ontology_labels) else "ontology node types that could be searched"
            notes.append(f"No entities were extracted for {len(empty)} of {len(searched_labels)} {scope}: {', '.join(empty)}.")
        if not graph_nodes:
            notes.append("The agent context returned no nodes.")
            reason = self._why_empty()
            if reason:
                notes.insert(0, reason)

        return GraphResponse(
            agent_context_id=context.agent_context_id,
            ontologies=ontologies_of(agent_context),
            nodes=graph_nodes,
            edges=graph_edges,
            node_type_counts=dict(sorted(counts.items())),
            truncated=truncated,
            complete=not (incomplete or truncated),
            notes=notes,
        )

    def _why_empty(self) -> str | None:
        """For an empty graph: the readiness message when the context is not ready (nothing ingested yet, wrong id...), else None."""
        if self._readiness is None:
            return None
        try:
            readiness = self._readiness.check()
        except AppError:
            return None
        return None if readiness.ready else readiness.message

    # ------------------------------------------------------------------ #
    @staticmethod
    def _format_node(node: ContextNode) -> GraphNode:
        raw_type = node.properties.get("nodeType")
        raw_type = raw_type if isinstance(raw_type, str) else None
        return GraphNode(
            id=node.id,
            name=node_name(node.id, node.properties),
            type=raw_type,
            type_label=short_label(raw_type),
            properties=node.properties,
        )

    @staticmethod
    def _format_edge(edge: ContextEdge) -> GraphEdge:
        properties = {k: v for k, v in edge.properties.items() if k != "edgeType"}  # the type is exposed as `type`
        return GraphEdge(
            id=f"{edge.source}|{edge.target}|{edge.type or ''}",
            source=edge.source,
            target=edge.target,
            type=edge.type,
            type_label=short_label(edge.type),
            properties=properties,
        )
