"""AWS Context processing status of an indexed document (stubbed AWS clients, no AWS).

The Stubber checks every request and response against the real service models. A search that a test does not queue
fails the test, so "no AWS call was made" is proven by the absence of a queued response. Responses the model does
not allow (a missing ``items``) come from a fake client instead.
"""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from botocore.exceptions import ConnectTimeoutError

from app.aws.context_service import ContextService
from app.aws.knowledge_base_ingestion import KnowledgeBaseIngestion
from app.aws.s3_service import S3Service
from app.config import build_settings
from app.dependencies import provide_ingestion_service
from app.schemas.upload import ContextStatus, ProcessingStatus
from app.services.document_service import DocumentService
from app.services.graph_service import KB_DOCUMENT_NODE_TYPE
from app.services.ingestion_service import IngestionService
from app.utils.cache import TTLCache
from app.utils.exceptions import AccessDenied, AwsServiceUnavailable
from tests.helpers import BUCKET, CONTEXT_ID, DS_ID, KB_ID, NODE_NS, app_with, make_clients, make_settings, search_item, search_response, stub
from tests.test_ingestion import AFTER, DOCUMENT_ID, KB_PARAMS, KEY, OTHER_URI, URI, Clock, head_response, kb_detail, kb_list

EXPECTED = f"{KB_ID}:{DS_ID}:{URI}"
SUPPLIER_TYPE = f"{NODE_NS}SUPPLIER"
NODE_ID = "document:found-1"
TIMEOUT = 600


class Mono:
    """A controllable monotonic clock."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def document_node(node_id=NODE_ID, bedrock_document=EXPECTED, **props):
    return search_item(node_id, KB_DOCUMENT_NODE_TYPE, bedrockDocument=bedrock_document, **props)


@pytest.fixture()
def parts():
    settings = make_settings()
    clients = make_clients(settings)
    s3_stub, agent_stub, ctx_stub = stub(clients.s3), stub(clients.bedrock_agent), stub(clients.context)
    mono = Mono()
    service = IngestionService(
        DocumentService(S3Service(clients, settings), settings),
        KnowledgeBaseIngestion(clients, settings),
        settings,
        clock=Clock(AFTER + timedelta(minutes=1)),
        context=ContextService(clients, settings),
        monotonic=mono,
        found_cache=TTLCache(300, clock=mono),
        missing_cache=TTLCache(5, clock=mono),
    )

    class P:
        pass

    p = P()
    p.settings, p.clients, p.s3, p.agent, p.ctx, p.mono, p.service = settings, clients, s3_stub, agent_stub, ctx_stub, mono, service

    def poll(search=None, *, indexed=True):
        """One GET: the object check and document list, then the Context search when one is queued."""
        s3_stub.add_response("head_object", head_response(), {"Bucket": settings.s3_bucket_name, "Key": KEY})
        listed = kb_detail(URI, "INDEXED") if indexed else kb_detail(OTHER_URI)
        agent_stub.add_response("list_knowledge_base_documents", kb_list(listed), KB_PARAMS)
        if indexed is False:
            agent_stub.add_response("list_ingestion_jobs", {"ingestionJobSummaries": []})
        if isinstance(search, Exception):
            raise search
        if search == "throttle":
            ctx_stub.add_client_error("search_agent_context", "ThrottlingException", "slow down", 429)
        elif search == "internal":
            ctx_stub.add_client_error("search_agent_context", "InternalServerException", "boom", 500)
        elif search == "validation":
            ctx_stub.add_client_error("search_agent_context", "ValidationException", "bad", 400)
        elif search == "denied":
            ctx_stub.add_client_error("search_agent_context", "AccessDeniedException", "no", 403)
        elif search is not None:
            ctx_stub.add_response("search_agent_context", search)
        return service.status(DOCUMENT_ID)

    p.poll = poll
    return p


def done(p):
    for s in (p.s3, p.agent, p.ctx):
        s.assert_no_pending_responses()


# =========================================================================== #
# The ten required cases
# =========================================================================== #
def test_1_not_yet_indexed_is_unchanged_and_does_not_search_context(parts):
    result = parts.poll(None, indexed=False)
    assert result.status is ProcessingStatus.UPLOADED
    assert result.context_status is None and result.error_code is None
    assert result.ingestion_status is ProcessingStatus.UPLOADED
    done(parts)  # no context search was queued, and none was made


def test_2_indexed_but_node_not_found_is_context_processing(parts):
    result = parts.poll(search_response([]))
    assert result.status is ProcessingStatus.CONTEXT_PROCESSING
    assert result.ingestion_status is ProcessingStatus.INGESTION_COMPLETED
    assert result.context_status is ContextStatus.PROCESSING
    assert result.reason == "waiting_for_context" and result.poll_after_seconds == 10
    assert result.error_code is None and result.error_message is None
    assert result.knowledge_base_document_status == "INDEXED"
    done(parts)


def test_3_exact_match_is_graph_updated(parts):
    result = parts.poll(search_response([document_node()]))
    assert result.status is ProcessingStatus.GRAPH_UPDATED
    assert result.context_status is ContextStatus.COMPLETED
    assert result.ingestion_status is ProcessingStatus.INGESTION_COMPLETED
    assert result.context_node_id == NODE_ID
    assert result.document_id == DOCUMENT_ID
    assert result.error_code is None and result.poll_after_seconds is None
    done(parts)


def test_3b_the_search_is_filtered_by_node_type_and_named_by_the_file(parts):
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
    parts.ctx.add_response(
        "search_agent_context",
        search_response([document_node()]),
        {
            "agentContextId": CONTEXT_ID,
            "query": "INV-004.pdf",
            "searchType": "AUTO",
            "maxResults": 50,
            "filter": {"equalTo": {"key": "nodeType", "value": {"stringValue": KB_DOCUMENT_NODE_TYPE}}},
        },
    )
    assert parts.service.status(DOCUMENT_ID).status is ProcessingStatus.GRAPH_UPDATED
    done(parts)


def test_4_an_unrelated_document_node_does_not_count(parts):
    other = f"{KB_ID}:{DS_ID}:{OTHER_URI}"
    result = parts.poll(search_response([document_node("document:other", other)]))
    assert result.status is ProcessingStatus.CONTEXT_PROCESSING
    assert result.context_node_id is None
    done(parts)


@pytest.mark.parametrize(
    "bedrock_document",
    [
        URI,  # no knowledge base prefix
        f"{KB_ID}:{DS_ID}:{URI}.bak",  # a longer key
        f"{KB_ID}:{DS_ID}:{URI.upper()}",  # case differs
        f"OTHERKB:{DS_ID}:{URI}",  # another knowledge base
        f"{KB_ID}:OTHERDS:{URI}",  # another data source
        f" {EXPECTED}",
    ],
)
def test_4b_near_misses_do_not_count(parts, bedrock_document):
    result = parts.poll(search_response([document_node(bedrock_document=bedrock_document)]))
    assert result.status is ProcessingStatus.CONTEXT_PROCESSING
    done(parts)


def test_5_a_supplier_node_without_the_document_does_not_count(parts):
    supplier = search_item("supplier:1", SUPPLIER_TYPE, bedrockDocument=EXPECTED, name="Acme Ltd")
    result = parts.poll(search_response([supplier]))
    assert result.status is ProcessingStatus.CONTEXT_PROCESSING
    assert result.context_status is ContextStatus.PROCESSING
    done(parts)


def test_6_timeout_fails_with_context_not_updated(parts):
    assert parts.poll(search_response([])).status is ProcessingStatus.CONTEXT_PROCESSING
    parts.mono.advance(TIMEOUT - 10)
    assert parts.poll(search_response([])).status is ProcessingStatus.CONTEXT_PROCESSING  # ten seconds short
    parts.mono.advance(10)
    result = parts.poll(search_response([]))
    assert result.status is ProcessingStatus.FAILED
    assert result.context_status is ContextStatus.FAILED
    assert result.ingestion_status is ProcessingStatus.INGESTION_COMPLETED
    assert result.error_code == "context_not_updated" and result.reason == "context_not_updated"
    assert "10 minutes" in result.error_message and result.error_message == result.message
    assert result.poll_after_seconds is None
    done(parts)


def test_6b_a_node_that_appears_after_the_timeout_still_completes(parts):
    parts.poll(search_response([]))
    parts.mono.advance(TIMEOUT + 1)
    assert parts.poll(search_response([])).status is ProcessingStatus.FAILED
    parts.mono.advance(6)  # past the 5 s cache of a missing node
    result = parts.poll(search_response([document_node()]))
    assert result.status is ProcessingStatus.GRAPH_UPDATED and result.error_code is None
    done(parts)


def test_6c_the_timeout_comes_from_the_setting():
    settings = make_settings(context_verification_timeout_seconds=30)
    clients = make_clients(settings)
    s3_stub, agent_stub, ctx_stub = stub(clients.s3), stub(clients.bedrock_agent), stub(clients.context)
    mono = Mono()
    service = IngestionService(
        DocumentService(S3Service(clients, settings), settings), KnowledgeBaseIngestion(clients, settings), settings,
        context=ContextService(clients, settings), monotonic=mono, missing_cache=TTLCache(5, clock=mono),
    )
    for _ in range(2):
        s3_stub.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
        agent_stub.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
        ctx_stub.add_response("search_agent_context", search_response([]))
    first = service.status(DOCUMENT_ID)
    mono.advance(30)
    second = service.status(DOCUMENT_ID)
    assert first.status is ProcessingStatus.CONTEXT_PROCESSING
    assert second.error_code == "context_not_updated" and "30 seconds" in second.error_message


def test_7_a_transient_aws_error_is_not_a_missing_node(parts):
    result = parts.poll("internal")
    assert result.status is ProcessingStatus.CONTEXT_PROCESSING
    assert result.context_status is ContextStatus.PROCESSING
    assert result.reason == "context_check_unavailable" and result.poll_after_seconds == 30
    assert result.error_code is None
    done(parts)


def test_7b_a_transient_error_after_the_timeout_is_context_check_failed_not_not_updated(parts):
    parts.poll(search_response([]))
    parts.mono.advance(TIMEOUT)
    result = parts.poll("internal")
    assert result.status is ProcessingStatus.FAILED
    assert result.error_code == "context_check_failed"
    assert "InternalServerException" in result.error_message
    done(parts)


def test_7c_a_network_timeout_is_transient(parts):
    parts.clients.context.search_agent_context = lambda **kw: (_ for _ in ()).throw(ConnectTimeoutError(endpoint_url="https://x"))
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.CONTEXT_PROCESSING and result.reason == "context_check_unavailable"


def test_8_throttling_is_not_a_missing_node(parts):
    result = parts.poll("throttle")
    assert result.status is ProcessingStatus.CONTEXT_PROCESSING
    assert result.reason == "context_check_unavailable" and result.poll_after_seconds == 30
    done(parts)


def test_8b_an_error_is_not_cached_so_the_next_poll_searches_again(parts):
    assert parts.poll("throttle").reason == "context_check_unavailable"
    assert parts.poll(search_response([document_node()])).status is ProcessingStatus.GRAPH_UPDATED
    done(parts)


def test_8c_throttling_for_the_whole_wait_fails_as_check_failed(parts):
    parts.poll("throttle")
    parts.mono.advance(TIMEOUT)
    result = parts.poll("throttle")
    assert result.error_code == "context_check_failed" and "ThrottlingException" in result.error_message
    done(parts)


@pytest.mark.parametrize("response", [{}, {"items": None}, {"items": "x"}, {"items": {"a": 1}}, {"nextToken": "t"}])
def test_9_an_unexpected_response_is_never_read_as_missing(parts, response):
    parts.clients.context.search_agent_context = lambda **kw: response
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.CONTEXT_PROCESSING
    assert result.reason == "context_check_unavailable"
    assert result.context_node_id is None
    assert len(parts.service._missing_cache) == 0  # not remembered as "missing"


def test_9b_an_unexpected_response_for_the_whole_wait_fails_as_check_failed(parts):
    parts.clients.context.search_agent_context = lambda **kw: {"items": "x"}
    parts.service.status.__self__  # service is built
    for advance in (0, TIMEOUT):
        parts.mono.advance(advance)
        parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
        parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
        result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.FAILED and result.error_code == "context_check_failed"
    assert "unexpected_response" in result.error_message


def test_10_without_a_context_service_the_status_is_what_it_was(parts):
    settings = parts.settings
    plain = IngestionService(DocumentService(S3Service(parts.clients, settings), settings), KnowledgeBaseIngestion(parts.clients, settings), settings)
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
    result = plain.status(DOCUMENT_ID)  # no context search is queued
    assert result.status is ProcessingStatus.INGESTION_COMPLETED
    assert result.context_status is None and result.error_code is None
    assert result.knowledge_base_document_status == "INDEXED" and result.poll_after_seconds is None
    assert result.document_id == DOCUMENT_ID
    done(parts)


def test_10b_a_kb_failure_keeps_its_reason_and_gains_the_error_fields(parts):
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI, "FAILED", "bad pdf")), KB_PARAMS)
    parts.agent.add_response("list_ingestion_jobs", {"ingestionJobSummaries": []})
    result = parts.service.status(DOCUMENT_ID)
    assert result.status is ProcessingStatus.FAILED
    assert result.reason == "document_failed" and result.error_code == "document_failed"
    assert result.error_message == result.message
    assert result.context_status is None
    done(parts)


# =========================================================================== #
# Errors that waiting cannot fix, caches, timer
# =========================================================================== #
def test_a_validation_error_is_raised_not_waited_out(parts):
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
    parts.ctx.add_client_error("search_agent_context", "ValidationException", "bad", 400)
    with pytest.raises(AwsServiceUnavailable):
        parts.service.status(DOCUMENT_ID)


def test_an_access_error_is_raised(parts):
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
    parts.ctx.add_client_error("search_agent_context", "AccessDeniedException", "no", 403)
    with pytest.raises(AccessDenied):
        parts.service.status(DOCUMENT_ID)


def test_a_found_node_is_cached_and_the_next_poll_makes_no_search(parts):
    assert parts.poll(search_response([document_node()])).status is ProcessingStatus.GRAPH_UPDATED
    result = parts.poll(None)  # nothing queued for Context
    assert result.status is ProcessingStatus.GRAPH_UPDATED and result.context_node_id == NODE_ID
    done(parts)


def test_a_missing_node_is_cached_for_five_seconds_only(parts):
    parts.poll(search_response([]))
    parts.mono.advance(4)
    assert parts.poll(None).status is ProcessingStatus.CONTEXT_PROCESSING  # shares the earlier search
    parts.mono.advance(2)
    assert parts.poll(search_response([document_node()])).status is ProcessingStatus.GRAPH_UPDATED
    done(parts)


def test_a_cached_missing_node_still_expires(parts):
    parts.poll(search_response([]))
    parts.mono.advance(TIMEOUT)
    result = parts.poll(search_response([]))  # the 5 s cache has lapsed, so this searches again
    assert result.error_code == "context_not_updated"
    done(parts)


def test_the_wait_is_measured_from_the_first_time_the_document_is_seen_indexed(parts):
    parts.poll(None, indexed=False)  # not indexed: the clock has not started
    parts.mono.advance(TIMEOUT * 2)
    result = parts.poll(search_response([]))
    assert result.status is ProcessingStatus.CONTEXT_PROCESSING
    done(parts)


def test_the_timer_entry_is_removed_when_the_node_is_found(parts):
    parts.poll(search_response([]))
    assert KEY in parts.service._first_indexed
    parts.mono.advance(6)
    parts.poll(search_response([document_node()]))
    assert KEY not in parts.service._first_indexed


# =========================================================================== #
# ContextService.find_node_by_property
# =========================================================================== #
class FakeContext:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def search_agent_context(self, **request):
        self.calls.append(request)
        return self.responses.pop(0)


def lookup(*responses):
    settings = make_settings()
    fake = FakeContext(*responses)
    clients = SimpleNamespace(context=fake)
    result = ContextService(clients, settings).find_node_by_property(KB_DOCUMENT_NODE_TYPE, "bedrockDocument", EXPECTED, "INV-004.pdf")
    return result, fake


def test_lookup_finds_the_exact_node_and_stops_at_the_first_match():
    result, fake = lookup(search_response([document_node()], token="more"), search_response([]))
    assert result.found and result.node_id == NODE_ID and result.exhaustive
    assert len(fake.calls) == 1


def test_lookup_follows_the_token_to_a_later_page():
    result, fake = lookup(search_response([document_node("d:1", f"{KB_ID}:{DS_ID}:{OTHER_URI}")], token="t2"), search_response([document_node("d:2")]))
    assert result.found and result.node_id == "d:2"
    assert fake.calls[1]["nextToken"] == "t2"


def test_lookup_does_not_follow_the_token_of_an_empty_first_page():
    result, fake = lookup(search_response([], token="rejected"))
    assert not result.found and result.exhaustive and len(fake.calls) == 1


def test_lookup_reports_a_non_exhaustive_search_at_the_page_cap():
    from app.aws.context_service import MAX_SEARCH_PAGES

    pages = [search_response([document_node(f"d:{i}", f"{KB_ID}:{DS_ID}:{OTHER_URI}")], token="t") for i in range(MAX_SEARCH_PAGES)]
    result, fake = lookup(*pages)
    assert not result.found and not result.exhaustive and len(fake.calls) == MAX_SEARCH_PAGES


def test_lookup_reports_authorization_required_as_non_exhaustive():
    response = {**search_response([]), "authorizationRequired": {"authorizationUrl": "https://x", "message": "m"}}
    result, _ = lookup(response)
    assert not result.found and not result.exhaustive


def test_lookup_a_match_is_still_found_when_authorization_is_also_required():
    response = {**search_response([document_node()]), "authorizationRequired": {"authorizationUrl": "https://x", "message": "m"}}
    result, _ = lookup(response)
    assert result.found and not result.exhaustive


@pytest.mark.parametrize(
    "item",
    [
        None,
        "node",
        {"entityType": "NODE", "properties": {}},  # no nodeId
        {"nodeId": "", "entityType": "NODE", "properties": {}},
        {"nodeId": 5, "entityType": "NODE", "properties": {}},
        {**document_node(), "entityType": "EDGE"},
        {**document_node(), "properties": None},
        {**document_node(), "properties": ["x"]},
        search_item("x", SUPPLIER_TYPE, bedrockDocument=EXPECTED),  # right value, wrong node type
        search_item("x", None, bedrockDocument=EXPECTED),  # no node type
        search_item("x", KB_DOCUMENT_NODE_TYPE),  # no bedrockDocument
        {**document_node(), "properties": {"nodeType": {"stringValue": KB_DOCUMENT_NODE_TYPE}, "bedrockDocument": {"stringListValue": [EXPECTED]}}},
        {**document_node(), "properties": {"nodeType": {"stringValue": KB_DOCUMENT_NODE_TYPE}, "bedrockDocument": {"longValue": 5}}},
    ],
)
def test_lookup_skips_malformed_and_non_matching_items(item):
    result, _ = lookup(search_response([item]))
    assert not result.found and result.node_id is None


@pytest.mark.parametrize("response", [{}, {"items": None}, {"items": "x"}, None, []])
def test_lookup_raises_on_an_unexpected_response(response):
    with pytest.raises(AwsServiceUnavailable) as caught:
        lookup(response)
    assert caught.value.details["reason"] == "unexpected_response"


# =========================================================================== #
# Setting and HTTP
# =========================================================================== #
def test_the_timeout_setting_defaults_to_ten_minutes():
    assert make_settings().context_verification_timeout_seconds == 600


def test_the_timeout_setting_reads_the_environment(monkeypatch):
    monkeypatch.setenv("CONTEXT_VERIFICATION_TIMEOUT_SECONDS", "90")
    assert build_settings().context_verification_timeout_seconds == 90


@pytest.mark.parametrize("value", [29, 3601])
def test_the_timeout_setting_is_bounded(value):
    with pytest.raises(Exception):
        make_settings(context_verification_timeout_seconds=value)


def test_the_endpoint_returns_the_new_fields_and_keeps_the_old_ones(parts):
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
    parts.ctx.add_response("search_agent_context", search_response([document_node()]))
    client = app_with({provide_ingestion_service: parts.service})
    response = client.get(f"/api/documents/{DOCUMENT_ID}/ingestion-status")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "GRAPH_UPDATED"
    assert body["ingestion_status"] == "INGESTION_COMPLETED"
    assert body["context_status"] == "COMPLETED"
    assert body["document_id"] == DOCUMENT_ID and body["error_code"] is None and body["error_message"] is None
    assert body["context_node_id"] == NODE_ID
    for old in ("document", "ingestion_job_id", "knowledge_base_document_status", "reason", "message", "failure_reasons", "poll_after_seconds"):
        assert old in body
    assert body["knowledge_base_document_status"] == "INDEXED"
    done(parts)


def test_the_endpoint_reports_a_timeout_as_failed_with_the_error_fields(parts):
    parts.poll(search_response([]))
    parts.mono.advance(TIMEOUT)
    parts.s3.add_response("head_object", head_response(), {"Bucket": BUCKET, "Key": KEY})
    parts.agent.add_response("list_knowledge_base_documents", kb_list(kb_detail(URI)), KB_PARAMS)
    parts.ctx.add_response("search_agent_context", search_response([]))
    client = app_with({provide_ingestion_service: parts.service})
    body = client.get(f"/api/documents/{DOCUMENT_ID}/ingestion-status").json()
    assert body["status"] == "FAILED" and body["context_status"] == "FAILED"
    assert body["error_code"] == "context_not_updated" and body["error_message"]
