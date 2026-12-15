"""Knowledge Base ingestion of an uploaded document (stubbed AWS clients, no AWS).

Every request is checked by botocore's Stubber against the real S3 and Bedrock service models. A call that a
test does not queue fails the test, so "no job was started" is proven by the absence of a queued StartIngestionJob.
"""

from datetime import timedelta

import pytest

from app.aws.knowledge_base_ingestion import START_DESCRIPTION, KnowledgeBaseIngestion
from app.aws.s3_service import S3Service
from app.dependencies import provide_ingestion_service
from app.schemas.upload import ProcessingStatus
from app.services.document_service import DocumentService
from app.services.ingestion_service import IngestionService
from app.utils.exceptions import (
    AccessDenied,
    AwsCredentialsError,
    AwsThrottled,
    Conflict,
    NotFound,
    ValidationFailed,
)
from app.utils.validators import encode_document_id
from tests.helpers import BUCKET, DS_ID, KB_ID, MODIFIED, PREFIX, app_with, make_clients, make_settings, stub

KEY = f"{PREFIX}invoices/INV-004.pdf"
DOCUMENT_ID = encode_document_id(KEY)
URI = f"s3://{BUCKET}/{KEY}"
OTHER_URI = f"s3://{BUCKET}/{PREFIX}contracts/CNT-001.pdf"
JOB = "ABCDEFGHIJ"
OLD_JOB = "ZYXWVUTSRQ"

UPLOADED_AT = MODIFIED  # the S3 object's LastModified in these tests
AFTER = UPLOADED_AT + timedelta(seconds=30)  # a job that started after the upload
BEFORE = UPLOADED_AT - timedelta(minutes=10)  # a job that started before it

IDS = {"knowledgeBaseId": KB_ID, "dataSourceId": DS_ID}


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def head_response():
    return {"ContentLength": 2809, "LastModified": UPLOADED_AT, "ETag": '"c0ffee"'}


def kb_detail(uri, status="INDEXED", reason=None):
    detail = {**IDS, "status": status, "identifier": {"dataSourceType": "S3", "s3": {"uri": uri}}, "updatedAt": UPLOADED_AT + timedelta(minutes=1)}
    if reason:
        detail["statusReason"] = reason
    return detail


def kb_list(*details, token=None):
    response = {"documentDetails": list(details)}
    if token:
        response["nextToken"] = token
    return response


def job_body(job_id=JOB, status="IN_PROGRESS", started=AFTER, updated=None, reasons=None, **stats):
    body = {
        **IDS,
        "ingestionJobId": job_id,
        "status": status,
        "startedAt": started,
        "updatedAt": updated or started,
        "statistics": {"numberOfDocumentsScanned": 13, "numberOfNewDocumentsIndexed": stats.get("indexed", 0), "numberOfDocumentsFailed": stats.get("failed", 0)},
    }
    if reasons:
        body["failureReasons"] = reasons
    return body


def jobs_list(*jobs):
    return {"ingestionJobSummaries": [{k: v for k, v in j.items() if k != "failureReasons"} for j in jobs]}


KB_PARAMS = {**IDS, "maxResults": 100}
JOBS_PARAMS = {**IDS, "sortBy": {"attribute": "STARTED_AT", "order": "DESCENDING"}, "maxResults": 10}
START_PARAMS = {**IDS, "description": START_DESCRIPTION}


@pytest.fixture()
def parts():
    settings = make_settings()
    clients = make_clients(settings)
    s3_stub, agent_stub = stub(clients.s3), stub(clients.bedrock_agent)
    s3 = S3Service(clients, settings)
    clock = Clock(AFTER + timedelta(minutes=1))
    service = IngestionService(DocumentService(s3, settings), KnowledgeBaseIngestion(clients, settings), settings, clock=clock)

    class P:
        pass

    p = P()
    p.settings, p.s3, p.agent, p.service, p.clock = settings, s3_stub, agent_stub, service, clock

    def queue(kb=None, jobs=None, *, head=True):
        """The calls every request starts with: the object check, then the Knowledge Base's document list."""
        if head:
            s3_stub.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
        agent_stub.add_response("list_knowledge_base_documents", kb if kb is not None else kb_list(kb_detail(OTHER_URI)), KB_PARAMS)
        if jobs is not None:
            agent_stub.add_response("list_ingestion_jobs", jobs, JOBS_PARAMS)

    p.queue = queue
    return p


def done(p):
    p.s3.assert_no_pending_responses()
    p.agent.assert_no_pending_responses()


# =========================================================================== #
# Status: when is a document INGESTION_COMPLETED?
# =========================================================================== #
def test_a_document_is_completed_only_when_the_knowledge_base_lists_it_as_indexed(parts):
    parts.queue(kb_list(kb_detail(OTHER_URI), kb_detail(URI, "INDEXED")))  # no job call is queued: none is needed
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_COMPLETED
    assert result.knowledge_base_document_status == "INDEXED"
    assert result.poll_after_seconds is None and result.reason is None
    assert result.document.s3_key == KEY
    done(parts)


def test_other_documents_being_indexed_do_not_complete_this_one(parts):
    """Only the exact S3 URI counts: the neighbours are INDEXED, this document is not listed."""
    parts.queue(kb_list(kb_detail(OTHER_URI, "INDEXED"), kb_detail(URI + ".bak", "INDEXED")), jobs_list(job_body(status="COMPLETE", updated=AFTER + timedelta(seconds=20))))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is not ProcessingStatus.INGESTION_COMPLETED
    done(parts)


def test_a_job_that_completed_is_not_enough_while_the_document_is_still_being_awaited(parts):
    parts.queue(None, jobs_list(job_body(status="COMPLETE", updated=parts.clock.now - timedelta(seconds=30))))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_IN_PROGRESS
    assert result.reason == "waiting_for_index" and result.ingestion_job_status == "COMPLETE"
    assert result.poll_after_seconds == 10
    done(parts)


def test_the_document_is_reported_failed_when_it_is_still_not_indexed_after_the_grace_period(parts):
    parts.queue(None, jobs_list(job_body(status="COMPLETE", updated=parts.clock.now - timedelta(seconds=121))))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.FAILED and result.reason == "document_not_indexed"
    assert "not listed" in result.message and "Start ingestion again" in result.message
    assert result.poll_after_seconds is None
    done(parts)


def test_monitoring_continues_while_the_knowledge_base_is_still_indexing_the_document(parts):
    parts.queue(kb_list(kb_detail(URI, "PENDING")), jobs_list(job_body(status="COMPLETE", updated=parts.clock.now - timedelta(minutes=5))))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_IN_PROGRESS and result.knowledge_base_document_status == "PENDING"
    assert result.reason == "waiting_for_index"
    done(parts)


def test_a_document_the_knowledge_base_reports_failed_is_failed_with_its_reason(parts):
    parts.queue(kb_list(kb_detail(URI, "FAILED", reason="Unable to parse the file")), jobs_list(job_body(status="COMPLETE", failed=1)))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.FAILED and result.reason == "document_failed"
    assert result.failure_reasons == ["Unable to parse the file"]
    assert result.statistics["numberOfDocumentsFailed"] == 1
    done(parts)


# =========================================================================== #
# Status: running, failed, stopped and timed out jobs
# =========================================================================== #
@pytest.mark.parametrize("job_status", ["STARTING", "IN_PROGRESS", "STOPPING"])
def test_a_running_job_means_ingestion_is_in_progress(parts, job_status):
    parts.queue(None, jobs_list(job_body(status=job_status)))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_IN_PROGRESS
    assert result.ingestion_job_id == JOB and result.ingestion_job_status == job_status
    assert result.poll_after_seconds == 10
    done(parts)


def test_a_job_that_runs_too_long_is_reported_failed_as_a_timeout(parts):
    parts.clock.now = AFTER + timedelta(hours=2)
    started = parts.clock.now - timedelta(seconds=parts.settings.ingestion_timeout_seconds + 1)  # after the upload, so it counts
    parts.queue(None, jobs_list(job_body(status="IN_PROGRESS", started=started)))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.FAILED and result.reason == "ingestion_timeout"
    assert "check again later" in result.message
    done(parts)


def test_just_inside_the_timeout_is_still_in_progress(parts):
    parts.clock.now = AFTER + timedelta(hours=2)
    started = parts.clock.now - timedelta(seconds=parts.settings.ingestion_timeout_seconds - 1)
    parts.queue(None, jobs_list(job_body(status="IN_PROGRESS", started=started)))
    assert parts.service.status(DOCUMENT_ID).status is ProcessingStatus.INGESTION_IN_PROGRESS


def test_a_failed_job_is_failed_and_its_reasons_are_returned_shortened(parts):
    parts.queue(None, jobs_list(job_body(status="FAILED")))
    # The list summary has no failure reasons; follow the job by id to read them.
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(), KB_PARAMS)
    parts.agent.add_response("get_ingestion_job", {"ingestionJob": job_body(status="FAILED", reasons=["x" * 500, "second", "3", "4", "5", "6"])}, {**IDS, "ingestionJobId": JOB})
    parts.service.status(DOCUMENT_ID)  # consumes the first set
    result = parts.service.status(DOCUMENT_ID, JOB)
    assert result.status is ProcessingStatus.FAILED and result.reason == "ingestion_failed"
    assert len(result.failure_reasons) == 5 and len(result.failure_reasons[0]) == 300
    done(parts)


def test_a_stopped_job_is_failed_with_a_restart_hint(parts):
    parts.queue(None, jobs_list(job_body(status="STOPPED")))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.FAILED and result.reason == "ingestion_stopped"
    assert "Start ingestion again" in result.message
    done(parts)


# =========================================================================== #
# Status: nothing to follow
# =========================================================================== #
def test_a_document_that_was_never_ingested_is_still_uploaded_and_nothing_is_started(parts):
    parts.queue(None, jobs_list(job_body(job_id=OLD_JOB, status="COMPLETE", started=BEFORE)))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.UPLOADED and result.ingestion_job_id is None
    assert "not been ingested" in result.message
    done(parts)  # a StartIngestionJob would have failed the test: none was queued


def test_a_running_job_that_started_before_the_upload_is_not_followed(parts):
    parts.queue(None, jobs_list(job_body(status="IN_PROGRESS", started=BEFORE)))
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.UPLOADED and result.reason == "ingestion_busy"
    assert result.ingestion_job_id is None
    done(parts)


def test_the_newest_job_that_can_include_the_document_is_the_one_followed(parts):
    parts.queue(None, jobs_list(job_body(job_id=JOB, status="IN_PROGRESS", started=AFTER + timedelta(seconds=5)), job_body(job_id=OLD_JOB, status="COMPLETE", started=BEFORE)))
    assert parts.service.status(DOCUMENT_ID).ingestion_job_id == JOB
    done(parts)


def test_a_document_the_knowledge_base_is_processing_without_a_known_job_is_in_progress(parts):
    parts.queue(kb_list(kb_detail(URI, "IN_PROGRESS")), jobs_list())
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_IN_PROGRESS
    done(parts)


def test_the_document_is_found_on_a_later_page_of_the_knowledge_base_list(parts):
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(OTHER_URI), token="page2"), KB_PARAMS)
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), {**KB_PARAMS, "nextToken": "page2"})
    assert parts.service.status(DOCUMENT_ID).status is ProcessingStatus.INGESTION_COMPLETED
    done(parts)


def test_a_specific_job_can_be_followed_by_id(parts):
    parts.queue(None)
    parts.agent.add_response("get_ingestion_job", {"ingestionJob": job_body(status="IN_PROGRESS")}, {**IDS, "ingestionJobId": JOB})
    result = parts.service.status(DOCUMENT_ID, JOB)
    assert result.ingestion_job_id == JOB and result.status is ProcessingStatus.INGESTION_IN_PROGRESS
    done(parts)


@pytest.mark.parametrize("bad", ["", "short", "has space!", "../../etc", "ABCDEFGHIJK", "ABCDEFGHI;"])
def test_a_malformed_job_id_is_refused_before_any_aws_call(parts, bad):
    with pytest.raises(ValidationFailed):
        parts.service.status(DOCUMENT_ID, bad)
    done(parts)


def test_an_unknown_job_id_is_a_not_found(parts):
    parts.queue(None)
    parts.agent.add_client_error("get_ingestion_job", service_error_code="ResourceNotFoundException", service_message="not found", http_status_code=404)
    with pytest.raises(NotFound):
        parts.service.status(DOCUMENT_ID, JOB)


# =========================================================================== #
# Invalid documents
# =========================================================================== #
@pytest.mark.parametrize("bad", ["", "not base64!", "../x", "a" * 3000, "Zm9v"])
def test_an_invalid_document_id_is_refused_before_any_aws_call(parts, bad):
    for call in (parts.service.status, parts.service.ingest):
        with pytest.raises(ValidationFailed):
            call(bad)
    done(parts)


def test_a_document_that_is_not_in_s3_is_not_found_and_the_knowledge_base_is_not_asked(parts):
    for call in (parts.service.status, parts.service.ingest):
        parts.s3.add_client_error("head_object", service_error_code="404", service_message="Not Found", http_status_code=404)
        with pytest.raises(NotFound):
            call(DOCUMENT_ID)
    done(parts)  # no Knowledge Base call was queued, so none was made


# =========================================================================== #
# Starting ingestion
# =========================================================================== #
def test_ingestion_is_started_for_an_uploaded_document_and_the_job_id_is_returned(parts):
    parts.queue(None, jobs_list(job_body(job_id=OLD_JOB, status="COMPLETE", started=BEFORE)))
    parts.agent.add_response("start_ingestion_job", {"ingestionJob": job_body(status="STARTING", started=parts.clock.now)}, START_PARAMS)
    result = parts.service.ingest(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_IN_PROGRESS
    assert result.ingestion_job_id == JOB and result.ingestion_job_status == "STARTING"
    assert result.started_by_this_request is True and result.attached_to_running_job is False
    assert result.poll_after_seconds == 10
    done(parts)


def test_starting_never_reports_success_just_because_the_job_started(parts):
    parts.queue(None, jobs_list())
    parts.agent.add_response("start_ingestion_job", {"ingestionJob": job_body(status="COMPLETE", started=parts.clock.now, updated=parts.clock.now)}, START_PARAMS)
    # Even a job that already says COMPLETE is not "ingestion completed": the document must be listed as INDEXED.
    result = parts.service.ingest(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_IN_PROGRESS and result.reason == "waiting_for_index"
    done(parts)


def test_an_already_indexed_document_starts_nothing(parts):
    parts.queue(kb_list(kb_detail(URI, "INDEXED")))  # no job list and no start are queued
    result = parts.service.ingest(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_COMPLETED and result.started_by_this_request is False
    done(parts)


def test_a_job_that_is_already_running_and_can_include_the_document_is_followed_not_duplicated(parts):
    parts.queue(None, jobs_list(job_body(status="IN_PROGRESS", started=AFTER)))
    result = parts.service.ingest(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_IN_PROGRESS
    assert result.attached_to_running_job is True and result.started_by_this_request is False and result.ingestion_job_id == JOB
    done(parts)


def test_a_running_job_that_started_before_the_upload_blocks_a_new_job_with_a_retry_hint(parts):
    parts.queue(None, jobs_list(job_body(job_id=OLD_JOB, status="IN_PROGRESS", started=BEFORE)))
    with pytest.raises(Conflict) as info:
        parts.service.ingest(DOCUMENT_ID)
    assert info.value.details["reason"] == "ingestion_busy"
    assert info.value.details["ingestion_job_id"] == OLD_JOB and info.value.details["retry_after_seconds"] == 30
    assert "Try again" in info.value.message
    done(parts)


def test_a_second_request_does_not_start_a_second_job(parts):
    parts.queue(None, jobs_list())
    parts.agent.add_response("start_ingestion_job", {"ingestionJob": job_body(status="STARTING", started=parts.clock.now)}, START_PARAMS)
    first = parts.service.ingest(DOCUMENT_ID)
    parts.queue(None, jobs_list(job_body(status="IN_PROGRESS", started=parts.clock.now)))  # the list now shows the job
    second = parts.service.ingest(DOCUMENT_ID)
    assert first.started_by_this_request is True
    assert second.started_by_this_request is False and second.attached_to_running_job is True and second.ingestion_job_id == JOB
    done(parts)  # only one start_ingestion_job was queued, so only one was possible


def test_a_job_that_just_completed_and_is_awaiting_the_index_is_not_repeated(parts):
    parts.queue(None, jobs_list(job_body(status="COMPLETE", updated=parts.clock.now - timedelta(seconds=20))))
    result = parts.service.ingest(DOCUMENT_ID)
    assert result.status is ProcessingStatus.INGESTION_IN_PROGRESS and result.started_by_this_request is False
    done(parts)


def test_a_document_that_is_being_indexed_without_a_job_is_not_restarted(parts):
    parts.queue(kb_list(kb_detail(URI, "PENDING")), jobs_list())
    assert parts.service.ingest(DOCUMENT_ID).status is ProcessingStatus.INGESTION_IN_PROGRESS
    done(parts)


@pytest.mark.parametrize(
    ("kb", "job"),
    [
        (None, job_body(status="COMPLETE", updated=AFTER + timedelta(seconds=1))),  # complete long ago, still not indexed
        (None, job_body(status="FAILED")),
        (None, job_body(status="STOPPED")),
        (kb_list(kb_detail(URI, "FAILED", reason="bad")), job_body(status="COMPLETE", updated=AFTER + timedelta(seconds=1))),
    ],
)
def test_a_failed_attempt_can_be_retried_with_a_new_job(parts, kb, job):
    parts.clock.now = AFTER + timedelta(minutes=10)  # long after the job ended: past the indexing grace period
    parts.queue(kb, jobs_list(job))
    parts.agent.add_response("start_ingestion_job", {"ingestionJob": job_body(job_id=OLD_JOB, status="STARTING", started=parts.clock.now)}, START_PARAMS)
    result = parts.service.ingest(DOCUMENT_ID)
    assert result.started_by_this_request is True and result.ingestion_job_id == OLD_JOB
    assert result.status is ProcessingStatus.INGESTION_IN_PROGRESS
    done(parts)


def test_an_already_running_job_found_through_a_conflict_is_followed(parts):
    parts.queue(None, jobs_list())
    parts.agent.add_client_error("start_ingestion_job", service_error_code="ConflictException", service_message="A job is already running", http_status_code=409)
    parts.agent.add_response("list_ingestion_jobs", jobs_list(job_body(status="IN_PROGRESS", started=AFTER)), JOBS_PARAMS)
    result = parts.service.ingest(DOCUMENT_ID)
    assert result.attached_to_running_job is True and result.started_by_this_request is False and result.ingestion_job_id == JOB
    done(parts)


def test_a_conflict_with_a_job_that_started_before_the_upload_is_a_busy_error(parts):
    parts.queue(None, jobs_list())
    parts.agent.add_client_error("start_ingestion_job", service_error_code="ConflictException", service_message="running", http_status_code=409)
    parts.agent.add_response("list_ingestion_jobs", jobs_list(job_body(job_id=OLD_JOB, status="IN_PROGRESS", started=BEFORE)), JOBS_PARAMS)
    with pytest.raises(Conflict) as info:
        parts.service.ingest(DOCUMENT_ID)
    assert info.value.details["reason"] == "ingestion_busy" and info.value.details["ingestion_job_id"] == OLD_JOB
    done(parts)


def test_a_conflict_with_no_job_to_be_seen_is_still_reported_as_busy(parts):
    parts.queue(None, jobs_list())
    parts.agent.add_client_error("start_ingestion_job", service_error_code="ConflictException", service_message="running", http_status_code=409)
    parts.agent.add_response("list_ingestion_jobs", jobs_list(), JOBS_PARAMS)
    with pytest.raises(Conflict) as info:
        parts.service.ingest(DOCUMENT_ID)
    assert info.value.details["reason"] == "ingestion_busy"
    done(parts)


# =========================================================================== #
# AWS errors
# =========================================================================== #
def test_a_missing_start_permission_names_both_iam_actions(parts):
    parts.queue(None, jobs_list())
    parts.agent.add_client_error("start_ingestion_job", service_error_code="AccessDeniedException", service_message="Access denied", http_status_code=403)
    with pytest.raises(AccessDenied) as info:
        parts.service.ingest(DOCUMENT_ID)
    assert "bedrock:StartIngestionJob" in info.value.details["missing_permission"]
    assert "bedrock:AssociateThirdPartyKnowledgeBase" in info.value.details["missing_permission"]
    assert info.value.details["operation"] == "StartIngestionJob"


def test_a_missing_permission_in_the_message_is_reported_as_aws_named_it(parts):
    parts.queue(None, jobs_list())
    parts.agent.add_client_error(
        "start_ingestion_job", service_error_code="AccessDeniedException",
        service_message="User: arn:aws:sts::1:assumed-role/x is not authorized to perform: bedrock:AssociateThirdPartyKnowledgeBase on resource: *", http_status_code=403,
    )
    with pytest.raises(AccessDenied) as info:
        parts.service.ingest(DOCUMENT_ID)
    assert info.value.details["missing_permission"] == "bedrock:AssociateThirdPartyKnowledgeBase"


@pytest.mark.parametrize(
    ("operation", "permission"),
    [("list_knowledge_base_documents", "bedrock:ListKnowledgeBaseDocuments"), ("list_ingestion_jobs", "bedrock:ListIngestionJobs"), ("get_ingestion_job", "bedrock:GetIngestionJob")],
)
def test_a_missing_read_permission_names_the_action(parts, operation, permission):
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    if operation != "list_knowledge_base_documents":
        parts.agent.add_response("list_knowledge_base_documents", kb_list(), KB_PARAMS)
    parts.agent.add_client_error(operation, service_error_code="AccessDeniedException", service_message="denied", http_status_code=403)
    with pytest.raises(AccessDenied) as info:
        parts.service.status(DOCUMENT_ID, JOB if operation == "get_ingestion_job" else None)
    assert info.value.details["missing_permission"] == permission


def test_expired_credentials_are_reported_as_such_and_nothing_is_started(parts):
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_client_error("list_knowledge_base_documents", service_error_code="ExpiredTokenException", service_message="The security token included in the request is expired", http_status_code=403)
    with pytest.raises(AwsCredentialsError) as info:
        parts.service.ingest(DOCUMENT_ID)
    assert "aws sso login" in info.value.message or "aws login" in info.value.message
    done(parts)


def test_a_missing_knowledge_base_or_data_source_is_a_not_found(parts):
    parts.queue(None, jobs_list())
    parts.agent.add_client_error("start_ingestion_job", service_error_code="ResourceNotFoundException", service_message="data source not found", http_status_code=404)
    with pytest.raises(NotFound):
        parts.service.ingest(DOCUMENT_ID)


def test_throttling_is_reported_as_a_retryable_error(parts):
    parts.queue(None, jobs_list())
    parts.agent.add_client_error("start_ingestion_job", service_error_code="ThrottlingException", service_message="Rate exceeded", http_status_code=429)
    with pytest.raises(AwsThrottled):
        parts.service.ingest(DOCUMENT_ID)


def test_throttling_while_reading_the_status_is_reported(parts):
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_client_error("list_knowledge_base_documents", service_error_code="ThrottlingException", service_message="Rate exceeded", http_status_code=429)
    with pytest.raises(AwsThrottled):
        parts.service.status(DOCUMENT_ID)


# =========================================================================== #
# HTTP
# =========================================================================== #
@pytest.fixture()
def client(parts):
    return app_with({provide_ingestion_service: parts.service})


def test_post_ingest_answers_202_with_the_job(parts, client):
    parts.queue(None, jobs_list())
    parts.agent.add_response("start_ingestion_job", {"ingestionJob": job_body(status="STARTING", started=parts.clock.now)}, START_PARAMS)
    response = client.post(f"/api/documents/{DOCUMENT_ID}/ingest")
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "INGESTION_IN_PROGRESS" and body["ingestion_job_id"] == JOB and body["started_by_this_request"] is True
    assert body["document"]["document_id"] == DOCUMENT_ID and body["poll_after_seconds"] == 10


def test_post_ingest_answers_200_when_the_document_is_already_indexed(parts, client):
    parts.queue(kb_list(kb_detail(URI)))
    response = client.post(f"/api/documents/{DOCUMENT_ID}/ingest")
    assert response.status_code == 200 and response.json()["status"] == "INGESTION_COMPLETED"


def test_post_ingest_answers_409_with_the_error_envelope_when_another_job_blocks_it(parts, client):
    parts.queue(None, jobs_list(job_body(job_id=OLD_JOB, status="IN_PROGRESS", started=BEFORE)))
    response = client.post(f"/api/documents/{DOCUMENT_ID}/ingest")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "conflict" and error["details"]["reason"] == "ingestion_busy" and error["details"]["retry_after_seconds"] == 30


def test_get_ingestion_status_answers_200_and_never_starts_a_job(parts, client):
    parts.queue(None, jobs_list(job_body(status="IN_PROGRESS")))
    response = client.get(f"/api/documents/{DOCUMENT_ID}/ingestion-status")
    assert response.status_code == 200 and response.json()["status"] == "INGESTION_IN_PROGRESS"
    done(parts)


def test_get_ingestion_status_follows_a_job_id_from_the_query(parts, client):
    parts.queue(None)
    parts.agent.add_response("get_ingestion_job", {"ingestionJob": job_body(status="COMPLETE", updated=parts.clock.now - timedelta(seconds=5))}, {**IDS, "ingestionJobId": JOB})
    response = client.get(f"/api/documents/{DOCUMENT_ID}/ingestion-status", params={"ingestion_job_id": JOB})
    assert response.status_code == 200 and response.json()["reason"] == "waiting_for_index"


def test_http_errors_use_the_standard_envelope(parts, client):
    assert client.get("/api/documents/not-valid!/ingestion-status").status_code == 400
    assert client.post("/api/documents/not-valid!/ingest").status_code == 400
    assert client.get(f"/api/documents/{DOCUMENT_ID}/ingestion-status", params={"ingestion_job_id": "bad id"}).status_code == 400
    done(parts)


def test_the_upload_and_preview_routes_still_resolve(parts, client):
    """The new routes must not capture the existing /{document_id}/preview or the upload routes."""
    paths = set(client.get("/openapi.json").json()["paths"])
    assert {"/api/documents/upload", "/api/documents/upload/options", "/api/documents/{document_id}/preview", "/api/documents/{document_id}/ingest", "/api/documents/{document_id}/ingestion-status"} <= paths
