"""Fixtures for the live integration tests (REAL AWS, read-only).

Run with:   python -m pytest -m integration

They use the real ``backend/.env`` and the AWS CLI credentials, through the same read-only guarded
clients as the application. They are skipped (not failed) when configuration or credentials are
missing. A teardown check fails the run if any AWS resource's ``updatedAt`` changed meanwhile.
"""

from __future__ import annotations

import pytest
from dotenv import dotenv_values

from app.aws.aws_clients import AwsClients
from app.aws.bedrock_service import BedrockService
from app.aws.context_service import ContextService
from app.aws.s3_service import S3Service
from app.config import BACKEND_DIR, Settings, build_settings
from app.dependencies import (
    provide_assistant_service, provide_dashboard_service, provide_document_service, provide_graph_service,
    provide_health_service, provide_invoice_service, provide_settings,
)
from app.services.assistant_service import AssistantService
from app.services.dashboard_service import DashboardService
from app.services.document_service import DocumentService
from app.services.graph_service import GraphService
from app.services.health_service import HealthService
from app.services.invoice_service import InvoiceService
from app.utils.exceptions import AppError, ConfigurationError, translate_aws_error
from tests.helpers import app_with


class Live:
    """Everything a live test needs, built from the real configuration."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.clients = AwsClients(settings)
        s3 = S3Service(self.clients, settings)
        self.documents = DocumentService(s3, settings)
        bedrock = BedrockService(self.clients, settings)
        self.invoices = InvoiceService(self.documents, bedrock, settings, s3=s3)  # as the application builds it
        self.assistant = AssistantService(bedrock, settings)
        self.graph = GraphService(ContextService(self.clients, settings))
        self.dashboard = DashboardService(self.documents, self.invoices)
        self.health = HealthService(self.clients, settings)
        self.client = app_with(
            {
                provide_settings: settings,
                provide_document_service: self.documents,
                provide_invoice_service: self.invoices,
                provide_assistant_service: self.assistant,
                provide_graph_service: self.graph,
                provide_dashboard_service: self.dashboard,
                provide_health_service: self.health,
            }
        )

    def fingerprint(self) -> dict[str, str]:
        """The ``updatedAt`` stamp of every AWS resource this project reads."""
        s = self.settings
        agent, ctx = self.clients.bedrock_agent, self.clients.context
        return {
            "knowledge_base": str(agent.get_knowledge_base(knowledgeBaseId=s.bedrock_knowledge_base_id)["knowledgeBase"]["updatedAt"]),
            "data_source": str(agent.get_data_source(knowledgeBaseId=s.bedrock_knowledge_base_id, dataSourceId=s.bedrock_data_source_id)["dataSource"]["updatedAt"]),
            "agent_context": str(ctx.get_agent_context(agentContextId=s.aws_context_agent_context_id)["updatedAt"]),
            "connections": "|".join(f"{c['id']}={c['updatedAt']}" for c in ctx.list_connections(maxResults=50)["items"]),
            "ontologies": "|".join(f"{o['id']}={o['updatedAt']}/{o.get('defaultVersion')}" for o in ctx.list_ontologies(maxResults=50)["items"]),
        }


@pytest.fixture(scope="session")
def live() -> Live:
    env_file = BACKEND_DIR / ".env"
    if not env_file.exists():
        pytest.skip("backend/.env is missing: copy .env.example to .env first")
    try:
        # Read the file directly, not os.environ, which unit-test configuration may have overridden.
        settings = build_settings(environ=dotenv_values(env_file))
    except ConfigurationError as exc:
        pytest.skip(str(exc))

    instance = Live(settings)
    try:
        account = instance.clients.sts.get_caller_identity()["Account"]
    except Exception as exc:  # noqa: BLE001 - any failure here means "cannot run live"
        error = translate_aws_error(exc, "GetCallerIdentity") if not isinstance(exc, AppError) else exc
        pytest.skip(f"AWS is not reachable with the current credentials ({error.message})")
    if account not in settings.s3_bucket_name:
        pytest.skip(f"The signed-in account {account} does not match the configured bucket; refusing to run against it.")

    before = instance.fingerprint()
    yield instance
    after = instance.fingerprint()
    assert after == before, f"An AWS resource changed while the read-only tests ran:\nbefore={before}\nafter={after}"
