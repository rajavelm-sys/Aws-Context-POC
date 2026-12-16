"""Side-by-side comparison models: the Bedrock Knowledge Base and AWS Context answer the same question.

Both pipelines return the same ``PipelineResult`` shape so the screen can show them next to each other, but the
two AWS services keep their own vocabulary where it differs: the Knowledge Base returns text chunks, AWS Context
returns graph nodes, edges and documents. Nothing here ranks the two systems.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.document import SourceReference
from app.utils.validators import MAX_QUESTION_LENGTH

Pipeline = Literal["knowledge_base", "aws_context"]
PIPELINES: tuple[Pipeline, ...] = ("knowledge_base", "aws_context")

RetrievalStatus = Literal[
    "answered_with_citations",
    "answered_without_citations",
    "no_relevant_information",
    "error",
]

# Ids of conversations and turns are generated here; a client-supplied one must match this before it is used.
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def valid_id(value: str) -> bool:
    return bool(ID_PATTERN.fullmatch(value))


class RetrievedItem(BaseModel):
    """One thing a pipeline retrieved: a text chunk (Knowledge Base) or a node, edge or document (AWS Context)."""

    index: int
    item_type: Literal["chunk", "node", "edge", "document"]
    cited: bool = Field(default=False, description="True when a citation of the answer points at this item.")
    text: str | None = None
    summary: str | None = None
    node_id: str | None = None
    node_type: str | None = None
    edge_from: str | None = None
    edge_to: str | None = None
    edge_type: str | None = None
    aws_document_id: str | None = Field(default=None, description="The document id exactly as AWS returned it.")
    source: SourceReference | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class CitationReference(BaseModel):
    kind: Literal["chunk", "node", "edge", "document"]
    result_index: int | None = Field(default=None, description="Index into the retrieved items, when it can be resolved.")
    node_id: str | None = None
    edge_from: str | None = None
    edge_to: str | None = None
    aws_document_id: str | None = None
    source: SourceReference | None = None


class ComparisonCitation(BaseModel):
    answer_span: str | None = None
    span_start: int | None = None
    span_end: int | None = Field(default=None, description="Exclusive end offset into the answer.")
    references: list[CitationReference] = Field(default_factory=list)


class ContextGraphNode(BaseModel):
    id: str
    node_type: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class ContextGraphEdge(BaseModel):
    source: str
    target: str
    type: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class DocumentReference(BaseModel):
    aws_document_id: str
    source: SourceReference | None = None


class PipelineError(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class PipelineResult(BaseModel):
    pipeline: Pipeline
    status: Literal["success", "error"]
    answer: str | None = None
    retrieval_status: RetrievalStatus
    message: str | None = None
    elapsed_ms: int = Field(ge=0, description="Wall-clock time of this pipeline's AWS call, measured on its own.")
    sources: list[SourceReference] = Field(default_factory=list, description="De-duplicated documents the answer cites.")
    retrieved: list[RetrievedItem] = Field(default_factory=list)
    citations: list[ComparisonCitation] = Field(default_factory=list)
    trace: list[dict[str, Any]] = Field(default_factory=list)
    graph_nodes: list[ContextGraphNode] = Field(default_factory=list)
    graph_edges: list[ContextGraphEdge] = Field(default_factory=list)
    document_references: list[DocumentReference] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: PipelineError | None = None
    history_turns_sent: int = Field(default=0, description="Earlier question/answer pairs sent with the question.")
    session_id: str | None = Field(default=None, description="AWS Context session id (the conversation id).")


class ComparisonTurn(BaseModel):
    turn_id: str
    conversation_id: str
    seq: int
    question: str
    created_at: str
    knowledge_base: PipelineResult | None = Field(default=None, description="None only when the turn never completed.")
    aws_context: PipelineResult | None = None


class ConversationSummary(BaseModel):
    conversation_id: str
    title: str
    created_at: str
    updated_at: str
    turn_count: int


class Conversation(BaseModel):
    conversation_id: str
    title: str
    created_at: str
    updated_at: str
    turns: list[ComparisonTurn]


class ConversationList(BaseModel):
    conversations: list[ConversationSummary]


class CompareRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)
    conversation_id: str | None = Field(default=None, description="Omit to start a new conversation.")

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question must not be blank")
        return value

    @field_validator("conversation_id")
    @classmethod
    def _valid_conversation_id(cls, value: str | None) -> str | None:
        if value is not None and not valid_id(value):
            raise ValueError("conversation_id is not valid")
        return value
