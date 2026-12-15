"""AI assistant orchestration.

Validates the question, runs the Knowledge Base retrieval-and-generation workflow and returns the
answer with ONLY the citations Bedrock attached to it. Retrieved chunks that no citation references
are not shown as sources. When the documents do not contain the information, the answer says so;
nothing is invented here.
"""

from __future__ import annotations

import logging
import urllib.parse
from typing import Any

from app.aws.bedrock_service import AgenticAnswer, BedrockService, RawResult
from app.config import Settings
from app.schemas.assistant import AskResponse, Citation
from app.schemas.document import SourceReference
from app.utils.exceptions import ValidationFailed
from app.utils.validators import encode_document_id, validate_document_key, validate_question

logger = logging.getLogger("finance_intelligence.assistant")

EXCERPT_LIMIT = 400
NO_INFORMATION_MESSAGE = "No relevant information was found in the documents for this question."
NO_CITATION_MESSAGE = "This answer is not backed by a citation from the documents. Treat it with caution."


def _short(text: str | None, limit: int = EXCERPT_LIMIT) -> str | None:
    if not text:
        return None
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."


class AssistantService:
    def __init__(self, bedrock: BedrockService, settings: Settings) -> None:
        self._bedrock = bedrock
        self._settings = settings

    # ------------------------------------------------------------------ #
    def ask(self, question: str) -> AskResponse:
        question = validate_question(question)
        result = self._bedrock.ask(question)
        return self.build_response(question, result)

    # ------------------------------------------------------------------ #
    def build_response(self, question: str, result: AgenticAnswer) -> AskResponse:
        raw_answer = result.answer or ""
        answer = raw_answer.strip()
        if not answer:
            return AskResponse(
                question=question, answer=None, retrieval_status="no_relevant_information", message=NO_INFORMATION_MESSAGE
            )
        # Bedrock's citation offsets refer to the answer as it sent it. The answer is returned trimmed, so the offsets
        # move by the number of leading characters removed. Without this shift a span would point at the wrong text.
        shift = len(raw_answer) - len(raw_answer.lstrip())

        citations: list[Citation] = []
        sources: dict[str, SourceReference] = {}
        for raw in result.citations:
            references: list[SourceReference] = []
            for index in raw.result_indexes:
                if not 0 <= index < len(result.results):
                    logger.warning("Citation points at result %s but only %s results were returned", index, len(result.results))
                    continue
                reference = self.source_from_result(result.results[index])
                references.append(reference)
                identity = reference.s3_key or reference.document_name or f"result-{index}"
                sources.setdefault(identity, reference)
            if not references:
                continue
            start = raw.start - shift if raw.start is not None else None
            end = raw.end - shift if raw.end is not None else None
            if start is not None and end is not None:
                start, end = max(start, 0), max(end, 0)  # a span that began in the removed whitespace starts at 0
            span = None
            if start is not None and end is not None and start <= end <= len(answer):
                span = answer[start:end]
            citations.append(Citation(answer_span=span, span_start=start, span_end=end, references=references))

        if sources:
            return AskResponse(
                question=question,
                answer=answer,
                sources=list(sources.values()),
                citations=citations,
                retrieval_status="answered_with_citations",
            )
        return AskResponse(
            question=question,
            answer=answer,
            retrieval_status="answered_without_citations",
            message=NO_CITATION_MESSAGE,
        )

    # ------------------------------------------------------------------ #
    def source_from_result(self, result: RawResult) -> SourceReference:
        """A source reference for one retrieved chunk. The S3 key is only set when it validates."""
        metadata: dict[str, Any] = result.metadata
        key = self._key_from_metadata(metadata)
        page = metadata.get("_excerpt_page_number")
        title = metadata.get("_document_title")
        return SourceReference(
            document_id=encode_document_id(key) if key else None,
            document_name=title if isinstance(title, str) else (key.rsplit("/", 1)[-1] if key else None),
            s3_key=key,
            s3_uri=f"s3://{self._settings.s3_bucket_name}/{key}" if key else None,
            page_number=int(page) if isinstance(page, (int, float)) and page == int(page) else None,
            excerpt=_short(result.text),
            score=None,  # agentic retrieval reports relevance scores only in trace events
        )

    def _key_from_metadata(self, metadata: dict[str, Any]) -> str | None:
        """Derive the S3 key from ``_document_id`` (s3://bucket/key) or ``_source_uri`` and validate it."""
        for field_name in ("_document_id", "_source_uri"):
            value = metadata.get(field_name)
            if not isinstance(value, str):
                continue
            parsed = urllib.parse.urlparse(value)
            if parsed.scheme == "s3":
                bucket, key = parsed.netloc, urllib.parse.unquote(parsed.path.lstrip("/"))
            elif parsed.scheme == "https":
                host = (parsed.hostname or "").lower()
                suffix = ".s3.amazonaws.com"
                bucket = host[: -len(suffix)] if host.endswith(suffix) else ""
                key = urllib.parse.unquote(parsed.path.lstrip("/"))
            else:
                continue
            if bucket != self._settings.s3_bucket_name:
                continue
            try:
                return validate_document_key(key, self._settings.s3_prefix)
            except ValidationFailed:
                continue
        return None
