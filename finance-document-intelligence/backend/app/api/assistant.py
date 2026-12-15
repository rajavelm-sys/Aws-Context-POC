"""POST /api/assistant/ask

The answer comes from the Bedrock Knowledge Base. Only the sources that Bedrock cited are returned.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.dependencies import AssistantServiceDep
from app.schemas.assistant import AskRequest, AskResponse
from app.schemas.errors import ERROR_RESPONSES
from app.utils.rate_limit import limit_assistant

router = APIRouter(prefix="/assistant", tags=["AI Assistant"])


@router.post(
    "/ask",
    response_model=AskResponse,
    summary="Ask a question about the finance documents",
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_assistant)],
)
def ask(request: AskRequest, service: AssistantServiceDep) -> AskResponse:
    return service.ask(request.question)
