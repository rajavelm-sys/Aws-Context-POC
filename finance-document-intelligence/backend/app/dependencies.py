"""FastAPI dependency providers.

Endpoints receive configuration and services through ``Depends`` so that tests can replace them
(``app.dependency_overrides``) with versions built on stubbed AWS clients and never touch real AWS.

Each service is created once per process (``lru_cache``) so that its in-memory caches (parsed
invoices, graph, health) are shared between requests.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from app.aws.aws_clients import AwsClients, get_aws_clients
from app.aws.bedrock_service import BedrockService
from app.aws.context_service import ContextService
from app.aws.knowledge_base_ingestion import KnowledgeBaseIngestion
from app.aws.s3_service import S3Service
from app.config import Settings, get_settings
from app.services.assistant_service import AssistantService
from app.services.aws_context_retrieval import AwsContextRetrieval
from app.services.comparison_service import ComparisonService
from app.services.comparison_store import ComparisonStore, resolve_db_path
from app.services.dashboard_service import DashboardService
from app.services.deletion_service import DeletionService
from app.services.context_readiness import ContextReadinessService
from app.services.graph_cleanup import GraphCleanupService
from app.services.reconciliation_service import ReconciliationService
from app.services.deletion_store import DeletionStore, resolve_path
from app.services.document_service import DocumentService
from app.services.graph_service import GraphService
from app.services.health_service import HealthService
from app.services.ingestion_service import IngestionService
from app.services.invoice_service import InvoiceService
from app.services.knowledge_base_retrieval import KnowledgeBaseRetrieval
from app.services.upload_service import UploadService


def provide_settings() -> Settings:
    return get_settings()


def provide_aws_clients() -> AwsClients:
    return get_aws_clients()


@lru_cache(maxsize=1)
def _document_service() -> DocumentService:
    return DocumentService(S3Service(get_aws_clients(), get_settings()), get_settings())


@lru_cache(maxsize=1)
def _upload_service() -> UploadService:
    return UploadService(S3Service(get_aws_clients(), get_settings()), _document_service(), get_settings())


@lru_cache(maxsize=1)
def _ingestion_service() -> IngestionService:
    return IngestionService(
        _document_service(),
        KnowledgeBaseIngestion(get_aws_clients(), get_settings()),
        get_settings(),
        context=ContextService(get_aws_clients(), get_settings()),
        readiness=_context_readiness(),
        verify_extraction=True,
    )


@lru_cache(maxsize=1)
def _bedrock_service() -> BedrockService:
    return BedrockService(get_aws_clients(), get_settings())


@lru_cache(maxsize=1)
def _invoice_service() -> InvoiceService:
    return InvoiceService(_document_service(), _bedrock_service(), get_settings(), s3=S3Service(get_aws_clients(), get_settings()))


@lru_cache(maxsize=1)
def _dashboard_service() -> DashboardService:
    return DashboardService(_document_service(), _invoice_service())


@lru_cache(maxsize=1)
def _assistant_service() -> AssistantService:
    return AssistantService(_bedrock_service(), get_settings())


@lru_cache(maxsize=1)
def _deletion_store() -> DeletionStore:
    return DeletionStore(resolve_path(get_settings().operations_db_path))


@lru_cache(maxsize=1)
def _cleanup_service() -> GraphCleanupService:
    settings = get_settings()
    return GraphCleanupService(
        clients=get_aws_clients(),
        context=ContextService(get_aws_clients(), settings),
        s3=S3Service(get_aws_clients(), settings),
        knowledge_base=KnowledgeBaseIngestion(get_aws_clients(), settings),
        store=_deletion_store(),
        settings=settings,
    )


@lru_cache(maxsize=1)
def _deletion_service() -> DeletionService:
    settings = get_settings()
    return DeletionService(
        s3=S3Service(get_aws_clients(), settings),
        knowledge_base=KnowledgeBaseIngestion(get_aws_clients(), settings),
        context=ContextService(get_aws_clients(), settings),
        store=_deletion_store(),
        settings=settings,
        cleanup=_cleanup_service(),
    )


@lru_cache(maxsize=1)
def _reconciliation_service() -> ReconciliationService:
    settings = get_settings()
    return ReconciliationService(
        s3=S3Service(get_aws_clients(), settings),
        knowledge_base=KnowledgeBaseIngestion(get_aws_clients(), settings),
        cleanup=_cleanup_service(),
        deletion=_deletion_service(),
        store=_deletion_store(),
        settings=settings,
    )


@lru_cache(maxsize=1)
def _comparison_store() -> ComparisonStore:
    return ComparisonStore(resolve_db_path(get_settings().comparison_db_path))


@lru_cache(maxsize=1)
def _context_readiness() -> ContextReadinessService:
    return ContextReadinessService(get_aws_clients(), get_settings())


@lru_cache(maxsize=1)
def _comparison_service() -> ComparisonService:
    return ComparisonService(
        _comparison_store(),
        KnowledgeBaseRetrieval(_bedrock_service(), _assistant_service()),
        AwsContextRetrieval(get_aws_clients(), get_settings(), readiness=_context_readiness()),
    )


@lru_cache(maxsize=1)
def _graph_service() -> GraphService:
    return GraphService(ContextService(get_aws_clients(), get_settings()), readiness=_context_readiness())


@lru_cache(maxsize=1)
def _health_service() -> HealthService:
    return HealthService(get_aws_clients(), get_settings())


def provide_document_service() -> DocumentService:
    return _document_service()


def provide_upload_service() -> UploadService:
    return _upload_service()


def provide_ingestion_service() -> IngestionService:
    return _ingestion_service()


def provide_invoice_service() -> InvoiceService:
    return _invoice_service()


def provide_dashboard_service() -> DashboardService:
    return _dashboard_service()


def provide_assistant_service() -> AssistantService:
    return _assistant_service()


def provide_deletion_service() -> DeletionService:
    return _deletion_service()


def provide_cleanup_service() -> GraphCleanupService:
    return _cleanup_service()


def provide_reconciliation_service() -> ReconciliationService:
    return _reconciliation_service()


def provide_context_readiness() -> ContextReadinessService:
    return _context_readiness()


def provide_comparison_service() -> ComparisonService:
    return _comparison_service()


def provide_graph_service() -> GraphService:
    return _graph_service()


def provide_health_service() -> HealthService:
    return _health_service()


SettingsDep = Annotated[Settings, Depends(provide_settings)]
AwsClientsDep = Annotated[AwsClients, Depends(provide_aws_clients)]
DocumentServiceDep = Annotated[DocumentService, Depends(provide_document_service)]
UploadServiceDep = Annotated[UploadService, Depends(provide_upload_service)]
IngestionServiceDep = Annotated[IngestionService, Depends(provide_ingestion_service)]
InvoiceServiceDep = Annotated[InvoiceService, Depends(provide_invoice_service)]
DashboardServiceDep = Annotated[DashboardService, Depends(provide_dashboard_service)]
AssistantServiceDep = Annotated[AssistantService, Depends(provide_assistant_service)]
DeletionServiceDep = Annotated[DeletionService, Depends(provide_deletion_service)]
CleanupServiceDep = Annotated[GraphCleanupService, Depends(provide_cleanup_service)]
ReconciliationServiceDep = Annotated[ReconciliationService, Depends(provide_reconciliation_service)]
ContextReadinessDep = Annotated[ContextReadinessService, Depends(provide_context_readiness)]
ComparisonServiceDep = Annotated[ComparisonService, Depends(provide_comparison_service)]
GraphServiceDep = Annotated[GraphService, Depends(provide_graph_service)]
HealthServiceDep = Annotated[HealthService, Depends(provide_health_service)]
