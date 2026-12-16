"""/api/comparison: ask the Bedrock Knowledge Base and AWS Context the same question, side by side.

Conversations and both answers are stored in the application database, so a page reload restores everything.
"""

from __future__ import annotations

import json
from typing import Annotated, AsyncIterator

from fastapi import APIRouter, Depends, Path
from fastapi.responses import StreamingResponse

from app.dependencies import ComparisonServiceDep
from app.schemas.comparison import (
    CompareRequest,
    ComparisonTurn,
    Conversation,
    ConversationList,
    ID_PATTERN,
)
from app.schemas.errors import ERROR_RESPONSES
from app.utils.rate_limit import limit_assistant

router = APIRouter(prefix="/comparison", tags=["Retrieval comparison"])

IdPath = Annotated[str, Path(pattern=ID_PATTERN.pattern, max_length=64)]


@router.post(
    "/ask",
    response_model=ComparisonTurn,
    summary="Send one question to the Knowledge Base and to AWS Context",
    description="Both pipelines receive the same question and the same earlier questions. Each keeps its own answers. "
    "A failure in one pipeline is returned inside that pipeline's result; the other result is still returned.",
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_assistant)],
)
async def ask(request: CompareRequest, service: ComparisonServiceDep) -> ComparisonTurn:
    return await service.compare(request.question, request.conversation_id)


@router.post(
    "/ask/stream",
    summary="Same as /ask, streamed: each pipeline's result is sent as soon as it is ready",
    description="Newline-delimited JSON (application/x-ndjson). Events: `turn` (question saved), one `result` per pipeline "
    "in the order they finish, then `complete` (the stored turn) or `error`. Validation errors are normal HTTP errors "
    "returned before the stream starts.",
    responses={200: {"content": {"application/x-ndjson": {}}}, **ERROR_RESPONSES},
    dependencies=[Depends(limit_assistant)],
)
async def ask_stream(request: CompareRequest, service: ComparisonServiceDep) -> StreamingResponse:
    events = await service.compare_stream(request.question, request.conversation_id)

    async def lines() -> AsyncIterator[str]:
        async for event in events:
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@router.get("/conversations", response_model=ConversationList, summary="Saved comparison conversations", responses=ERROR_RESPONSES)
def list_conversations(service: ComparisonServiceDep) -> ConversationList:
    return service.list_conversations()


@router.get(
    "/conversations/{conversation_id}",
    response_model=Conversation,
    summary="One conversation with every turn and both result panels",
    responses=ERROR_RESPONSES,
)
def get_conversation(conversation_id: IdPath, service: ComparisonServiceDep) -> Conversation:
    return service.get_conversation(conversation_id)
