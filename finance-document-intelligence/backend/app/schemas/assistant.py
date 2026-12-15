"""AI assistant models.

Citations are reported exactly as returned by Bedrock. A retrieved chunk is
never presented as "cited" unless Bedrock attached it to part of the answer.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.document import SourceReference
from app.utils.validators import MAX_QUESTION_LENGTH

AssistantStatus = Literal[
    "answered_with_citations",
    "answered_without_citations",
    "no_relevant_information",
]


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question must not be blank")
        return value


class Citation(BaseModel):
    """A span of the generated answer together with the references Bedrock attached to it."""

    answer_span: str | None = Field(
        default=None,
        description="The part of the answer this citation supports. It can be a Markdown fragment "
        "(for example a table row), so do not present it as a quotation.",
    )
    span_start: int | None = None
    span_end: int | None = Field(default=None, description="Exclusive end offset into the answer.")
    references: list[SourceReference] = Field(default_factory=list)


class AskResponse(BaseModel):
    question: str
    answer: str | None = Field(default=None, description="Generated answer. May contain Markdown.")
    sources: list[SourceReference] = Field(
        default_factory=list,
        description="De-duplicated documents that Bedrock cited in the answer. Chunks that were "
        "retrieved but not cited are not listed.",
    )
    citations: list[Citation] = Field(default_factory=list)
    retrieval_status: AssistantStatus
    message: str | None = Field(default=None, description="Explanation when there is no cited answer.")
