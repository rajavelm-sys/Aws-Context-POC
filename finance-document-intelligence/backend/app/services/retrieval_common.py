"""Small helpers shared by the two retrieval modules. The modules themselves do not depend on each other."""

from __future__ import annotations

import logging
import re
from typing import Protocol

from app.schemas.comparison import Pipeline, PipelineError, PipelineResult
from app.utils.exceptions import AppError

logger = logging.getLogger("finance_intelligence.comparison")

NO_INFORMATION_MESSAGE = "No relevant information was found in the documents for this question."
NO_CITATION_MESSAGE = "This answer is not backed by a citation from the documents. Treat it with caution."

# Longest text kept for one retrieved chunk or node description.
ITEM_TEXT_LIMIT = 4000


class Retrieval(Protocol):
    """What the comparison service needs from a retrieval module.

    ``history`` is the earlier conversation as ``(question, this pipeline's own answer)`` pairs, oldest first.
    Implementations must not raise: a failure is returned as a result with ``status == "error"``.
    """

    pipeline: Pipeline

    def retrieve(self, question: str, history: list[tuple[str, str]], conversation_id: str) -> PipelineResult: ...


def error_result(pipeline: Pipeline, error: BaseException, elapsed_ms: int, *, history_turns_sent: int = 0) -> PipelineResult:
    """A failed pipeline as a result. An ``AppError`` keeps its readable message; anything else is reported generically."""
    if isinstance(error, AppError):
        info = PipelineError(code=error.code, message=error.message, details=error.details)
    else:
        logger.exception("Unexpected error in the %s retrieval", pipeline, exc_info=error)
        info = PipelineError(code="internal_error", message="Unexpected error. See the backend log for details.")
    return PipelineResult(
        pipeline=pipeline,
        status="error",
        retrieval_status="error",
        message=info.message,
        elapsed_ms=elapsed_ms,
        error=info,
        history_turns_sent=history_turns_sent,
    )


def trimmed_answer(raw: str | None) -> tuple[str, int]:
    """The answer without surrounding whitespace, and how many leading characters were removed.

    Citation offsets refer to the answer as AWS sent it, so they move by that number.
    """
    raw = raw or ""
    return raw.strip(), len(raw) - len(raw.lstrip())


def answer_span(answer: str, start: int | None, end: int | None, shift: int) -> tuple[str | None, int | None, int | None]:
    """Re-base a citation span onto the trimmed answer. Returns ``(text, start, end)``; the text is None if invalid."""
    start = start - shift if start is not None else None
    end = end - shift if end is not None else None
    if start is not None and end is not None:
        start, end = max(start, 0), max(end, 0)
        if start <= end <= len(answer):
            return answer[start:end], start, end
    return None, start, end


# A retrieved chunk can contain a presigned S3 link (an embedded image or a file link). Such a link is a temporary
# credential, so it is never stored in the database or sent to the browser.
_URL = re.compile(r"https?://[^\s)\"'<>\]]+")
_SIGNED = re.compile(r"X-Amz-(?:Signature|Security-Token|Credential)|[?&]Signature=|[?&]AWSAccessKeyId=", re.IGNORECASE)
REMOVED_LINK = "[temporary link removed]"


def redact_links(text: str | None) -> str | None:
    """``text`` with every presigned link replaced by a short marker. Other text, and ordinary links, are unchanged."""
    if not text:
        return text
    return _URL.sub(lambda match: REMOVED_LINK if _SIGNED.search(match.group(0)) else match.group(0), text)


def redact_deep(value):
    """`value` with presigned links removed from every string inside it (dicts and lists are copied)."""
    if isinstance(value, str):
        return redact_links(value)
    if isinstance(value, dict):
        return {key: redact_deep(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_deep(item) for item in value]
    return value


def limit_text(text: str | None, limit: int = ITEM_TEXT_LIMIT) -> str | None:
    text = redact_links(text)
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."