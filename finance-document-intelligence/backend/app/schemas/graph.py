"""AWS Context graph models.

Nodes and edges mirror what the existing Agent Context returns. Properties are
passed through as-is (typed values unwrapped); missing properties are simply absent.
No relationship is ever synthesised by the backend.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class GraphNode(BaseModel):
    id: str
    name: str | None = None
    type: str | None = Field(default=None, description="The node type exactly as AWS Context reports it.")
    type_label: str | None = Field(default=None, description="A readable form of the type, for display.")
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    id: str = Field(description="Composite of source, target and type. AWS Context edges have no id of their own.")
    source: str
    target: str
    type: str | None = Field(default=None, description="The edge type exactly as AWS Context reports it.")
    type_label: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphOntology(BaseModel):
    """An ontology the Agent Context is mapped to (read from GetAgentContext)."""

    id: str = Field(description="The last part of the ontology ARN, for example `enterprise`.")
    arn: str | None = Field(default=None, description="The ontology ARN exactly as AWS Context reports it.")


class GraphResponse(BaseModel):
    agent_context_id: str
    ontologies: list[GraphOntology] = Field(
        default_factory=list,
        description="The ontologies the Agent Context is mapped to. Every entity of the graph is described by them. Empty when the "
        "Agent Context has no ontology mapping.",
    )
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    node_type_counts: dict[str, int] = Field(
        default_factory=dict,
        description="Number of returned nodes per readable type. Every ontology node type that could be "
        "searched is listed, with 0 when no entity of that type was extracted. A type whose search failed "
        "is left out (its count is unknown, not 0) unless some of its nodes were returned by traversal, "
        "in which case the count is only a lower bound. See `complete` and `notes`.",
    )
    truncated: bool = Field(
        default=False, description="True when a search or traversal result limit stopped retrieval."
    )
    complete: bool = Field(
        default=True,
        description="False when any read failed or a limit was hit, so the graph may be missing data.",
    )
    notes: list[str] = Field(default_factory=list)
