"""GET /api/context/readiness

Whether the configured AWS Context can answer: the Agent Context id is set, it exists in the configured region, it is ACTIVE, its
connection is ACTIVE and its first ingestion has been published. Reads only (GetAgentContext, ListConnections, ListChangeSets).
"""

from __future__ import annotations

from fastapi import APIRouter, Response

from app.dependencies import ContextReadinessDep
from app.schemas.context_readiness import ContextReadiness
from app.schemas.errors import ERROR_RESPONSES

router = APIRouter(prefix="/context", tags=["AWS Context"])


@router.get(
    "/readiness",
    response_model=ContextReadiness,
    summary="Is the configured AWS Context ready to answer? One check per condition",
    description="`ready` is true only when every check passed. Otherwise `state` and `message` say what to do. `refresh=true` skips the short cache.",
    responses=ERROR_RESPONSES,
)
def context_readiness(response: Response, service: ContextReadinessDep, refresh: bool = False) -> ContextReadiness:
    response.headers["Cache-Control"] = "no-store"
    return service.check(refresh=refresh)
