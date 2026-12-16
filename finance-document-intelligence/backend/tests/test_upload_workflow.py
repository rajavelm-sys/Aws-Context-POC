"""The whole path of one document, with every AWS call stubbed: upload, Knowledge Base sync, Context ingestion, extraction.

The real UploadService, IngestionService, ContextReadinessService and ContextService run against botocore's Stubber, which checks
every request and response against the AWS service models. A call that a test does not queue fails the test, so "nothing was sent
to AWS Context" is proven by the absence of a queued response.

The status moves forward only when AWS says so:  UPLOADED -> INGESTION_IN_PROGRESS -> INGESTION_COMPLETED (the Knowledge Base lists
the document as INDEXED) -> CONTEXT_PROCESSING (no Document node yet) -> CONTEXT_EXTRACTING (the node is there, its entities are
not) -> GRAPH_UPDATED (the entities and relationships are there).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app import dependencies
from app.aws.context_service import ContextService
from app.aws.knowledge_base_ingestion import KnowledgeBaseIngestion
from app.aws.s3_service import S3Service
from app.schemas.upload import ContextStatus, ProcessingStatus
from app.services.context_readiness import ContextReadinessService
from app.services.document_service import DocumentService
from app.services.ingestion_service import IngestionService
from app.services.upload_service import UploadService
from app.utils.cache import TTLCache
from app.utils.exceptions import Conflict
from tests.helpers import BUCKET, make_clients, make_settings, search_response, stub, traverse_item, traverse_response
from tests.test_context_readiness import NEW_ID, change_set, connection_item, context_body
from tests.test_context_status import NODE_ID, Mono, document_node
from tests.test_ingestion import (
    AFTER, DOCUMENT_ID, JOB, JOBS_PARAMS, KB_PARAMS, KEY, OTHER_URI, START_PARAMS, URI, Clock, head_response, job_body, jobs_list, kb_detail, kb_list,
)
from tests.test_upload import EXISTING, checksum_b64, make_pdf, put_params
from tests.test_upload import head_response as upload_head_response

ENTITY_ID = "organization:3ecd33af1f94bafb"
RELATED = "AWS::CONTEXT::RELATED_TO"


class Flow:
    """One backend with stubbed AWS. ``poll`` is one browser request for the document's processing status."""

    def __init__(self, **settings) -> None:
        self.settings = make_settings(aws_context_agent_context_id=NEW_ID, **settings)
        clients = make_clients(self.settings)
        self.s3, self.agent, self.ctx = stub(clients.s3), stub(clients.bedrock_agent), stub(clients.context)
        self.mono = Mono()
        s3 = S3Service(clients, self.settings)
        documents = DocumentService(s3, self.settings)
        self.upload = UploadService(s3, documents, self.settings)
        self.readiness = ContextReadinessService(clients, self.settings, monotonic=self.mono)
        self.ingestion = IngestionService(
            documents, KnowledgeBaseIngestion(clients, self.settings), self.settings, clock=Clock(AFTER + timedelta(minutes=1)),
            context=ContextService(clients, self.settings), monotonic=self.mono,
            found_cache=TTLCache(300, clock=self.mono), missing_cache=TTLCache(5, clock=self.mono), extracted_cache=TTLCache(300, clock=self.mono),
            readiness=self.readiness, verify_extraction=True,
        )

    # ---- queued AWS answers ------------------------------------------------------------------------------------ #
    def s3_head(self) -> None:
        self.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})

    def kb(self, status: str | None) -> None:
        listed = kb_detail(URI, status) if status else kb_detail(OTHER_URI)
        self.agent.add_response("list_knowledge_base_documents", kb_list(listed), KB_PARAMS)

    def poll_head(self, kb_status: str | None, jobs=None) -> None:
        """The two calls every status request starts with, and the job list when the document is not indexed."""
        self.s3_head()
        self.kb(kb_status)
        if kb_status != "INDEXED":
            self.agent.add_response("list_ingestion_jobs", jobs if jobs is not None else jobs_list(), JOBS_PARAMS)

    def readiness_calls(self, *, published: int = 0, pending: int = 0) -> None:
        self.ctx.add_response("get_agent_context", context_body())
        self.ctx.add_response("list_connections", {"items": [connection_item()]})
        self.ctx.add_response("list_change_sets", {"items": [change_set()] * published})
        if not published:
            self.ctx.add_response("list_change_sets", {"items": []})  # the DATA_SOURCE_INGESTION actor
            self.in_flight(pending)

    def in_flight(self, pending: int = 0) -> None:
        for status in ("PENDING", "DRAFT", "AUTHORIZED"):
            self.ctx.add_response("list_change_sets", {"items": [change_set(status=status)] * (pending if status == "PENDING" else 0)})

    def node_found(self) -> None:
        self.ctx.add_response("search_agent_context", search_response([document_node()]))

    def node_missing(self) -> None:
        self.ctx.add_response("search_agent_context", search_response([]))

    def extracted(self) -> None:
        self.ctx.add_response("traverse_agent_context", traverse_response([traverse_item(ENTITY_ID, "AWS::CONTEXT::ORGANIZATION", [(ENTITY_ID, NODE_ID, RELATED)], name="Nova Industrial Components")]))

    def not_extracted(self) -> None:
        self.ctx.add_response("traverse_agent_context", traverse_response([]))

    def poll(self):
        return self.ingestion.status(DOCUMENT_ID)

    def finished(self) -> None:
        for stubber in (self.s3, self.agent, self.ctx):
            stubber.assert_no_pending_responses()

    def start_ingestion(self) -> None:
        self.s3_head()
        self.kb(None)
        self.agent.add_response("list_ingestion_jobs", jobs_list(), JOBS_PARAMS)
        self.agent.add_response("start_ingestion_job", {"ingestionJob": job_body(status="STARTING", started=AFTER + timedelta(minutes=1))}, START_PARAMS)


# --------------------------------------------------------------------------- #
# The happy path, one stage at a time
# --------------------------------------------------------------------------- #
def test_the_whole_path_from_upload_to_an_extracted_graph_moves_forward_only_when_aws_says_so():
    flow = Flow()
    data = make_pdf()

    # 1-4. validate, store in S3, confirm what S3 holds, and record the key
    flow.s3.add_response("list_objects_v2", EXISTING, {"Bucket": BUCKET, "Prefix": flow.settings.s3_prefix, "MaxKeys": 1000})
    flow.s3.add_response("put_object", {"ETag": '"c0ffee"', "ChecksumSHA256": checksum_b64(data)}, put_params(KEY, data))
    flow.s3.add_response("head_object", upload_head_response(data), {"Bucket": BUCKET, "Key": KEY, "ChecksumMode": "ENABLED"})
    uploaded = flow.upload.upload(category="invoices", filename="INV-004.pdf", data=data)
    assert uploaded.status is ProcessingStatus.UPLOADED and uploaded.document.s3_key == KEY and uploaded.document.document_id == DOCUMENT_ID
    flow.finished()  # the upload itself starts nothing in the Knowledge Base and does not touch AWS Context

    # 5-6. start the data source ingestion job; its id and status are recorded
    flow.start_ingestion()
    started = flow.ingestion.ingest(DOCUMENT_ID)
    assert started.status is ProcessingStatus.INGESTION_IN_PROGRESS and started.ingestion_job_id == JOB and started.started_by_this_request
    assert started.ingestion_job_status == "STARTING" and started.context_status is None
    flow.finished()

    # 7. the job is running: still the Knowledge Base's step, and AWS Context is not asked
    flow.poll_head(None, jobs_list(job_body(status="IN_PROGRESS", started=AFTER)))
    running = flow.poll()
    assert running.status is ProcessingStatus.INGESTION_IN_PROGRESS and running.context_status is None and running.entities_extracted is None
    flow.finished()

    # 7-8. the Knowledge Base lists the document as INDEXED. The context is ACTIVE and connected but has ingested nothing yet (the first
    # document): that is waiting, not a failure, and the Document node is not there.
    flow.poll_head("INDEXED")
    flow.readiness_calls(published=0)
    flow.node_missing()
    waiting = flow.poll()
    assert waiting.ingestion_status is ProcessingStatus.INGESTION_COMPLETED and waiting.knowledge_base_document_status == "INDEXED"
    assert waiting.status is ProcessingStatus.CONTEXT_PROCESSING and waiting.context_status is ContextStatus.PROCESSING and waiting.poll_after_seconds == 10
    flow.finished()

    # 9. the Document node appears but nothing was extracted from it yet: NOT completed
    flow.mono.advance(6)
    flow.poll_head("INDEXED")
    flow.node_found()
    flow.not_extracted()
    flow.in_flight(0)
    extracting = flow.poll()
    assert extracting.status is ProcessingStatus.CONTEXT_EXTRACTING and extracting.context_status is ContextStatus.EXTRACTING
    assert extracting.context_node_id == NODE_ID and extracting.reason == "extracting_entities" and extracting.poll_after_seconds == 10
    assert extracting.entities_extracted is None
    flow.finished()

    # 9-10. the entities and relationships are there: now, and only now, it is completed, with the counts AWS shows
    flow.mono.advance(30)
    flow.poll_head("INDEXED")
    flow.extracted()
    completed = flow.poll()
    assert completed.status is ProcessingStatus.GRAPH_UPDATED and completed.context_status is ContextStatus.COMPLETED
    assert (completed.entities_extracted, completed.relationships_extracted) == (1, 1) and completed.poll_after_seconds is None
    assert "1 connected entity and 1 relationship" in completed.message
    flow.finished()

    # the result is remembered: another browser polling the same document asks AWS Context nothing more
    flow.poll_head("INDEXED")
    again = flow.poll()
    assert again.status is ProcessingStatus.GRAPH_UPDATED and again.entities_extracted == 1
    flow.finished()


# --------------------------------------------------------------------------- #
# Extraction is not assumed
# --------------------------------------------------------------------------- #
def at_extraction(flow: Flow) -> None:
    """Bring a flow to the point where the Document node was found and nothing was extracted yet."""
    flow.poll_head("INDEXED")
    flow.readiness_calls(published=0)
    flow.node_found()
    flow.not_extracted()
    flow.in_flight(0)
    assert flow.poll().status is ProcessingStatus.CONTEXT_EXTRACTING


def test_a_document_is_not_completed_early_when_nothing_was_extracted_within_the_grace_period():
    flow = Flow(context_extraction_grace_seconds=180)
    at_extraction(flow)
    flow.mono.advance(179)
    flow.poll_head("INDEXED")
    flow.not_extracted()
    flow.in_flight(0)
    assert flow.poll().status is ProcessingStatus.CONTEXT_EXTRACTING
    flow.finished()


def test_a_document_with_nothing_extracted_completes_with_zero_and_says_so_once_nothing_is_in_flight_and_the_grace_period_passed():
    flow = Flow(context_extraction_grace_seconds=180)
    at_extraction(flow)
    flow.mono.advance(181)
    flow.poll_head("INDEXED")
    flow.not_extracted()
    flow.in_flight(0)
    result = flow.poll()
    assert result.status is ProcessingStatus.GRAPH_UPDATED and result.context_status is ContextStatus.COMPLETED
    assert (result.entities_extracted, result.relationships_extracted) == (0, 0) and result.reason == "no_entities_extracted"
    assert "extracted no entities" in result.message and "only the Document node" in result.message
    flow.finished()


def test_change_sets_still_being_processed_keep_the_document_extracting_even_after_the_grace_period():
    flow = Flow(context_extraction_grace_seconds=30)
    at_extraction(flow)
    flow.mono.advance(200)  # far past the grace period, still inside the 300 s "Document node found" memory
    flow.poll_head("INDEXED")
    flow.not_extracted()
    flow.in_flight(pending=1)
    assert flow.poll().status is ProcessingStatus.CONTEXT_EXTRACTING
    flow.finished()


def test_a_temporary_error_while_reading_the_relationships_is_never_read_as_nothing_extracted():
    flow = Flow(context_extraction_grace_seconds=0)
    flow.poll_head("INDEXED")
    flow.readiness_calls(published=0)
    flow.node_found()
    flow.ctx.add_client_error("traverse_agent_context", "ThrottlingException", "slow down", 429)
    result = flow.poll()
    assert result.status is ProcessingStatus.CONTEXT_EXTRACTING and result.reason == "extraction_check_unavailable" and result.entities_extracted is None
    flow.finished()


def test_an_unknown_in_flight_count_is_not_a_reason_to_complete():
    flow = Flow(context_extraction_grace_seconds=0)
    flow.poll_head("INDEXED")
    flow.readiness_calls(published=0)
    flow.node_found()
    flow.not_extracted()
    flow.ctx.add_client_error("list_change_sets", "InternalServerException", "boom", 500)
    assert flow.poll().status is ProcessingStatus.CONTEXT_EXTRACTING
    flow.finished()


# --------------------------------------------------------------------------- #
# Failures are reported, never hidden
# --------------------------------------------------------------------------- #
def test_a_failed_knowledge_base_job_is_a_failure_and_aws_context_is_never_asked():
    flow = Flow()
    flow.poll_head(None, jobs_list(job_body(status="FAILED", started=AFTER, reasons=["no access to the bucket"])))
    result = flow.poll()
    assert result.status is ProcessingStatus.FAILED and result.reason == "ingestion_failed" and result.context_status is None
    flow.finished()  # no Context call was queued, so none was made


def test_a_failed_job_can_be_retried_and_starts_a_new_job():
    flow = Flow()
    flow.poll_head(None, jobs_list(job_body(status="FAILED", started=AFTER, reasons=["boom"])))
    assert flow.poll().status is ProcessingStatus.FAILED
    flow.s3_head()
    flow.kb(None)
    flow.agent.add_response("list_ingestion_jobs", jobs_list(job_body(status="FAILED", started=AFTER)), JOBS_PARAMS)
    flow.agent.add_response("start_ingestion_job", {"ingestionJob": job_body(job_id="NEWJOB0001", status="STARTING", started=AFTER + timedelta(minutes=1))}, START_PARAMS)
    retried = flow.ingestion.ingest(DOCUMENT_ID)
    assert retried.status is ProcessingStatus.INGESTION_IN_PROGRESS and retried.ingestion_job_id == "NEWJOB0001" and retried.started_by_this_request
    flow.finished()


def test_a_context_that_does_not_exist_fails_at_once_with_its_own_message_instead_of_waiting_out_the_timeout():
    flow = Flow()
    flow.poll_head("INDEXED")
    flow.ctx.add_client_error("get_agent_context", "ResourceNotFoundException", "not found", 404)
    result = flow.poll()
    assert result.status is ProcessingStatus.FAILED and result.context_status is ContextStatus.FAILED and result.reason == "context_not_ready"
    assert NEW_ID in result.error_message and "console" in result.error_message
    flow.finished()  # the Document node was not even searched for


def test_a_context_that_is_not_active_fails_at_once():
    flow = Flow()
    flow.poll_head("INDEXED")
    flow.ctx.add_response("get_agent_context", context_body(status="CREATING"))
    result = flow.poll()
    assert result.status is ProcessingStatus.FAILED and result.reason == "context_not_ready" and "CREATING" in result.error_message
    flow.finished()


def test_a_connection_that_is_not_ready_fails_at_once():
    flow = Flow()
    flow.poll_head("INDEXED")
    flow.ctx.add_response("get_agent_context", context_body())
    flow.ctx.add_response("list_connections", {"items": [connection_item("UPDATING")]})
    result = flow.poll()
    assert result.status is ProcessingStatus.FAILED and result.reason == "context_not_ready" and "UPDATING" in result.error_message
    flow.finished()


def test_a_document_node_that_never_appears_fails_after_the_timeout_with_a_retryable_message():
    flow = Flow(context_verification_timeout_seconds=60)
    flow.poll_head("INDEXED")
    flow.readiness_calls(published=0)
    flow.node_missing()
    assert flow.poll().status is ProcessingStatus.CONTEXT_PROCESSING
    flow.mono.advance(61)
    flow.poll_head("INDEXED")
    flow.node_missing()
    result = flow.poll()
    assert result.status is ProcessingStatus.FAILED and result.reason == "context_not_updated" and "may still appear" in result.error_message
    flow.finished()


# --------------------------------------------------------------------------- #
# Nothing is overwritten, and the upload never starts anything by itself
# --------------------------------------------------------------------------- #
def test_an_existing_name_is_refused_and_nothing_is_written_or_ingested():
    flow = Flow()
    flow.s3.add_response("list_objects_v2", EXISTING)
    with pytest.raises(Conflict) as caught:
        flow.upload.upload(category="invoices", filename="INV-001.pdf", data=make_pdf())
    assert caught.value.details["reason"] == "name_exists"
    flow.finished()  # no put_object, no Knowledge Base call, no Context call was queued


def test_the_upload_service_is_given_only_s3_and_the_document_list():
    """Uploading and ingesting are separate calls: the upload service holds no Knowledge Base client and no Context client."""
    import inspect

    assert list(inspect.signature(UploadService.__init__).parameters) == ["self", "s3", "documents", "settings"]


def test_the_graph_says_why_it_is_empty_when_the_context_is_not_ready():
    from types import SimpleNamespace

    from app.services.graph_service import GraphService

    not_ready = SimpleNamespace(check=lambda: SimpleNamespace(ready=False, message="The graph is empty: upload documents and wait."))
    ready = SimpleNamespace(check=lambda: SimpleNamespace(ready=True, message="ready"))
    assert GraphService(SimpleNamespace(), readiness=not_ready)._why_empty() == "The graph is empty: upload documents and wait."
    assert GraphService(SimpleNamespace(), readiness=ready)._why_empty() is None
    assert GraphService(SimpleNamespace())._why_empty() is None

    def broken():
        raise Conflict("aws down")

    assert GraphService(SimpleNamespace(), readiness=SimpleNamespace(check=broken))._why_empty() is None  # a failed check is not a reason


def test_the_extraction_grace_period_is_a_setting_with_a_safe_default():
    from app.config import build_settings

    base = {"S3_BUCKET_NAME": BUCKET, "BEDROCK_KNOWLEDGE_BASE_ID": "k", "BEDROCK_DATA_SOURCE_ID": "d", "AWS_CONTEXT_AGENT_CONTEXT_ID": NEW_ID, "AWS_CONTEXT_CONNECTION_NAME": "c"}
    assert build_settings(env_file=None, environ=base).context_extraction_grace_seconds == 180
    assert build_settings(env_file=None, environ={**base, "CONTEXT_EXTRACTION_GRACE_SECONDS": "60"}).context_extraction_grace_seconds == 60


def test_the_status_route_returns_the_new_fields(tmp_path):
    from tests.helpers import app_with

    flow = Flow()
    flow.poll_head("INDEXED")
    flow.readiness_calls(published=0)
    flow.node_found()
    flow.extracted()
    client = app_with({dependencies.provide_ingestion_service: flow.ingestion})
    body = client.get(f"/api/documents/{DOCUMENT_ID}/ingestion-status").json()
    assert body["status"] == "GRAPH_UPDATED" and body["context_status"] == "COMPLETED"
    assert body["entities_extracted"] == 1 and body["relationships_extracted"] == 1 and body["context_node_id"] == NODE_ID
