"""Assistant question answering and source-citation handling (stubbed Bedrock; no AWS)."""

import pytest
from botocore.exceptions import EventStreamError

from app.aws.bedrock_service import (
    ASSISTANT_MAX_AGENT_ITERATIONS, ASSISTANT_MAX_RESULTS, AgenticAnswer, BedrockService, RawCitation, RawResult,
)
from app.dependencies import provide_assistant_service
from app.services.assistant_service import NO_CITATION_MESSAGE, NO_INFORMATION_MESSAGE, AssistantService
from app.utils.exceptions import AccessDenied, AwsServiceUnavailable, AwsThrottled, ValidationFailed
from tests.helpers import (
    BUCKET, KB_ID, PREFIX, agentic_result, app_with, chunk, install_stream, make_clients, make_settings, trace_event,
)

INVOICE_KEY = f"{PREFIX}invoices/INV-A.pdf"
REPORT_KEY = f"{PREFIX}payment_reports/PAY-A.pdf"
CONTRACT_KEY = f"{PREFIX}contracts/CNT-A.pdf"

ANSWER = "The balance is USD 60.00. The report agrees."  # 44 characters


def make_service(events):
    settings = make_settings()
    clients = make_clients(settings)
    calls: list[dict] = []
    stream = install_stream(clients.bedrock_agent_runtime, "agentic_retrieve_stream", "AgenticRetrieveStream", events, calls)
    service = AssistantService(BedrockService(clients, settings), settings)
    return service, calls, stream


# ------------------------------------------------------------------ the request
def test_the_request_is_valid_for_the_real_api_and_uses_the_managed_model():
    service, calls, _ = make_service([agentic_result(None, [], [])])
    service.ask("  What is due?  ")
    assert len(calls) == 1  # install_stream already validated it against the AgenticRetrieveStream model
    request = calls[0]
    assert request["messages"] == [{"role": "user", "content": {"text": "What is due?"}}]  # trimmed question
    knowledge_base = request["retrievers"][0]["configuration"]["knowledgeBase"]
    assert knowledge_base["knowledgeBaseId"] == KB_ID
    assert knowledge_base["retrievalOverrides"]["maxNumberOfResults"] == ASSISTANT_MAX_RESULTS
    configuration = request["agenticRetrieveConfiguration"]
    assert configuration["foundationModelType"] == "MANAGED"  # no model ARN to guess or permission
    assert configuration["maxAgentIteration"] == ASSISTANT_MAX_AGENT_ITERATIONS
    assert request["generateResponse"] is True


def test_the_stream_is_closed_after_reading():
    service, _, stream = make_service([trace_event(), agentic_result("x", [], [])])
    service.ask("q")
    assert stream.closed is True


# ------------------------------------------------------------------ citations
def test_only_cited_chunks_become_sources_never_every_retrieved_chunk():
    results = [chunk(INVOICE_KEY, "inv text"), chunk(REPORT_KEY, "report text"), chunk(CONTRACT_KEY, "contract text")]
    service, *_ = make_service([trace_event(), agentic_result(ANSWER, results, [(0, 26, [0]), (27, 45, [1])])])
    response = service.ask("What is outstanding?")

    assert response.retrieval_status == "answered_with_citations"
    assert [s.s3_key for s in response.sources] == [INVOICE_KEY, REPORT_KEY]  # the contract chunk was retrieved, not cited
    assert CONTRACT_KEY not in response.model_dump_json()
    assert len(response.citations) == 2


def test_citation_spans_slice_the_answer_with_an_exclusive_end():
    service, *_ = make_service([agentic_result(ANSWER, [chunk(INVOICE_KEY), chunk(REPORT_KEY)], [(0, 25, [0]), (26, 44, [1])])])
    citations = service.ask("q").citations
    # ANSWER = "The balance is USD 60.00. The report agrees." (44 characters); endIndex is exclusive
    assert [c.answer_span for c in citations] == ["The balance is USD 60.00.", "The report agrees."]
    assert [(c.span_start, c.span_end) for c in citations] == [(0, 25), (26, 44)]


def test_a_document_cited_several_times_is_listed_once_in_sources_but_kept_in_each_citation():
    results = [chunk(INVOICE_KEY, "first chunk"), chunk(INVOICE_KEY, "second chunk", page=2.0)]
    service, *_ = make_service([agentic_result(ANSWER, results, [(0, 10, [0]), (11, 20, [1])])])
    response = service.ask("q")
    assert len(response.sources) == 1
    assert response.sources[0].excerpt == "first chunk"  # the first cited chunk represents the document
    assert [c.references[0].excerpt for c in response.citations] == ["first chunk", "second chunk"]


def test_a_citation_pointing_outside_the_results_is_ignored():
    service, *_ = make_service([agentic_result(ANSWER, [chunk(INVOICE_KEY)], [(0, 10, [7]), (11, 20, [0])])])
    response = service.ask("q")
    assert len(response.citations) == 1 and response.sources[0].s3_key == INVOICE_KEY


def test_when_no_citation_resolves_the_answer_is_marked_as_uncited():
    service, *_ = make_service([agentic_result(ANSWER, [chunk(INVOICE_KEY)], [(0, 10, [5])])])
    response = service.ask("q")
    assert response.retrieval_status == "answered_without_citations"
    assert response.sources == [] and response.citations == []
    assert response.message == NO_CITATION_MESSAGE and response.answer == ANSWER


def test_an_answer_without_any_citation_is_marked_as_uncited():
    service, *_ = make_service([agentic_result(ANSWER, [chunk(INVOICE_KEY)], [])])
    assert service.ask("q").retrieval_status == "answered_without_citations"


def test_offsets_follow_the_answer_when_leading_whitespace_is_trimmed():
    """Bedrock's offsets are relative to the answer as sent. The returned answer is trimmed, so the offsets must move too."""
    raw = "\n  Total due is USD 10. Paid in full.  \n"
    first = (raw.index("Total"), raw.index(" Paid"))  # "Total due is USD 10."
    second = (raw.index("Paid"), raw.index("full.") + len("full."))  # "Paid in full."
    assert (raw[first[0] : first[1]], raw[second[0] : second[1]]) == ("Total due is USD 10.", "Paid in full.")
    service, *_ = make_service([agentic_result(raw, [chunk(INVOICE_KEY), chunk(REPORT_KEY)], [(*first, [0]), (*second, [1])])])
    response = service.ask("q")
    assert response.answer == "Total due is USD 10. Paid in full."
    assert [c.answer_span for c in response.citations] == ["Total due is USD 10.", "Paid in full."]
    assert [(c.span_start, c.span_end) for c in response.citations] == [(0, 20), (21, 34)]
    for citation in response.citations:  # the reported offsets index the RETURNED answer exactly
        assert response.answer[citation.span_start : citation.span_end] == citation.answer_span


def test_a_span_that_started_inside_the_trimmed_whitespace_starts_at_zero():
    raw = "   Hello there."
    service, *_ = make_service([agentic_result(raw, [chunk(INVOICE_KEY)], [(0, 8, [0])])])  # covers "   Hello"
    citation = service.ask("q").citations[0]
    assert (citation.span_start, citation.span_end, citation.answer_span) == (0, 5, "Hello")


def test_out_of_range_spans_are_kept_as_offsets_but_not_sliced():
    service, *_ = make_service([agentic_result("short", [chunk(INVOICE_KEY)], [(0, 99, [0])])])
    citation = service.ask("q").citations[0]
    assert citation.answer_span is None and (citation.span_start, citation.span_end) == (0, 99)


# ------------------------------------------------------------------ source references
def test_a_source_reference_has_the_document_identity_page_and_excerpt():
    service, *_ = make_service([agentic_result(ANSWER, [chunk(INVOICE_KEY, "Outstanding balance: USD 60.00", page=1.0)], [(0, 5, [0])])])
    source = service.ask("q").sources[0]
    assert source.document_name == "INV-A.pdf"
    assert source.s3_key == INVOICE_KEY and source.s3_uri == f"s3://{BUCKET}/{INVOICE_KEY}"
    assert source.page_number == 1
    assert source.excerpt == "Outstanding balance: USD 60.00"
    assert source.score is None  # agentic retrieval only reports scores in trace events, so none is invented
    from app.utils.validators import decode_document_id

    assert decode_document_id(source.document_id, PREFIX) == INVOICE_KEY  # usable with /api/documents/{id}


def test_the_key_can_come_from_the_https_source_uri():
    service, *_ = make_service([agentic_result(ANSWER, [chunk(INVOICE_KEY, use_uri=True)], [(0, 5, [0])])])
    assert service.ask("q").sources[0].s3_key == INVOICE_KEY


@pytest.mark.parametrize(
    "metadata",
    [
        {"_document_id": f"s3://other-bucket/{PREFIX}invoices/INV-A.pdf"},  # a different bucket
        {"_document_id": "s3://test-finance-bucket/other-prefix/INV-A.pdf"},  # outside the configured prefix
        {"_document_id": f"s3://{BUCKET}/{PREFIX}../secret.pdf"},  # traversal
        {"_source_uri": "https://evil.example.com/test-prefix/INV-A.pdf"},  # a foreign host
        {"_source_uri": "ftp://test-finance-bucket/test-prefix/INV-A.pdf"},
        {"_document_id": 12345},
        {},
    ],
)
def test_an_unverifiable_source_keeps_its_title_but_never_gets_an_s3_key(metadata):
    raw = {"content": {"mimeType": "text/plain", "text": "t"}, "metadata": {"_document_title": "Some.pdf", **metadata}}
    service, *_ = make_service([agentic_result(ANSWER, [raw], [(0, 5, [0])])])
    source = service.ask("q").sources[0]
    assert source.s3_key is None and source.document_id is None and source.s3_uri is None
    assert source.document_name == "Some.pdf"


def test_long_excerpts_are_shortened_on_a_single_line():
    long_text = "word " * 400
    service, *_ = make_service([agentic_result(ANSWER, [chunk(INVOICE_KEY, long_text)], [(0, 5, [0])])])
    excerpt = service.ask("q").sources[0].excerpt
    assert len(excerpt) <= 400 and excerpt.endswith("...") and "\n" not in excerpt


def test_a_fractional_page_number_is_not_turned_into_a_page():
    service, *_ = make_service([agentic_result(ANSWER, [chunk(INVOICE_KEY, page=1.5)], [(0, 5, [0])])])
    assert service.ask("q").sources[0].page_number is None


# ------------------------------------------------------------------ no information
def test_no_results_and_no_answer_is_reported_as_no_relevant_information():
    service, *_ = make_service([agentic_result(None, [], [])])
    response = service.ask("Who won the match?")
    assert response.retrieval_status == "no_relevant_information"
    assert response.answer is None and response.sources == [] and response.message == NO_INFORMATION_MESSAGE


def test_a_blank_generated_answer_is_reported_as_no_relevant_information():
    service, *_ = make_service([agentic_result("   ", [chunk(INVOICE_KEY)], [])])
    assert service.ask("q").retrieval_status == "no_relevant_information"


def test_an_answer_that_says_it_found_nothing_is_still_reported_with_its_real_citations():
    """The model may say 'not in the documents' and cite related passages: that is reported faithfully, not rewritten."""
    answer = "No document mentions that term; the closest is the effective date."
    service, *_ = make_service([agentic_result(answer, [chunk(CONTRACT_KEY)], [(0, 20, [0])])])
    response = service.ask("What is the initial release date?")
    assert response.answer == answer and response.retrieval_status == "answered_with_citations"


# ------------------------------------------------------------------ failures
def test_a_stream_without_a_result_is_a_502():
    service, *_ = make_service([trace_event()])
    with pytest.raises(AwsServiceUnavailable) as info:
        service.ask("q")
    assert info.value.details["operation"] == "AgenticRetrieveStream"


def test_an_error_inside_the_stream_is_translated_and_the_stream_is_still_closed():
    error = EventStreamError(
        {"Error": {"Code": "accessDeniedException", "Message": "User is not authorized to perform: bedrock:AgenticRetrieveStream on resource: *"}},
        "AgenticRetrieveStream",
    )
    service, _, stream = make_service([trace_event(), error])
    with pytest.raises(AccessDenied) as info:
        service.ask("q")
    assert info.value.details["missing_permission"] == "bedrock:AgenticRetrieveStream"
    assert stream.closed is True


def test_throttling_inside_the_stream_is_a_429():
    error = EventStreamError({"Error": {"Code": "throttlingException", "Message": "Slow down"}}, "AgenticRetrieveStream")
    service, *_ = make_service([error])
    with pytest.raises(AwsThrottled):
        service.ask("q")


def test_invalid_questions_never_reach_aws():
    service, calls, _ = make_service([agentic_result("x", [], [])])
    for bad in ("", "   ", "x" * 2001, "bad\x00char"):
        with pytest.raises(ValidationFailed):
            service.ask(bad)
    assert calls == []


# ------------------------------------------------------------------ pure response building
def test_build_response_can_be_tested_without_any_client():
    settings = make_settings()
    service = AssistantService(BedrockService(make_clients(settings), settings), settings)
    result = AgenticAnswer(
        answer="Alpha beta.",
        citations=[RawCitation(start=0, end=5, result_indexes=[0])],
        results=[RawResult(text="alpha", metadata={"_document_id": f"s3://{BUCKET}/{INVOICE_KEY}", "_document_title": "INV-A.pdf"})],
    )
    response = service.build_response("q", result)
    assert response.citations[0].answer_span == "Alpha"
    assert response.sources[0].document_name == "INV-A.pdf"


# ------------------------------------------------------------------ HTTP
def test_ask_endpoint_end_to_end():
    service, calls, _ = make_service([agentic_result(ANSWER, [chunk(INVOICE_KEY, "x")], [(0, 26, [0])])])
    client = app_with({provide_assistant_service: service})
    response = client.post("/api/assistant/ask", json={"question": "What is the total outstanding amount?"})
    assert response.status_code == 200
    body = response.json()
    assert body["question"] == "What is the total outstanding amount?"
    assert body["retrieval_status"] == "answered_with_citations"
    assert body["sources"][0]["document_name"] == "INV-A.pdf"
    assert body["citations"][0]["references"][0]["s3_key"] == INVOICE_KEY
    assert len(calls) == 1


def test_ask_endpoint_reports_aws_failures_with_the_error_envelope():
    error = EventStreamError({"Error": {"Code": "AccessDeniedException", "Message": "not authorized to perform: bedrock:Retrieve on x"}}, "AgenticRetrieveStream")
    service, *_ = make_service([error])
    client = app_with({provide_assistant_service: service})
    response = client.post("/api/assistant/ask", json={"question": "hello"})
    assert response.status_code == 403
    assert response.json()["error"]["details"]["missing_permission"] == "bedrock:Retrieve"
