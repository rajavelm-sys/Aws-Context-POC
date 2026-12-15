"""GET /api/health

Reports the API status, the configured resource identifiers and a live, read-only availability
check of the AWS services (credentials, S3, knowledge base, agent context). The AWS part is cached
for 30 seconds; pass ``refresh=true`` to force a new check. Credentials are never read or returned.
The endpoint answers 200 even when AWS is unreachable: the failure is reported inside the body.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter

from app import __version__
from app.dependencies import HealthServiceDep, SettingsDep
from app.schemas.health import AwsConfiguration, HealthResponse

router = APIRouter(tags=["Health"])


@router.get(
    "/live",
    summary="Liveness: the API process answers (no AWS call)",
    description="For a quick \"is the backend up\" check. It makes no AWS call and reads no configuration from AWS, so it stays fast and "
    "free. Use /api/health for the AWS checks.",
)
def get_live() -> dict[str, str]:
    return {"status": "alive", "service": "finance-document-intelligence", "version": __version__}


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="API health, AWS configuration and live AWS availability",
)
def get_health(settings: SettingsDep, health: HealthServiceDep, refresh: bool = False) -> HealthResponse:
    aws = health.check(refresh=refresh)
    return HealthResponse(
        status=aws.status,
        service="finance-document-intelligence",
        version=__version__,
        region=settings.aws_region,
        aws_configuration=AwsConfiguration(
            status="complete",
            s3_bucket=settings.s3_bucket_name,
            s3_prefix=settings.s3_prefix,
            knowledge_base_id=settings.bedrock_knowledge_base_id,
            data_source_id=settings.bedrock_data_source_id,
            agent_context_id=settings.aws_context_agent_context_id,
            context_connection=settings.aws_context_connection_name,
        ),
        aws=aws,
        timestamp=datetime.now(timezone.utc),
    )
