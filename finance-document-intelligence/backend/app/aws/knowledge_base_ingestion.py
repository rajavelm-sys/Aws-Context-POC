"""Knowledge Base ingestion (control plane) for the existing knowledge base and data source.

Operations used (all on the ``bedrock-agent`` client, all checked by the guard):

* ``StartIngestionJob``           - the only write. It asks the data source to read the S3 prefix again; it changes no
                                    configuration. It raises ``ConflictException`` while another job is running.
* ``GetIngestionJob``             - the status and statistics of one job.
* ``ListIngestionJobs``           - the most recent jobs, newest first (used to find a running job).
* ``ListKnowledgeBaseDocuments``  - the indexing status of every document, each identified by its S3 URI. This is
                                    what confirms that one specific document is INDEXED.

Nothing here logs document names, contents or failure details: only job ids and statuses.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from app.aws.aws_clients import AwsClients
from app.config import Settings
from app.utils.exceptions import AwsServiceUnavailable, translate_aws_error

logger = logging.getLogger("finance_intelligence.ingestion")

ACTIVE_JOB_STATUSES = frozenset({"STARTING", "IN_PROGRESS", "STOPPING"})
DOCUMENT_INDEXED = "INDEXED"
# Document statuses that mean "the Knowledge Base is still working on it".
DOCUMENT_WORKING_STATUSES = frozenset({"PENDING", "STARTING", "IN_PROGRESS"})
# Document statuses that mean it will not become INDEXED without another ingestion.
DOCUMENT_FAILED_STATUSES = frozenset({"FAILED", "PARTIALLY_INDEXED", "METADATA_PARTIALLY_INDEXED", "METADATA_UPDATE_FAILED", "IGNORED"})

RECENT_JOBS = 10  # how many of the newest jobs are looked at to find a running one
LIST_PAGE_SIZE = 100
MAX_LIST_PAGES = 50  # 5,000 documents; beyond that a document cannot be confirmed, so it is an error
MAX_FAILURE_REASONS = 5
MAX_REASON_LENGTH = 300
START_DESCRIPTION = "Started by Finance Document Intelligence after a document upload."


class IngestionJobConflict(Exception):
    """StartIngestionJob answered ConflictException: a job is already running for this data source."""


@dataclass(frozen=True)
class IngestionJob:
    job_id: str
    status: str
    started_at: datetime | None = None
    updated_at: datetime | None = None
    statistics: dict[str, int] = field(default_factory=dict)
    failure_reasons: tuple[str, ...] = ()

    @property
    def active(self) -> bool:
        return self.status in ACTIVE_JOB_STATUSES


@dataclass(frozen=True)
class KbDocument:
    status: str
    status_reason: str | None = None
    updated_at: datetime | None = None


def _job(raw: dict[str, Any]) -> IngestionJob:
    reasons = tuple(str(r)[:MAX_REASON_LENGTH] for r in (raw.get("failureReasons") or [])[:MAX_FAILURE_REASONS])
    return IngestionJob(
        job_id=str(raw["ingestionJobId"]),
        status=str(raw["status"]),
        started_at=raw.get("startedAt"),
        updated_at=raw.get("updatedAt"),
        statistics={k: int(v) for k, v in (raw.get("statistics") or {}).items() if isinstance(v, (int, float))},
        failure_reasons=reasons,
    )


class KnowledgeBaseIngestion:
    def __init__(self, clients: AwsClients, settings: Settings) -> None:
        self._clients = clients
        self._settings = settings

    @property
    def _ids(self) -> dict[str, str]:
        return {"knowledgeBaseId": self._settings.bedrock_knowledge_base_id, "dataSourceId": self._settings.bedrock_data_source_id}

    def document_uri(self, key: str) -> str:
        """The identifier the Knowledge Base uses for an S3 object."""
        return f"s3://{self._settings.s3_bucket_name}/{key}"

    # ------------------------------------------------------------------ #
    def start_job(self) -> IngestionJob:
        """Start an ingestion job. Raises ``IngestionJobConflict`` when one is already running."""
        try:
            response = self._clients.bedrock_agent.start_ingestion_job(**self._ids, description=START_DESCRIPTION)
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) == "ConflictException":
                raise IngestionJobConflict() from exc
            raise translate_aws_error(exc, "StartIngestionJob") from exc
        except BotoCoreError as exc:
            raise translate_aws_error(exc, "StartIngestionJob") from exc
        job = _job(response["ingestionJob"])
        logger.info("ingestion job %s started (%s)", job.job_id, job.status)
        return job

    def get_job(self, job_id: str) -> IngestionJob:
        try:
            response = self._clients.bedrock_agent.get_ingestion_job(**self._ids, ingestionJobId=job_id)
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "GetIngestionJob") from exc
        return _job(response["ingestionJob"])

    def recent_jobs(self) -> list[IngestionJob]:
        """The newest jobs first."""
        try:
            response = self._clients.bedrock_agent.list_ingestion_jobs(
                **self._ids, sortBy={"attribute": "STARTED_AT", "order": "DESCENDING"}, maxResults=RECENT_JOBS
            )
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "ListIngestionJobs") from exc
        return [_job(item) for item in response.get("ingestionJobSummaries", [])]

    def list_documents(self) -> dict[str, str]:
        """Every document the Knowledge Base lists, as ``{s3 key: status}``. Only objects of the configured bucket are included."""
        head = f"s3://{self._settings.s3_bucket_name}/"
        found: dict[str, str] = {}
        token: str | None = None
        for _ in range(MAX_LIST_PAGES):
            request: dict[str, Any] = {**self._ids, "maxResults": LIST_PAGE_SIZE}
            if token:
                request["nextToken"] = token
            try:
                response = self._clients.bedrock_agent.list_knowledge_base_documents(**request)
            except (ClientError, BotoCoreError) as exc:
                raise translate_aws_error(exc, "ListKnowledgeBaseDocuments") from exc
            for detail in response.get("documentDetails", []):
                uri = str((detail.get("identifier") or {}).get("s3", {}).get("uri") or "")
                if uri.startswith(head):
                    found[uri[len(head):]] = str(detail.get("status"))
            token = response.get("nextToken")
            if not token:
                return found
        raise AwsServiceUnavailable(
            "The Knowledge Base lists too many documents to read them all.", details={"operation": "ListKnowledgeBaseDocuments"}
        )

    def find_document(self, key: str) -> KbDocument | None:
        """The Knowledge Base's record of one S3 object, or None when the Knowledge Base does not list it."""
        wanted = self.document_uri(key)
        token: str | None = None
        for _ in range(MAX_LIST_PAGES):
            request: dict[str, Any] = {**self._ids, "maxResults": LIST_PAGE_SIZE}
            if token:
                request["nextToken"] = token
            try:
                response = self._clients.bedrock_agent.list_knowledge_base_documents(**request)
            except (ClientError, BotoCoreError) as exc:
                raise translate_aws_error(exc, "ListKnowledgeBaseDocuments") from exc
            for detail in response.get("documentDetails", []):
                if str((detail.get("identifier") or {}).get("s3", {}).get("uri")) == wanted:
                    reason = detail.get("statusReason")
                    return KbDocument(
                        status=str(detail["status"]),
                        status_reason=str(reason)[:MAX_REASON_LENGTH] if reason else None,
                        updated_at=detail.get("updatedAt"),
                    )
            token = response.get("nextToken")
            if not token:
                return None
        raise AwsServiceUnavailable(
            "The Knowledge Base lists too many documents to confirm this one.",
            details={"operation": "ListKnowledgeBaseDocuments"},
        )
