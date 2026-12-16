"""Centralised boto3 client factory.

* One boto3 ``Session`` per process. Credentials come from the standard AWS CLI
  credential chain; nothing is read from application configuration.
* Clients are created lazily and cached. boto3 clients are thread-safe; session
  access during client creation is guarded by a lock because FastAPI runs
  synchronous endpoints in a thread pool.
* Creating a client does not call AWS. Only the service model is loaded locally.

Service names (verified against the installed botocore 1.44.23 service models):
``s3``, ``bedrock-agent-runtime``, ``bedrock-agent``, ``context``, ``sts``.
"""

from __future__ import annotations

import threading
from functools import lru_cache
from typing import Any, Callable

import boto3
from botocore.config import Config

from app.aws.read_only_guard import ContextWriteScope, S3WriteScope, install_read_only_guard
from app.config import Settings, get_settings

_BASE_CONFIG = {
    "retries": {"max_attempts": 3, "mode": "standard"},
    "connect_timeout": 5,
}


class AwsClients:
    """Lazily-created, cached boto3 clients for every AWS service the app uses."""

    def __init__(self, settings: Settings, session: boto3.session.Session | None = None) -> None:
        self._settings = settings
        self._session = session or boto3.session.Session(region_name=settings.aws_region)
        self._lock = threading.Lock()
        self._clients: dict[str, Any] = {}

    # ------------------------------------------------------------------ #
    @property
    def region(self) -> str:
        return self._settings.aws_region

    @property
    def profile_name(self) -> str:
        """Name of the AWS profile in use ('default' when none is selected)."""
        return self._session.profile_name

    def _client(self, key: str, factory: Callable[[], Any]) -> Any:
        with self._lock:
            if key not in self._clients:
                self._clients[key] = factory()
            return self._clients[key]

    def _make(self, service: str, **config: Any) -> Any:
        merged = {**_BASE_CONFIG, **config}
        client = self._session.client(
            service,
            region_name=self._settings.aws_region,
            config=Config(**merged),
        )
        # Every client refuses operations that are not on the read-only allowlist. The S3 client may delete one object, and
        # only inside the configured bucket and prefix.
        scope = S3WriteScope(self._settings.s3_bucket_name, self._settings.s3_prefix) if service == "s3" else None
        context_scope = (
            ContextWriteScope(self._settings.aws_context_agent_context_id, self._settings.graph_cleanup_max_nodes)
            if service == "context" and self._settings.context_graph_deletion_enabled
            else None
        )
        return install_read_only_guard(client, s3_scope=scope, context_scope=context_scope)

    # ------------------------------------------------------------------ #
    @property
    def s3(self) -> Any:
        """S3 client. SigV4 is forced so presigned URLs use AWS4-HMAC-SHA256."""
        return self._client(
            "s3",
            lambda: self._make(
                "s3",
                signature_version="s3v4",
                read_timeout=30,
                s3={"addressing_style": "virtual"},
            ),
        )

    @property
    def bedrock_agent_runtime(self) -> Any:
        """Managed Knowledge Base runtime (Retrieve, AgenticRetrieveStream, GetDocumentContent). Generation can be slow."""
        return self._client("bedrock-agent-runtime", lambda: self._make("bedrock-agent-runtime", read_timeout=120))

    @property
    def bedrock_agent(self) -> Any:
        """Knowledge Base control plane (read-only use: GetKnowledgeBase, GetDataSource ...)."""
        return self._client("bedrock-agent", lambda: self._make("bedrock-agent", read_timeout=30))

    @property
    def context(self) -> Any:
        """AWS Context client (service id 'context'). Used read-only."""
        return self._client("context", lambda: self._make("context", read_timeout=60))

    @property
    def sts(self) -> Any:
        """STS client, used only for GetCallerIdentity (needs no IAM permission)."""
        return self._client("sts", lambda: self._make("sts", read_timeout=15))


@lru_cache(maxsize=1)
def get_aws_clients() -> AwsClients:
    """Process-wide ``AwsClients`` built from the process settings."""
    return AwsClients(get_settings())
