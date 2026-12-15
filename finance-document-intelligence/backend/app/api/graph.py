"""GET /api/graph

Entities and relationships read from the existing AWS Context Agent Context with read-only search
and traversal. Nothing is added, merged or inferred. The result is cached for two minutes;
``refresh=true`` forces a new read.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.dependencies import GraphServiceDep
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.graph import GraphResponse

router = APIRouter(prefix="/graph", tags=["Knowledge Graph"])


@router.get(
    "",
    response_model=GraphResponse,
    summary="Entities and relationships from AWS Context",
    responses=ERROR_RESPONSES,
)
def get_graph(service: GraphServiceDep, refresh: bool = False) -> GraphResponse:
    return service.get_graph(refresh=refresh)
