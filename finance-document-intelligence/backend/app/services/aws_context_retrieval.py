"""Retrieval through AWS Context: ``context`` client, ``agentic_retrieve_stream``.

This module only talks to the AWS Context service with the configured Agent Context. It never calls the Bedrock
Knowledge Base API and never falls back to it: if AWS Context fails, the failure is returned as this pipeline's error.

Request format (differs from the Knowledge Base): ``messages`` is a list of ``{"role": "USER" | "ASSISTANT",
"content": "<plain string>"}``, and ``sessionId`` groups the turns of one conversation. ``analysisConfiguration.emitTrace``
is ``DISABLED`` so AWS stores nothing about the call; trace events still stream back and are shown.
"""

from __future__ import annotations

import time
import urllib.parse
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from app.aws.aws_clients import AwsClients
from app.aws.context_service import unwrap_properties
from app.config import Settings
from app.services.context_readiness import ContextReadinessService
from app.schemas.comparison import (
    CitationReference,
    ComparisonCitation,
    DocumentReference,
    ContextGraphEdge,
    ContextGraphNode,
    PipelineResult,
    RetrievedItem,
)
from app.schemas.document import SourceReference
from app.services.retrieval_common import (
    NO_CITATION_MESSAGE,
    NO_INFORMATION_MESSAGE,
    answer_span,
    error_result,
    limit_text,
    redact_deep,
    trimmed_answer,
)
from app.utils.exceptions import AwsServiceUnavailable, ValidationFailed, translate_aws_error
from app.utils.validators import encode_document_id, validate_document_key

# Upper bound of the agent's planning/retrieval rounds (the service allows 2 to 50 and defaults to 30).
MAX_ITERATIONS = 10


class AwsContextRetrieval:
    pipeline = "aws_context"

    def __init__(self, clients: AwsClients, settings: Settings, readiness: ContextReadinessService | None = None) -> None:
        self._clients = clients
        self._settings = settings
        self._readiness = readiness

    def retrieve(self, question: str, history: list[tuple[str, str]], conversation_id: str) -> PipelineResult:
        started = time.perf_counter()
        try:
            if self._readiness is not None:
                self._readiness.require_ready()  # a context that cannot answer says why, instead of an empty answer
            final, trace = self._call(question, history, conversation_id)
        except Exception as exc:  # noqa: BLE001 - reported as this pipeline's own error, never raised
            elapsed = round((time.perf_counter() - started) * 1000)
            return error_result("aws_context", exc, elapsed, history_turns_sent=len(history))
        elapsed = round((time.perf_counter() - started) * 1000)
        try:
            return self._build(final, trace, elapsed, len(history), conversation_id)
        except Exception as exc:  # noqa: BLE001
            return error_result("aws_context", exc, elapsed, history_turns_sent=len(history))

    # ------------------------------------------------------------------ #
    def _call(self, question: str, history: list[tuple[str, str]], conversation_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        messages: list[dict[str, str]] = []
        for user_text, assistant_text in history:
            messages.append({"role": "USER", "content": user_text})
            messages.append({"role": "ASSISTANT", "content": assistant_text})
        messages.append({"role": "USER", "content": question})

        final: dict[str, Any] | None = None
        trace: list[dict[str, Any]] = []
        try:
            response = self._clients.context.agentic_retrieve_stream(
                agentContextId=self._settings.aws_context_agent_context_id,
                messages=messages,
                sessionId=conversation_id,
                analysisConfiguration={"emitTrace": "DISABLED"},
                retrievalConfiguration={"maxIterations": MAX_ITERATIONS},
            )
            stream = response["stream"]
            try:
                for event in stream:
                    if "result" in event:
                        final = event["result"]
                    elif "traceEvent" in event:
                        trace.append(_compact_trace(event["traceEvent"]))
            finally:
                close = getattr(stream, "close", None)
                if callable(close):
                    close()
        except (ClientError, BotoCoreError) as exc:  # EventStreamError is a ClientError
            raise translate_aws_error(exc, "AgenticRetrieveStream") from exc
        if final is None:
            raise AwsServiceUnavailable(
                "The AWS Context retrieval stream ended without a result.", details={"operation": "AgenticRetrieveStream"}
            )
        return final, trace

    # ------------------------------------------------------------------ #
    def _build(self, final: dict[str, Any], trace: list[dict[str, Any]], elapsed_ms: int, history_turns: int, conversation_id: str) -> PipelineResult:
        answer_text, shift = trimmed_answer(final.get("answer") if isinstance(final.get("answer"), str) else None)
        warnings: list[str] = []

        retrieved: list[RetrievedItem] = []
        nodes: dict[str, ContextGraphNode] = {}
        edges: dict[tuple[str, str, str | None], ContextGraphEdge] = {}
        documents: dict[str, DocumentReference] = {}

        for index, raw in enumerate(final.get("retrievedContext", []) or []):
            properties = redact_deep(unwrap_properties(raw.get("properties")))
            entity = raw.get("entityType")
            content = raw.get("content") or {}
            text = limit_text(content.get("text"))
            document_id = raw.get("documentId") if isinstance(raw.get("documentId"), str) else None
            source = self._document_source(document_id) if document_id else None
            item = RetrievedItem(
                index=index,
                item_type={"NODE": "node", "EDGE": "edge", "DOCUMENT": "document"}.get(entity, "node"),
                text=text,
                summary=limit_text(raw.get("summary")),
                aws_document_id=document_id,
                source=source,
                properties=properties,
            )
            if entity == "EDGE":
                edge_id = raw.get("edgeId") or {}
                item.edge_from, item.edge_to = edge_id.get("from"), edge_id.get("to")
                edge_type = properties.get("edgeType")
                item.edge_type = edge_type if isinstance(edge_type, str) else None
                if item.edge_from and item.edge_to:
                    edges.setdefault((item.edge_from, item.edge_to, item.edge_type), ContextGraphEdge(
                        source=item.edge_from, target=item.edge_to, type=item.edge_type, properties=properties))
            elif entity == "NODE" or raw.get("nodeId"):
                item.node_id = raw.get("nodeId")
                node_type = properties.get("nodeType")
                item.node_type = node_type if isinstance(node_type, str) else None
                if item.node_id:
                    nodes.setdefault(item.node_id, ContextGraphNode(id=item.node_id, node_type=item.node_type, properties=properties))
            if document_id:
                documents.setdefault(document_id, DocumentReference(aws_document_id=document_id, source=source))
            retrieved.append(item)

        # Citations: each reference names a node, an edge or a document. Resolve it to a retrieved item when possible.
        citations: list[ComparisonCitation] = []
        sources: dict[str, SourceReference] = {}
        for raw in final.get("citations", []) or []:
            references: list[CitationReference] = []
            for ref in raw.get("references", []) or []:
                reference = self._reference(ref, retrieved, documents, warnings)
                if reference is None:
                    continue
                references.append(reference)
                if reference.result_index is not None:
                    retrieved[reference.result_index].cited = True
                if reference.source is not None:
                    identity = reference.source.s3_key or reference.source.document_name or reference.aws_document_id or ""
                    sources.setdefault(identity, reference.source)
            if references:
                span, start, end = answer_span(answer_text, raw.get("startIndex"), raw.get("endIndex"), shift)
                citations.append(ComparisonCitation(answer_span=span, span_start=start, span_end=end, references=references))

        # A cited node or edge that was retrieved from a document makes that document a source as well.
        for item in retrieved:
            if item.cited and item.source is not None:
                identity = item.source.s3_key or item.source.document_name or item.aws_document_id or ""
                sources.setdefault(identity, item.source)

        if not answer_text:
            status, message = "no_relevant_information", NO_INFORMATION_MESSAGE
        elif citations:
            status, message = "answered_with_citations", None
        else:
            status, message = "answered_without_citations", NO_CITATION_MESSAGE
        return PipelineResult(
            pipeline="aws_context",
            status="success",
            answer=answer_text or None,
            retrieval_status=status,
            message=message,
            elapsed_ms=elapsed_ms,
            sources=list(sources.values()),
            retrieved=retrieved,
            citations=citations,
            trace=redact_deep(trace),
            graph_nodes=list(nodes.values()),
            graph_edges=list(edges.values()),
            document_references=list(documents.values()),
            warnings=warnings,
            history_turns_sent=history_turns,
            session_id=conversation_id,
        )

    def _reference(
        self, ref: dict[str, Any], retrieved: list[RetrievedItem], documents: dict[str, DocumentReference], warnings: list[str]
    ) -> CitationReference | None:
        edge_id = ref.get("edgeId")
        node_id = ref.get("nodeId")
        document_id = ref.get("documentId")
        if isinstance(edge_id, dict) and edge_id.get("from") and edge_id.get("to"):
            index = next(
                (i.index for i in retrieved if i.item_type == "edge" and (i.edge_from, i.edge_to) == (edge_id["from"], edge_id["to"])),
                None,
            )
            if index is None:
                warnings.append("A citation points at an edge that was not in the retrieved context.")
            source = retrieved[index].source if index is not None else None
            return CitationReference(kind="edge", result_index=index, edge_from=edge_id["from"], edge_to=edge_id["to"], source=source)
        if isinstance(node_id, str) and node_id:
            index = next((i.index for i in retrieved if i.item_type == "node" and i.node_id == node_id), None)
            if index is None:
                warnings.append("A citation points at a node that was not in the retrieved context.")
            source = retrieved[index].source if index is not None else None
            return CitationReference(kind="node", result_index=index, node_id=node_id, source=source)
        if isinstance(document_id, str) and document_id:
            index = next((i.index for i in retrieved if i.aws_document_id == document_id and i.item_type == "document"), None)
            if index is None:
                index = next((i.index for i in retrieved if i.aws_document_id == document_id), None)
            source = self._document_source(document_id)
            documents.setdefault(document_id, DocumentReference(aws_document_id=document_id, source=source))
            return CitationReference(kind="document", result_index=index, aws_document_id=document_id, source=source)
        warnings.append("A citation reference had no node, edge or document id.")
        return None

    def _document_source(self, aws_document_id: str) -> SourceReference:
        """A source reference for a document id. The S3 key is only set when the id is an object in the configured prefix."""
        key: str | None = None
        parsed = urllib.parse.urlparse(aws_document_id)
        if parsed.scheme == "s3" and parsed.netloc == self._settings.s3_bucket_name:
            try:
                key = validate_document_key(urllib.parse.unquote(parsed.path.lstrip("/")), self._settings.s3_prefix)
            except ValidationFailed:
                key = None
        if key:
            return SourceReference(
                document_id=encode_document_id(key),
                document_name=key.rsplit("/", 1)[-1],
                s3_key=key,
                s3_uri=f"s3://{self._settings.s3_bucket_name}/{key}",
            )
        return SourceReference(document_name=aws_document_id.rsplit("/", 1)[-1] or aws_document_id)


def _compact_trace(event: dict[str, Any]) -> dict[str, Any]:
    attributes = event.get("attributes") or {}
    occurred = event.get("occurredAt")
    return {
        "id": event.get("id"),
        "occurred_at": occurred.isoformat() if hasattr(occurred, "isoformat") else occurred,
        "step": attributes.get("step"),
        "status": attributes.get("status"),
        "message": attributes.get("message"),
        "queries": [a.get("inputQuery") for a in attributes.get("actions", []) or [] if a.get("inputQuery")],
        "warnings": [w.get("message") for w in attributes.get("warnings", []) or [] if w.get("message")],
        "failures": [f.get("message") for f in attributes.get("failures", []) or [] if f.get("message")],
    }
