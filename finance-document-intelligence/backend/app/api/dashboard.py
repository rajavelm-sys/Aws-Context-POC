"""GET /api/dashboard/overview

Every metric is either available with a value, or unavailable with a reason. Nothing is estimated.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.dependencies import DashboardServiceDep
from app.schemas.dashboard import DashboardOverview
from app.schemas.errors import ERROR_RESPONSES

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get(
    "/overview",
    response_model=DashboardOverview,
    summary="Dashboard overview metrics",
    responses=ERROR_RESPONSES,
)
def get_overview(service: DashboardServiceDep) -> DashboardOverview:
    return service.overview()
