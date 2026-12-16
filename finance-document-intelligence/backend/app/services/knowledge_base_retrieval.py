"""Retrieval through the Bedrock Knowledge Base (managed): ``bedrock-agent-runtime`` ``AgenticRetrieveStream``.

This module only talks to the Knowledge Base. It never calls AWS Context and never falls back to it. The earlier
conversation is sent in the Bedrock message format (``role`` "user" / "assistant", ``content.text``) together with the
question. ``RetrieveAndGenerate`` is not used: it does not work with a managed knowledge base.
"""

from __future__ import annotations

import time

from app.aws.bedrock_service import BedrockService
from app.schemas.comparison import CitationReference, ComparisonCitation, PipelineResult, RetrievedItem
from app.schemas.document import SourceReference
from app.services.assistant_service import AssistantService
from app.services.retrieval_common import (
    NO_CITATION_MESSAGE,
    NO_INFORMATION_MESSAGE,
    answer_span,
    error_result,
    limit_text,
    redact_deep,
    redact_links,
    trimmed_answer,
)


class KnowledgeBaseRetrieval:
    pipeline = "knowledge_base"

    def __init__(self, bedrock: BedrockService, assistant: AssistantService) -> None:
        self._bedrock = bedrock
        self._assistant = assistant  # only used to turn a retrieved chunk into a source reference

    def retrieve(self, question: str, history: list[tuple[str, str]], conversation_id: str) -> PipelineResult:
        started = time.perf_counter()
        try:
            answer = self._bedrock.ask(question, history)
        except Exception as exc:  # noqa: BLE001 - reported as this pipeline's own error, never raised
            elapsed = round((time.perf_counter() - started) * 1000)
            return error_result("knowledge_base", exc, elapsed, history_turns_sent=len(history))
        elapsed = round((time.perf_counter() - started) * 1000)
        try:
            return self._build(answer, elapsed, len(history))
        except Exception as exc:  # noqa: BLE001
            return error_result("knowledge_base", exc, elapsed, history_turns_sent=len(history))

    # ------------------------------------------------------------------ #
    def _build(self, answer, elapsed_ms: int, history_turns: int) -> PipelineResult:
        text, shift = trimmed_answer(answer.answer)
        warnings: list[str] = []
        cited_indexes: set[int] = set()
        citations: list[ComparisonCitation] = []
        sources: dict[str, SourceReference] = {}

        references_by_index: dict[int, SourceReference] = {}
        for index, raw in enumerate(answer.results):
            reference = self._assistant.source_from_result(raw)
            reference.excerpt = redact_links(reference.excerpt)  # the excerpt is cut from the chunk text
            references_by_index[index] = reference

        for raw in answer.citations:
            references: list[CitationReference] = []
            for index in raw.result_indexes:
                if not 0 <= index < len(answer.results):
                    warnings.append(f"A citation points at result {index}, but only {len(answer.results)} results were returned.")
                    continue
                cited_indexes.add(index)
                reference = references_by_index[index]
                identity = reference.s3_key or reference.document_name or f"result-{index}"
                sources.setdefault(identity, reference)
                references.append(CitationReference(kind="chunk", result_index=index, source=reference))
            if references:
                span, start, end = answer_span(text, raw.start, raw.end, shift)
                citations.append(ComparisonCitation(answer_span=span, span_start=start, span_end=end, references=references))

        retrieved = [
            RetrievedItem(
                index=index,
                item_type="chunk",
                cited=index in cited_indexes,
                text=limit_text(raw.text),
                source=references_by_index[index],
                properties=redact_deep({k: v for k, v in raw.metadata.items() if isinstance(v, (str, int, float, bool))}),
            )
            for index, raw in enumerate(answer.results)
        ]

        if not text:
            status, message = "no_relevant_information", NO_INFORMATION_MESSAGE
        elif sources:
            status, message = "answered_with_citations", None
        else:
            status, message = "answered_without_citations", NO_CITATION_MESSAGE
        return PipelineResult(
            pipeline="knowledge_base",
            status="success",
            answer=text or None,
            retrieval_status=status,
            message=message,
            elapsed_ms=elapsed_ms,
            sources=list(sources.values()),
            retrieved=retrieved,
            citations=citations,
            trace=redact_deep(answer.trace),
            warnings=warnings,
            history_turns_sent=history_turns,
        )
