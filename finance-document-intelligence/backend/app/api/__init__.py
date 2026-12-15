"""HTTP API: one router module per feature, combined under the /api prefix."""

from fastapi import APIRouter

from app.api import assistant, dashboard, documents, graph, health, invoices

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(dashboard.router)
api_router.include_router(documents.router)
api_router.include_router(invoices.router)
api_router.include_router(assistant.router)
api_router.include_router(graph.router)
