"""Application configuration.

All values come from environment variables (optionally loaded from
``backend/.env`` through python-dotenv). AWS credentials are intentionally
NOT part of this configuration: boto3 resolves them from the AWS CLI
credential chain (``aws login``, ``aws sso login``, ``aws configure``,
``AWS_PROFILE`` ...).
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.utils.exceptions import ConfigurationError

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Variable name for every required setting, used for readable error messages.
_ENV_NAMES = {
    "s3_bucket_name": "S3_BUCKET_NAME",
    "bedrock_knowledge_base_id": "BEDROCK_KNOWLEDGE_BASE_ID",
    "bedrock_data_source_id": "BEDROCK_DATA_SOURCE_ID",
    "aws_context_agent_context_id": "AWS_CONTEXT_AGENT_CONTEXT_ID",
    "aws_context_connection_name": "AWS_CONTEXT_CONNECTION_NAME",
    "aws_region": "AWS_REGION",
    "frontend_origin": "FRONTEND_ORIGIN",
    "preview_url_expiry_seconds": "PREVIEW_URL_EXPIRY_SECONDS",
    "upload_max_bytes": "UPLOAD_MAX_BYTES",
    "ingestion_timeout_seconds": "INGESTION_TIMEOUT_SECONDS",
    "indexing_grace_seconds": "INDEXING_GRACE_SECONDS",
    "context_verification_timeout_seconds": "CONTEXT_VERIFICATION_TIMEOUT_SECONDS",
    "context_extraction_grace_seconds": "CONTEXT_EXTRACTION_GRACE_SECONDS",
    "assistant_rate_limit_per_minute": "ASSISTANT_RATE_LIMIT_PER_MINUTE",
    "upload_rate_limit_per_minute": "UPLOAD_RATE_LIMIT_PER_MINUTE",
    "ingest_rate_limit_per_minute": "INGEST_RATE_LIMIT_PER_MINUTE",
    "upload_max_concurrent": "UPLOAD_MAX_CONCURRENT",
    "comparison_db_path": "COMPARISON_DB_PATH",
    "document_deletion_enabled": "DOCUMENT_DELETION_ENABLED",
    "operations_db_path": "OPERATIONS_DB_PATH",
    "context_graph_deletion_enabled": "CONTEXT_GRAPH_DELETION_ENABLED",
    "context_review_hold_confirmed": "CONTEXT_REVIEW_HOLD_CONFIRMED",
    "graph_backup_dir": "GRAPH_BACKUP_DIR",
    "graph_cleanup_max_nodes": "GRAPH_CLEANUP_MAX_NODES",
}

# Hostnames that count as "this machine". The frontend origin must be one of them: the application is a local demo.
LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})


def require_local_origin(origin: str) -> None:
    """Raise ``ConfigurationError`` unless ``origin`` is an http(s) origin on this machine (no path, query or user)."""
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(origin.strip())
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError for a port that is not a number
    except ValueError:
        host = None
    if (
        parts.scheme not in ("http", "https")
        or host not in LOCAL_HOSTNAMES
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ConfigurationError(
            "FRONTEND_ORIGIN must be an address on this machine, for example http://localhost:5173 "
            "(localhost, 127.0.0.1 or [::1]). This application is for local use only."
        )


class Settings(BaseModel):
    """Validated, immutable application settings."""

    model_config = ConfigDict(frozen=True)

    aws_region: str = Field(default="us-east-1", min_length=1)

    s3_bucket_name: str = Field(min_length=3)
    s3_prefix: str = ""

    bedrock_knowledge_base_id: str = Field(min_length=1)
    bedrock_data_source_id: str = Field(min_length=1)

    aws_context_agent_context_id: str = Field(min_length=1)
    aws_context_connection_name: str = Field(min_length=1)

    frontend_origin: str = "http://localhost:5173"

    # Lifetime of generated PDF preview URLs, in seconds (1 to 15 minutes).
    preview_url_expiry_seconds: int = Field(default=300, ge=60, le=900)
    # Largest document that can be uploaded, in bytes (default 10 MB, at most 25 MB). The file is held in memory
    # while it is checked, so the limit is deliberately small.
    upload_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=25 * 1024 * 1024)
    # How long an ingestion job may run before the document is reported as FAILED (the job itself is not stopped).
    # The first ingestion of 12 documents took about 3.5 minutes, so the default is 15 minutes.
    ingestion_timeout_seconds: int = Field(default=900, ge=60, le=3600)
    # After the job reports COMPLETE, how long to wait for the Knowledge Base to list the document as INDEXED.
    indexing_grace_seconds: int = Field(default=120, ge=0, le=900)
    context_verification_timeout_seconds: int = Field(default=600, ge=30, le=3600)
    # After the Document node appears, how long to wait for the entities and relationships extracted from it before the document is
    # reported as completed with none (seconds, 0 to 1800). A document whose extraction is still being processed is never completed early.
    context_extraction_grace_seconds: int = Field(default=180, ge=0, le=1800)
    # In-memory request limits (per minute). They protect a metered service (the assistant) and the two AWS writes from a
    # runaway client. The counters live in this process only: valid for the single-process local demo, not for a
    # deployment with several workers or instances.
    assistant_rate_limit_per_minute: int = Field(default=10, ge=1, le=120)
    upload_rate_limit_per_minute: int = Field(default=5, ge=1, le=60)
    ingest_rate_limit_per_minute: int = Field(default=5, ge=1, le=60)
    # Uploads that may be received at the same time. Each one is held in memory while it is checked.
    upload_max_concurrent: int = Field(default=2, ge=1, le=5)
    # SQLite file that stores the retrieval-comparison conversations (the application had no database before this).
    # Relative paths are resolved against the backend folder. The file is created on first use.
    comparison_db_path: str = Field(default="data/comparison.db", min_length=1)
    # Permanent deletion of a document (S3 object, then Knowledge Base sync, then an AWS Context check). OFF unless this is set
    # to true: the application never deletes anything by default.
    document_deletion_enabled: bool = False
    # SQLite file with the deletion operations and their audit trail (never credentials or presigned URLs).
    operations_db_path: str = Field(default="data/operations.db", min_length=1)
    # Removal of document-derived entities from the AWS Context graph (a CreateChangeSet that only deletes). OFF unless set to true,
    # and independent of DOCUMENT_DELETION_ENABLED. Without it the cleanup is a read-only dry run.
    context_graph_deletion_enabled: bool = False
    # The operator confirms that a curation policy HOLDS direct changes for review (status PENDING), so that a change set can be
    # inspected before it is applied. Without a holding policy CreateChangeSet applies at once, so the cleanup refuses to create one.
    context_review_hold_confirmed: bool = False
    # Where the backup of the nodes to be deleted is written, before any change set is created (relative to the backend folder).
    graph_backup_dir: str = Field(default="data/graph_backups", min_length=1)
    # Most nodes one cleanup plan may delete. A larger plan is refused, not truncated.
    graph_cleanup_max_nodes: int = Field(default=100, ge=1, le=500)

    @field_validator("s3_prefix")
    @classmethod
    def _normalise_prefix(cls, value: str) -> str:
        """Strip leading slashes and make sure a non-empty prefix ends with '/'."""
        value = value.strip().lstrip("/")
        if value and not value.endswith("/"):
            value += "/"
        return value

    @property
    def cors_origins(self) -> list[str]:
        """Allowed browser origins: the frontend origin and its localhost/127.0.0.1 twin."""
        origin = self.frontend_origin.rstrip("/")
        origins = {origin}
        if "localhost" in origin:
            origins.add(origin.replace("localhost", "127.0.0.1"))
        elif "127.0.0.1" in origin:
            origins.add(origin.replace("127.0.0.1", "localhost"))
        return sorted(origins)


def _env(environ: Mapping[str, str | None], name: str) -> str | None:
    """Return a stripped value, or None when unset/blank."""
    value = environ.get(name)
    if value is None or value.strip() == "":
        return None
    return value.strip()


def build_settings(
    env_file: Path | None = BACKEND_DIR / ".env",
    environ: Mapping[str, str | None] | None = None,
) -> Settings:
    """Build ``Settings`` from the process environment (and ``env_file`` if present).

    Real environment variables win over values in the file. Pass ``environ`` to read from a
    mapping instead of the process environment (the file is then not loaded); tests use this to
    read ``backend/.env`` without being affected by variables set for unit tests.
    Raises ``ConfigurationError`` with a readable message when something is missing or invalid.
    """
    if environ is None:
        if env_file is not None:
            load_dotenv(env_file, override=False)
        environ = os.environ

    def env(name: str) -> str | None:
        return _env(environ, name)

    raw: dict[str, object] = {
        "aws_region": env("AWS_REGION") or "us-east-1",
        "s3_bucket_name": env("S3_BUCKET_NAME") or "",
        "s3_prefix": env("S3_PREFIX") or "",
        "bedrock_knowledge_base_id": env("BEDROCK_KNOWLEDGE_BASE_ID") or "",
        "bedrock_data_source_id": env("BEDROCK_DATA_SOURCE_ID") or "",
        "aws_context_agent_context_id": env("AWS_CONTEXT_AGENT_CONTEXT_ID") or "",
        "aws_context_connection_name": env("AWS_CONTEXT_CONNECTION_NAME") or "",
        "frontend_origin": env("FRONTEND_ORIGIN") or "http://localhost:5173",
        "preview_url_expiry_seconds": env("PREVIEW_URL_EXPIRY_SECONDS") or 300,
        "upload_max_bytes": env("UPLOAD_MAX_BYTES") or 10 * 1024 * 1024,
        "ingestion_timeout_seconds": env("INGESTION_TIMEOUT_SECONDS") or 900,
        "indexing_grace_seconds": env("INDEXING_GRACE_SECONDS") or 120,
        "context_verification_timeout_seconds": env("CONTEXT_VERIFICATION_TIMEOUT_SECONDS") or 600,
        "context_extraction_grace_seconds": env("CONTEXT_EXTRACTION_GRACE_SECONDS") or 180,
        "assistant_rate_limit_per_minute": env("ASSISTANT_RATE_LIMIT_PER_MINUTE") or 10,
        "upload_rate_limit_per_minute": env("UPLOAD_RATE_LIMIT_PER_MINUTE") or 5,
        "ingest_rate_limit_per_minute": env("INGEST_RATE_LIMIT_PER_MINUTE") or 5,
        "upload_max_concurrent": env("UPLOAD_MAX_CONCURRENT") or 2,
        "comparison_db_path": env("COMPARISON_DB_PATH") or "data/comparison.db",
        "document_deletion_enabled": env("DOCUMENT_DELETION_ENABLED") or False,
        "operations_db_path": env("OPERATIONS_DB_PATH") or "data/operations.db",
        "context_graph_deletion_enabled": env("CONTEXT_GRAPH_DELETION_ENABLED") or False,
        "context_review_hold_confirmed": env("CONTEXT_REVIEW_HOLD_CONFIRMED") or False,
        "graph_backup_dir": env("GRAPH_BACKUP_DIR") or "data/graph_backups",
        "graph_cleanup_max_nodes": env("GRAPH_CLEANUP_MAX_NODES") or 100,
    }
    require_local_origin(str(raw["frontend_origin"]))
    try:
        return Settings(**raw)
    except ValidationError as exc:
        problems = sorted(
            {_ENV_NAMES.get(str(e["loc"][0]), str(e["loc"][0])) for e in exc.errors() if e.get("loc")}
        )
        raise ConfigurationError(
            "Missing or invalid configuration: "
            + ", ".join(problems)
            + ". Copy backend\\.env.example to backend\\.env and check the values."
        ) from None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings, built once."""
    return build_settings()
