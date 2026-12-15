"""Live, read-only availability checks for the health endpoint.

Four cheap calls, run in parallel, each bounded by an overall time limit:

* sts:GetCallerIdentity          the credentials work (needs no IAM permission)
* s3:ListObjectsV2 (1 key)       the bucket and prefix are readable
* bedrock:GetKnowledgeBase       the knowledge base exists and its status
* context:GetAgentContext        the agent context exists and its status

No retrieval, search or model call is made. Results are cached for 30 seconds so a UI that polls the
endpoint cannot hammer AWS.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from typing import Callable

from botocore.exceptions import BotoCoreError, ClientError

from app.aws.aws_clients import AwsClients
from app.config import Settings
from app.schemas.health import AwsHealth, ServiceStatus
from app.utils.cache import TTLCache
from app.utils.exceptions import AppError, translate_aws_error

logger = logging.getLogger("finance_intelligence.health")

CHECK_TIMEOUT_SECONDS = 10


class HealthService:
    def __init__(
        self,
        clients: AwsClients,
        settings: Settings,
        *,
        cache: TTLCache[str, AwsHealth] | None = None,
        timeout_seconds: float = CHECK_TIMEOUT_SECONDS,
    ) -> None:
        self._clients = clients
        self._settings = settings
        self._cache: TTLCache[str, AwsHealth] = cache if cache is not None else TTLCache(30)
        self._timeout = timeout_seconds

    # ------------------------------------------------------------------ #
    def check(self, refresh: bool = False) -> AwsHealth:
        if not refresh:
            cached = self._cache.get("health")
            if cached is not None:
                return cached.model_copy(update={"cached": True})

        account: dict[str, str | None] = {"id": None}

        def sts() -> str:
            identity = self._clients.sts.get_caller_identity()
            account["id"] = identity.get("Account")
            return "credentials are valid"

        def s3() -> str:
            self._clients.s3.list_objects_v2(
                Bucket=self._settings.s3_bucket_name, Prefix=self._settings.s3_prefix, MaxKeys=1
            )
            return "bucket and prefix are readable"

        def knowledge_base() -> str:
            response = self._clients.bedrock_agent.get_knowledge_base(
                knowledgeBaseId=self._settings.bedrock_knowledge_base_id
            )["knowledgeBase"]
            status = response.get("status")
            if status != "ACTIVE":
                raise AppError(f"The knowledge base status is {status}, not ACTIVE.")
            return f"{response.get('knowledgeBaseConfiguration', {}).get('type', 'unknown')} knowledge base, {status}"

        def agent_context() -> str:
            response = self._clients.context.get_agent_context(agentContextId=self._settings.aws_context_agent_context_id)
            status = response.get("status")
            if status != "ACTIVE":
                raise AppError(f"The agent context status is {status}, not ACTIVE.")
            return f"agent context {status}"

        checks: dict[str, Callable[[], str]] = {
            "credentials": sts,
            "s3": s3,
            "knowledge_base": knowledge_base,
            "agent_context": agent_context,
        }
        results = self._run(checks)
        health = AwsHealth(
            status="ok" if all(r.status == "ok" for r in results.values()) else "degraded",
            account_id=account["id"],
            services=results,
            checked_at=datetime.now(timezone.utc),
        )
        self._cache.set("health", health)
        return health

    # ------------------------------------------------------------------ #
    def _run(self, checks: dict[str, Callable[[], str]]) -> dict[str, ServiceStatus]:
        def timed(name: str, call: Callable[[], str]) -> ServiceStatus:
            started = time.monotonic()
            try:
                detail = call()
                status = ServiceStatus(status="ok", detail=detail)
            except (ClientError, BotoCoreError) as exc:
                error = translate_aws_error(exc, name)
                status = ServiceStatus(status="error", detail=error.message, error_code=error.code)
            except AppError as exc:
                status = ServiceStatus(status="error", detail=exc.message, error_code=exc.code)
            except Exception:  # noqa: BLE001 - a health check must never raise
                logger.exception("Unexpected error in health check %s", name)
                status = ServiceStatus(status="error", detail="Unexpected error.", error_code="internal_error")
            status.latency_ms = int((time.monotonic() - started) * 1000)
            return status

        pool = ThreadPoolExecutor(max_workers=len(checks))
        futures = {name: pool.submit(timed, name, call) for name, call in checks.items()}
        wait(futures.values(), timeout=self._timeout)
        pool.shutdown(wait=False, cancel_futures=True)  # a stuck call must not block the response

        results: dict[str, ServiceStatus] = {}
        for name, future in futures.items():
            if future.done():
                results[name] = future.result()
            else:
                results[name] = ServiceStatus(
                    status="error",
                    detail=f"The check did not finish within {self._timeout:g} seconds.",
                    error_code="aws_timeout",
                )
        return results
