"""Side-by-side comparison: Bedrock Knowledge Base vs AWS Context.

No real AWS call is made. The two AWS clients are real botocore clients whose streaming method is replaced by a fake that
validates every request against the installed service model and records it. The database is a SQLite file in tmp_path.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

import pytest
from botocore.exceptions import ClientError

from app import dependencies
from app.aws.bedrock_service import BedrockService
from app.schemas.comparison import PipelineResult
from app.services.assistant_service import AssistantService
from app.services.aws_context_retrieval import AwsContextRetrieval
from app.services.comparison_service import ComparisonService
from app.services.comparison_store import ComparisonStore
from app.services.knowledge_base_retrieval import KnowledgeBaseRetrieval
from app.services.retrieval_common import error_result
from app.utils.exceptions import NotFound
from tests.helpers import (
    BUCKET,
    PREFIX,
    FakeStream,
    agentic_result,
    app_with,
    assert_valid_request,
    chunk,
    make_clients,
    make_settings,
)

INVOICE_KEY = f"{PREFIX}invoices/inv-001.pdf"
INVOICE_URI = f"s3://{BUCKET}/{INVOICE_KEY}"


# --------------------------------------------------------------------------- #
# Fakes and builders
# --------------------------------------------------------------------------- #
def install_script(client: Any, method: str, operation: str, script: list[Any], calls: list[dict[str, Any]]) -> None:
    """Replace ``client.<method>``: each call validates its request, records it and plays the next scripted item.

    A scripted item is a list of stream events, or an exception to raise from the call itself.
    """
    remaining = list(script)

    def fake(**params: Any) -> dict[str, Any]:
        assert_valid_request(client, operation, params)
        calls.append(params)
        item = remaining.pop(0)
        if isinstance(item, BaseException):
            raise item
        return {"stream": FakeStream(item)}

    setattr(client, method, fake)


def kb_events(answer: str | None, chunks: list[dict[str, Any]] | None = None, citations: list[tuple[int, int, list[int]]] | None = None) -> list[Any]:
    chunks = chunks if chunks is not None else [chunk(INVOICE_KEY, "Invoice INV-001 total USD 100.00")]
    if citations is None:
        citations = [(0, len(answer or ""), [0])] if answer and chunks else []
    return [
        {"traceEvent": {"id": "t1", "timestamp": 1, "attributes": {"step": "Planning", "status": "SUCCEEDED", "message": "planned"}}},
        agentic_result(answer, chunks, citations),
    ]


def ctx_events(answer: str | None, *, cited: bool = True) -> list[Any]:
    node = {
        "nodeId": "node-inv-1",
        "entityType": "NODE",
        "summary": "Invoice INV-001",
        "content": {"text": "Invoice INV-001 for Test Supplier"},
        "properties": {"nodeType": {"stringValue": "Invoice"}, "invoiceNumber": {"stringValue": "INV-001"}},
    }
    supplier = {"nodeId": "node-sup-1", "entityType": "NODE", "properties": {"nodeType": {"stringValue": "Supplier"}}}
    edge = {
        "edgeId": {"from": "node-inv-1", "to": "node-sup-1"},
        "entityType": "EDGE",
        "properties": {"edgeType": {"stringValue": "ISSUED_BY"}},
    }
    document = {"documentId": INVOICE_URI, "entityType": "DOCUMENT", "content": {"text": "page text"}}
    citations = (
        [
            {
                "startIndex": 0,
                "endIndex": len(answer or ""),
                "references": [{"nodeId": "node-inv-1"}, {"edgeId": {"from": "node-inv-1", "to": "node-sup-1"}}, {"documentId": INVOICE_URI}],
            }
        ]
        if answer and cited
        else []
    )
    return [
        {
            "traceEvent": {
                "id": "c1",
                "occurredAt": datetime(2030, 1, 1, tzinfo=timezone.utc),
                "attributes": {"step": "Planning", "status": "SUCCEEDED", "message": "plan", "actions": [{"inputQuery": "invoice"}]},
            }
        },
        {"responseEvent": {"text": (answer or "")[:3]}},
        {"result": {"retrievedContext": [node, supplier, edge, document], "answer": answer or "", "citations": citations}},
    ]


def client_error(code: str = "InternalServerException", operation: str = "AgenticRetrieveStream") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "boom"}}, operation)


class Rig:
    """Real modules and service on stubbed AWS clients and a temporary database."""

    def __init__(self, tmp_path, kb_script: list[Any], ctx_script: list[Any], timeout: float = 20.0) -> None:
        self.settings = make_settings()
        self.clients = make_clients(self.settings)
        self.kb_calls: list[dict[str, Any]] = []
        self.ctx_calls: list[dict[str, Any]] = []
        install_script(self.clients.bedrock_agent_runtime, "agentic_retrieve_stream", "AgenticRetrieveStream", kb_script, self.kb_calls)
        install_script(self.clients.context, "agentic_retrieve_stream", "AgenticRetrieveStream", ctx_script, self.ctx_calls)
        self.db_path = tmp_path / "comparison.db"
        self.store = ComparisonStore(self.db_path)
        bedrock = BedrockService(self.clients, self.settings)
        self.service = ComparisonService(
            self.store,
            KnowledgeBaseRetrieval(bedrock, AssistantService(bedrock, self.settings)),
            AwsContextRetrieval(self.clients, self.settings),
            timeout_seconds=timeout,
        )

    def ask(self, question: str, conversation_id: str | None = None):
        return asyncio.run(self.service.compare(question, conversation_id))

    def rows(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        with sqlite3.connect(self.db_path) as db:
            db.row_factory = sqlite3.Row
            return db.execute(sql, args).fetchall()


def kb_texts(call: dict[str, Any]) -> list[tuple[str, str]]:
    return [(m["role"], m["content"]["text"]) for m in call["messages"]]


def ctx_texts(call: dict[str, Any]) -> list[tuple[str, str]]:
    return [(m["role"].lower(), m["content"]) for m in call["messages"]]


# --------------------------------------------------------------------------- #
# One question reaches both services, each with its own request format
# --------------------------------------------------------------------------- #
def test_one_question_reaches_both_services_with_their_own_request_formats(tmp_path):
    rig = Rig(tmp_path, [kb_events("KB answer")], [ctx_events("Context answer")])
    turn = rig.ask("What is invoice INV-001?")

    assert len(rig.kb_calls) == 1 and len(rig.ctx_calls) == 1
    kb, ctx = rig.kb_calls[0], rig.ctx_calls[0]
    # Same question text.
    assert kb_texts(kb) == [("user", "What is invoice INV-001?")]
    assert ctx_texts(ctx) == [("user", "What is invoice INV-001?")]
    # Knowledge Base format: lower-case roles, content.text, configured KB id, managed models.
    assert kb["retrievers"][0]["configuration"]["knowledgeBase"]["knowledgeBaseId"] == rig.settings.bedrock_knowledge_base_id
    assert kb["agenticRetrieveConfiguration"]["foundationModelType"] == "MANAGED"
    assert kb["generateResponse"] is True
    # AWS Context format: upper-case roles, plain string content, Agent Context id, session id, no stored trace.
    assert ctx["messages"][0]["role"] == "USER" and isinstance(ctx["messages"][0]["content"], str)
    assert ctx["agentContextId"] == rig.settings.aws_context_agent_context_id
    assert ctx["sessionId"] == turn.conversation_id
    assert ctx["analysisConfiguration"] == {"emitTrace": "DISABLED"}
    assert turn.knowledge_base.answer == "KB answer" and turn.aws_context.answer == "Context answer"


def test_the_two_pipelines_run_at_the_same_time(tmp_path):
    started: dict[str, float] = {}

    class Slow:
        def __init__(self, pipeline: str) -> None:
            self.pipeline = pipeline

        def retrieve(self, question, history, conversation_id):
            started[self.pipeline] = time.perf_counter()
            time.sleep(0.4)
            return PipelineResult(pipeline=self.pipeline, status="success", retrieval_status="no_relevant_information", elapsed_ms=400)

    service = ComparisonService(ComparisonStore(tmp_path / "c.db"), Slow("knowledge_base"), Slow("aws_context"))
    begun = time.perf_counter()
    asyncio.run(service.compare("q"))
    total = time.perf_counter() - begun
    assert total < 0.75  # two sequential 0.4 s calls would take at least 0.8 s
    assert abs(started["knowledge_base"] - started["aws_context"]) < 0.3


# --------------------------------------------------------------------------- #
# Conversation memory
# --------------------------------------------------------------------------- #
def test_follow_up_questions_carry_the_earlier_turns_and_each_pipeline_keeps_its_own_answers(tmp_path):
    rig = Rig(
        tmp_path,
        [kb_events("KB: INV-001 is an invoice"), kb_events("KB: outstanding is 60"), kb_events("KB: Test Supplier")],
        [ctx_events("CTX: INV-001 is an invoice"), ctx_events("CTX: outstanding is 60"), ctx_events("CTX: Test Supplier")],
    )
    first = rig.ask("What is invoice INV-001?")
    cid = first.conversation_id
    rig.ask("What is its outstanding amount?", cid)
    third = rig.ask("Which supplier does it belong to?", cid)

    kb_third, ctx_third = kb_texts(rig.kb_calls[2]), ctx_texts(rig.ctx_calls[2])
    questions = ["What is invoice INV-001?", "What is its outstanding amount?", "Which supplier does it belong to?"]
    # The same user questions, in the same order, go to both services.
    assert [t for r, t in kb_third if r == "user"] == questions
    assert [t for r, t in ctx_third if r == "user"] == questions
    # Each service sees only its own earlier answers.
    assert [t for r, t in kb_third if r == "assistant"] == ["KB: INV-001 is an invoice", "KB: outstanding is 60"]
    assert [t for r, t in ctx_third if r == "assistant"] == ["CTX: INV-001 is an invoice", "CTX: outstanding is 60"]
    assert not any("CTX" in t for _, t in kb_third) and not any("KB:" in t for _, t in ctx_third)
    # Roles alternate user/assistant and end with the new question.
    assert [r for r, _ in kb_third] == ["user", "assistant", "user", "assistant", "user"]
    assert [r for r, _ in ctx_third] == ["user", "assistant", "user", "assistant", "user"]
    assert third.knowledge_base.history_turns_sent == 2 and third.aws_context.history_turns_sent == 2
    # All three turns share one conversation and one AWS Context session.
    assert {c["sessionId"] for c in rig.ctx_calls} == {cid}


def test_history_is_loaded_from_the_database_not_from_memory(tmp_path):
    rig = Rig(tmp_path, [kb_events("KB one")], [ctx_events("CTX one")])
    cid = rig.ask("Q1").conversation_id

    # A brand-new service, store and clients on the same file: nothing is shared in memory.
    second = Rig.__new__(Rig)
    second.settings = rig.settings
    second.clients = make_clients(rig.settings)
    second.kb_calls, second.ctx_calls = [], []
    install_script(second.clients.bedrock_agent_runtime, "agentic_retrieve_stream", "AgenticRetrieveStream", [kb_events("KB two")], second.kb_calls)
    install_script(second.clients.context, "agentic_retrieve_stream", "AgenticRetrieveStream", [ctx_events("CTX two")], second.ctx_calls)
    second.db_path = rig.db_path
    second.store = ComparisonStore(rig.db_path)
    bedrock = BedrockService(second.clients, second.settings)
    service = ComparisonService(
        second.store, KnowledgeBaseRetrieval(bedrock, AssistantService(bedrock, second.settings)), AwsContextRetrieval(second.clients, second.settings)
    )
    asyncio.run(service.compare("Q2", cid))
    assert kb_texts(second.kb_calls[0]) == [("user", "Q1"), ("assistant", "KB one"), ("user", "Q2")]
    assert ctx_texts(second.ctx_calls[0]) == [("user", "Q1"), ("assistant", "CTX one"), ("user", "Q2")]


def test_a_turn_a_pipeline_could_not_answer_is_left_out_of_its_history_with_a_warning(tmp_path):
    rig = Rig(tmp_path, [kb_events("KB one"), kb_events("KB two")], [client_error(), ctx_events("CTX two")])
    first = rig.ask("Q1")
    assert first.aws_context.status == "error"
    rig.ask("Q2", first.conversation_id)

    assert kb_texts(rig.kb_calls[1]) == [("user", "Q1"), ("assistant", "KB one"), ("user", "Q2")]
    assert ctx_texts(rig.ctx_calls[1]) == [("user", "Q2")]  # no half turn: alternating roles are kept
    second = rig.service.get_conversation(first.conversation_id).turns[1]
    assert any("earlier question" in w for w in second.aws_context.warnings)
    assert second.knowledge_base.warnings == []


# --------------------------------------------------------------------------- #
# Storage and restore
# --------------------------------------------------------------------------- #
def test_both_results_are_saved_in_separate_rows_that_share_one_turn_id(tmp_path):
    rig = Rig(tmp_path, [kb_events("KB answer")], [ctx_events("Context answer")])
    turn = rig.ask("What is invoice INV-001?")

    assert [r["question"] for r in rig.rows("SELECT question FROM turns")] == ["What is invoice INV-001?"]
    rows = rig.rows("SELECT turn_id, pipeline, answer, elapsed_ms FROM pipeline_results ORDER BY pipeline")
    assert [(r["pipeline"], r["answer"]) for r in rows] == [("aws_context", "Context answer"), ("knowledge_base", "KB answer")]
    assert {r["turn_id"] for r in rows} == {turn.turn_id}
    # Items and citations belong to one result each: the KB result has chunks, the Context result has graph elements.
    by_pipeline = {r["pipeline"]: r["id"] for r in rig.rows("SELECT id, pipeline FROM pipeline_results")}
    kinds = lambda rid: {r["kind"] for r in rig.rows("SELECT DISTINCT kind FROM result_items WHERE result_id = ?", rid)}  # noqa: E731
    assert kinds(by_pipeline["knowledge_base"]) == {"retrieved", "source"}
    assert kinds(by_pipeline["aws_context"]) == {"retrieved", "source", "graph_node", "graph_edge", "document_reference"}


def test_reopening_a_conversation_restores_every_turn_and_both_panels(tmp_path):
    rig = Rig(tmp_path, [kb_events("KB one"), kb_events("KB two")], [ctx_events("CTX one"), ctx_events("CTX two")])
    first = rig.ask("Q1")
    second = rig.ask("Q2", first.conversation_id)

    restored = ComparisonStore(rig.db_path).get_conversation(first.conversation_id)  # a new store object: "after a reload"
    assert [t.question for t in restored.turns] == ["Q1", "Q2"]
    assert restored.turns[0] == first
    assert restored.turns[1] == second
    assert restored.title == "Q1"
    assert [c.conversation_id for c in ComparisonStore(rig.db_path).list_conversations()] == [first.conversation_id]


def test_the_api_restores_a_conversation_and_rejects_bad_or_unknown_ids(tmp_path):
    rig = Rig(tmp_path, [kb_events("KB one")], [ctx_events("CTX one")])
    client = app_with({dependencies.provide_comparison_service: rig.service})

    asked = client.post("/api/comparison/ask", json={"question": "Q1"})
    assert asked.status_code == 200, asked.text
    cid = asked.json()["conversation_id"]

    restored = client.get(f"/api/comparison/conversations/{cid}")
    assert restored.status_code == 200
    body = restored.json()
    assert body["turns"][0]["knowledge_base"]["answer"] == "KB one"
    assert body["turns"][0]["aws_context"]["answer"] == "CTX one"
    assert client.get("/api/comparison/conversations").json()["conversations"][0]["conversation_id"] == cid

    assert client.get("/api/comparison/conversations/does-not-exist").status_code == 404
    assert client.get("/api/comparison/conversations/bad id!").status_code == 422
    assert client.post("/api/comparison/ask", json={"question": "Q", "conversation_id": "missing"}).status_code == 404
    assert client.post("/api/comparison/ask", json={"question": "Q", "conversation_id": "../x"}).status_code == 422
    assert client.post("/api/comparison/ask", json={"question": "   "}).status_code == 422


# --------------------------------------------------------------------------- #
# Failure isolation and no fallback
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("failing", ["aws_context", "knowledge_base"])
def test_a_failure_in_one_pipeline_does_not_affect_the_other(tmp_path, failing):
    kb_script = [client_error("InternalServerException", "AgenticRetrieveStream")] if failing == "knowledge_base" else [kb_events("KB answer")]
    ctx_script = [client_error()] if failing == "aws_context" else [ctx_events("Context answer")]
    rig = Rig(tmp_path, kb_script, ctx_script)
    turn = rig.ask("Q")

    other = "aws_context" if failing == "knowledge_base" else "knowledge_base"
    bad, good = getattr(turn, failing), getattr(turn, other)
    assert bad.status == "error" and bad.retrieval_status == "error" and bad.answer is None
    assert bad.error is not None and bad.error.message
    assert good.status == "success" and good.answer and good.error is None
    # Both are saved, and the saved copy of each is the same as what was returned.
    stored = rig.service.get_conversation(turn.conversation_id).turns[0]
    assert stored.knowledge_base == turn.knowledge_base and stored.aws_context == turn.aws_context


def test_a_pipeline_that_never_answers_times_out_alone(tmp_path):
    class Hangs:
        pipeline = "aws_context"

        def retrieve(self, question, history, conversation_id):
            time.sleep(0.6)
            return PipelineResult(pipeline="aws_context", status="success", answer="late", retrieval_status="answered_with_citations", elapsed_ms=600)

    class Fast:
        pipeline = "knowledge_base"

        def retrieve(self, question, history, conversation_id):
            return PipelineResult(pipeline="knowledge_base", status="success", answer="quick", retrieval_status="answered_with_citations", elapsed_ms=1)

    service = ComparisonService(ComparisonStore(tmp_path / "c.db"), Fast(), Hangs(), timeout_seconds=0.1)
    turn = asyncio.run(service.compare("Q"))
    assert turn.knowledge_base.answer == "quick"
    assert turn.aws_context.status == "error" and turn.aws_context.error.code == "aws_timeout"


def test_a_retrieval_module_that_raises_only_fails_its_own_pipeline(tmp_path):
    class Raises:
        pipeline = "knowledge_base"

        def retrieve(self, question, history, conversation_id):
            raise RuntimeError("secret internal detail")

    class Fine:
        pipeline = "aws_context"

        def retrieve(self, question, history, conversation_id):
            return PipelineResult(pipeline="aws_context", status="success", answer="ok", retrieval_status="answered_with_citations", elapsed_ms=1)

    turn = asyncio.run(ComparisonService(ComparisonStore(tmp_path / "c.db"), Raises(), Fine()).compare("Q"))
    assert turn.knowledge_base.status == "error" and "secret" not in turn.knowledge_base.error.message
    assert turn.aws_context.answer == "ok"


def test_there_is_no_fallback_between_the_two_services(tmp_path):
    # AWS Context fails: the Knowledge Base client is called exactly once (for its own answer) and the Context panel stays empty.
    rig = Rig(tmp_path, [kb_events("KB answer")], [client_error()])
    turn = rig.ask("Q")
    assert len(rig.kb_calls) == 1 and len(rig.ctx_calls) == 1
    assert turn.aws_context.answer is None and turn.aws_context.sources == [] and turn.aws_context.retrieved == []
    assert turn.knowledge_base.answer == "KB answer"

    # Knowledge Base fails: AWS Context is called once, and the Knowledge Base panel does not show the Context answer.
    rig = Rig(tmp_path / "second", [client_error()], [ctx_events("Context answer")])
    turn = rig.ask("Q")
    assert len(rig.kb_calls) == 1 and len(rig.ctx_calls) == 1
    assert turn.knowledge_base.answer is None and turn.knowledge_base.retrieved == []
    assert turn.aws_context.answer == "Context answer"


def test_the_context_module_never_uses_the_bedrock_client_and_the_kb_module_never_uses_the_context_client():
    settings = make_settings()
    clients = make_clients(settings)

    def forbidden(**_: Any):
        raise AssertionError("the other service was called")

    clients.bedrock_agent_runtime.agentic_retrieve_stream = forbidden
    clients.bedrock_agent_runtime.retrieve = forbidden
    clients.bedrock_agent_runtime.retrieve_and_generate = forbidden
    calls: list[dict[str, Any]] = []
    install_script(clients.context, "agentic_retrieve_stream", "AgenticRetrieveStream", [client_error(), ctx_events("x")], calls)
    context = AwsContextRetrieval(clients, settings)
    failed = context.retrieve("Q", [], "conv-1")
    assert failed.status == "error"  # the failure is reported, not hidden by a Knowledge Base call
    assert context.retrieve("Q", [], "conv-1").answer == "x"

    clients2 = make_clients(settings)
    clients2.context.agentic_retrieve_stream = forbidden
    clients2.context.search_agent_context = forbidden
    kb_calls: list[dict[str, Any]] = []
    install_script(clients2.bedrock_agent_runtime, "agentic_retrieve_stream", "AgenticRetrieveStream", [client_error()], kb_calls)
    bedrock = BedrockService(clients2, settings)
    result = KnowledgeBaseRetrieval(bedrock, AssistantService(bedrock, settings)).retrieve("Q", [], "conv-1")
    assert result.status == "error" and len(kb_calls) == 1


# --------------------------------------------------------------------------- #
# Mapping: answers, sources, citations, graph, timing
# --------------------------------------------------------------------------- #
def test_knowledge_base_citations_and_sources_are_mapped_to_the_cited_chunks(tmp_path):
    other_key = f"{PREFIX}receipts/r-9.pdf"
    chunks = [chunk(INVOICE_KEY, "Invoice text", page=2.0), chunk(other_key, "Uncited chunk", page=1.0)]
    rig = Rig(tmp_path, [kb_events("  Total is USD 100.", chunks, [(2, 19, [0])])], [ctx_events("c")])
    kb = rig.ask("Q").knowledge_base

    assert kb.answer == "Total is USD 100."  # trimmed
    assert kb.retrieval_status == "answered_with_citations"
    assert [s.s3_key for s in kb.sources] == [INVOICE_KEY]  # the uncited chunk is not a source
    assert kb.sources[0].page_number == 2 and kb.sources[0].s3_uri == INVOICE_URI
    assert [(i.index, i.cited) for i in kb.retrieved] == [(0, True), (1, False)]  # but it is listed as retrieved
    citation = kb.citations[0]
    assert (citation.span_start, citation.span_end, citation.answer_span) == (0, 17, "Total is USD 100.")  # shifted by the 2 trimmed characters
    assert citation.references[0].result_index == 0 and citation.references[0].source.s3_key == INVOICE_KEY
    assert kb.trace and kb.trace[0]["step"] == "Planning"


def test_knowledge_base_answer_without_citations_is_labelled_as_such(tmp_path):
    rig = Rig(tmp_path, [kb_events("No cited answer", citations=[])], [ctx_events("c")])
    kb = rig.ask("Q").knowledge_base
    assert kb.retrieval_status == "answered_without_citations" and kb.sources == [] and kb.message


def test_no_answer_is_reported_as_no_relevant_information(tmp_path):
    rig = Rig(tmp_path, [kb_events(None, [])], [ctx_events("")])
    turn = rig.ask("Q")
    assert turn.knowledge_base.retrieval_status == "no_relevant_information" and turn.knowledge_base.answer is None
    assert turn.aws_context.retrieval_status == "no_relevant_information" and turn.aws_context.answer is None


def test_aws_context_nodes_edges_documents_and_citations_are_mapped(tmp_path):
    rig = Rig(tmp_path, [kb_events("k")], [ctx_events("Invoice INV-001 is issued by Test Supplier")])
    ctx = rig.ask("Q").aws_context

    assert ctx.status == "success" and ctx.retrieval_status == "answered_with_citations"
    assert {n.id: n.node_type for n in ctx.graph_nodes} == {"node-inv-1": "Invoice", "node-sup-1": "Supplier"}
    assert ctx.graph_nodes[0].properties["invoiceNumber"] == "INV-001"  # typed union unwrapped
    assert [(e.source, e.target, e.type) for e in ctx.graph_edges] == [("node-inv-1", "node-sup-1", "ISSUED_BY")]
    assert [d.aws_document_id for d in ctx.document_references] == [INVOICE_URI]
    assert ctx.document_references[0].source.s3_key == INVOICE_KEY and ctx.document_references[0].source.document_id
    assert [s.s3_key for s in ctx.sources] == [INVOICE_KEY]

    kinds = [r.kind for r in ctx.citations[0].references]
    assert kinds == ["node", "edge", "document"]
    node_ref, edge_ref, doc_ref = ctx.citations[0].references
    assert ctx.retrieved[node_ref.result_index].node_id == "node-inv-1"
    assert ctx.retrieved[edge_ref.result_index].item_type == "edge"
    assert ctx.retrieved[doc_ref.result_index].item_type == "document"
    assert all(ctx.retrieved[r.result_index].cited for r in ctx.citations[0].references)
    assert not ctx.retrieved[1].cited  # the supplier node was retrieved but not cited
    assert ctx.trace[0]["step"] == "Planning" and ctx.trace[0]["queries"] == ["invoice"]
    assert ctx.session_id == ctx.session_id and ctx.session_id


def test_context_citation_to_something_not_retrieved_is_kept_with_a_warning(tmp_path):
    events = ctx_events("answer")
    events[-1]["result"]["citations"] = [{"startIndex": 0, "endIndex": 6, "references": [{"nodeId": "node-unknown"}]}]
    rig = Rig(tmp_path, [kb_events("k")], [events])
    ctx = rig.ask("Q").aws_context
    assert ctx.citations[0].references[0].result_index is None
    assert any("not in the retrieved context" in w for w in ctx.warnings)


def test_a_document_outside_the_configured_bucket_is_not_given_an_s3_key(tmp_path):
    events = ctx_events("answer")
    events[-1]["result"]["retrievedContext"][-1]["documentId"] = "s3://another-bucket/other/x.pdf"
    events[-1]["result"]["citations"] = []
    rig = Rig(tmp_path, [kb_events("k")], [events])
    ctx = rig.ask("Q").aws_context
    source = ctx.document_references[0].source
    assert source.s3_key is None and source.document_id is None and source.document_name == "x.pdf"


def test_response_times_are_measured_by_each_pipeline_on_its_own(tmp_path):
    settings = make_settings()
    clients = make_clients(settings)
    delay = {"kb": 0.30, "ctx": 0.0}

    def slow_stream(events, seconds):
        class Stream(FakeStream):
            def __iter__(self):
                time.sleep(seconds)
                return super().__iter__()

        return Stream(events)

    def fake(operation: str, events: list[Any], key: str):
        def call(**params: Any) -> dict[str, Any]:
            assert_valid_request(clients.bedrock_agent_runtime if key == "kb" else clients.context, operation, params)
            return {"stream": slow_stream(events, delay[key])}

        return call

    clients.bedrock_agent_runtime.agentic_retrieve_stream = fake("AgenticRetrieveStream", kb_events("KB"), "kb")
    clients.context.agentic_retrieve_stream = fake("AgenticRetrieveStream", ctx_events("CTX"), "ctx")
    bedrock = BedrockService(clients, settings)
    service = ComparisonService(
        ComparisonStore(tmp_path / "c.db"),
        KnowledgeBaseRetrieval(bedrock, AssistantService(bedrock, settings)),
        AwsContextRetrieval(clients, settings),
    )
    turn = asyncio.run(service.compare("Q"))
    assert turn.knowledge_base.elapsed_ms >= 300
    assert turn.aws_context.elapsed_ms < 250
    stored = service.get_conversation(turn.conversation_id).turns[0]
    assert (stored.knowledge_base.elapsed_ms, stored.aws_context.elapsed_ms) == (turn.knowledge_base.elapsed_ms, turn.aws_context.elapsed_ms)


def test_a_failed_pipeline_still_reports_its_own_elapsed_time():
    result = error_result("aws_context", NotFound("x"), 1234)
    assert result.elapsed_ms == 1234 and result.status == "error"


# --------------------------------------------------------------------------- #
# No rating feature
# --------------------------------------------------------------------------- #
def test_there_is_no_way_to_store_a_rating(tmp_path):
    """The rating endpoints, models and table were removed: nothing can collect or store a rating any more."""
    rig = Rig(tmp_path, [kb_events("a")], [ctx_events("a")])
    client = app_with({dependencies.provide_comparison_service: rig.service})
    turn = client.post("/api/comparison/ask", json={"question": "Q"}).json()

    assert "evaluation" not in turn  # a turn no longer carries one
    for method, path in [
        ("post", f"/api/comparison/turns/{turn['turn_id']}/evaluation"),
        ("get", f"/api/comparison/conversations/{turn['conversation_id']}/evaluation-summary"),
    ]:
        assert getattr(client, method)(path, **({"json": {"ratings": {}}} if method == "post" else {})).status_code in (404, 405)
    paths = " ".join(client.get("/openapi.json").json()["paths"])
    assert "evaluation" not in paths
    tables = {row["name"] for row in rig.rows("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "turn_evaluations" not in tables
    assert not hasattr(rig.service, "save_evaluation") and not hasattr(rig.store, "save_evaluation")


def test_an_older_database_that_still_has_a_ratings_table_keeps_loading(tmp_path):
    """Existing databases keep their old (now unused) table; reading conversations ignores it."""
    rig = Rig(tmp_path, [kb_events("a")], [ctx_events("a")])
    turn = rig.ask("Q")
    with sqlite3.connect(rig.db_path) as db:
        db.execute("CREATE TABLE turn_evaluations (turn_id TEXT PRIMARY KEY, data_json TEXT NOT NULL, updated_at TEXT NOT NULL)")
        db.execute("INSERT INTO turn_evaluations VALUES (?, '{\"ratings\": {}}', '2030-01-01')", (turn.turn_id,))
    restored = ComparisonStore(rig.db_path).get_conversation(turn.conversation_id)
    assert restored.turns[0].knowledge_base.answer == "a" and "evaluation" not in restored.turns[0].model_dump()

# --------------------------------------------------------------------------- #
# Safety of the Context call
# --------------------------------------------------------------------------- #
def test_the_real_context_client_method_is_blocked_unless_no_trace_is_stored():
    from app.aws.read_only_guard import ReadOnlyViolation

    clients = make_clients()
    base = {"agentContextId": "ac-test-context", "messages": [{"role": "USER", "content": "x"}]}
    with pytest.raises(ReadOnlyViolation):
        clients.context.agentic_retrieve_stream(**base)
    with pytest.raises(ReadOnlyViolation):
        clients.context.agentic_retrieve_stream(**base, analysisConfiguration={"emitTrace": "ENABLED"})
    with pytest.raises(ReadOnlyViolation):
        clients.context.agentic_retrieve(**base, analysisConfiguration={"emitTrace": "DISABLED"})  # the non-streaming call stays blocked


# --------------------------------------------------------------------------- #
# Streaming: each panel gets its result as soon as it is ready
# --------------------------------------------------------------------------- #
def test_the_stream_announces_each_result_when_it_is_ready_and_ends_with_the_stored_turn(tmp_path):
    class Fast:
        pipeline = "knowledge_base"

        def retrieve(self, question, history, conversation_id):
            return PipelineResult(pipeline="knowledge_base", status="success", answer="quick", retrieval_status="answered_with_citations", elapsed_ms=1)

    class Slow:
        pipeline = "aws_context"

        def retrieve(self, question, history, conversation_id):
            time.sleep(0.4)
            return PipelineResult(pipeline="aws_context", status="success", answer="slow", retrieval_status="answered_with_citations", elapsed_ms=400)

    service = ComparisonService(ComparisonStore(tmp_path / "c.db"), Fast(), Slow())

    async def collect():
        seen: list[tuple[str, float]] = []
        begun = time.perf_counter()
        async for event in await service.compare_stream("Q"):
            seen.append((event["event"] + (":" + event["pipeline"] if "pipeline" in event else ""), time.perf_counter() - begun))
        return seen

    seen = asyncio.run(collect())
    names = [n for n, _ in seen]
    assert names == ["turn", "result:knowledge_base", "result:aws_context", "complete"]
    times = dict(seen)
    assert times["result:knowledge_base"] < 0.3 < times["result:aws_context"]  # the fast panel did not wait for the slow one


def test_the_stream_endpoint_returns_ndjson_and_normal_errors_before_it_starts(tmp_path):
    import json as _json

    rig = Rig(tmp_path, [kb_events("KB one")], [client_error()])
    client = app_with({dependencies.provide_comparison_service: rig.service})
    response = client.post("/api/comparison/ask/stream", json={"question": "Q1"})
    assert response.status_code == 200 and response.headers["content-type"].startswith("application/x-ndjson")
    events = [_json.loads(line) for line in response.text.splitlines()]
    assert [e["event"] for e in events] == ["turn", "result", "result", "complete"]
    results = {e["pipeline"]: e["result"] for e in events if e["event"] == "result"}
    assert results["knowledge_base"]["answer"] == "KB one" and results["aws_context"]["status"] == "error"
    complete = events[-1]["turn"]
    restored = client.get(f"/api/comparison/conversations/{complete['conversation_id']}").json()["turns"][0]
    assert restored == complete

    assert client.post("/api/comparison/ask/stream", json={"question": "Q", "conversation_id": "missing"}).status_code == 404
    assert client.post("/api/comparison/ask/stream", json={"question": " "}).status_code == 422


def test_presigned_links_in_retrieved_text_are_never_stored_or_returned(tmp_path):
    signed = "https://bucket.s3.amazonaws.com/doc.png?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Security-Token=SECRETTOKEN&X-Amz-Signature=abcdef"
    plain = "https://example.com/page?id=1"
    chunks = [chunk(INVOICE_KEY, f"See ![img]({signed}) and {plain}")]
    events = ctx_events("answer")
    events[-1]["result"]["retrievedContext"][0]["content"] = {"text": f"node text {signed}"}
    rig = Rig(tmp_path, [kb_events("KB answer", chunks)], [events])
    turn = rig.ask("Q")

    assert "SECRETTOKEN" not in turn.model_dump_json()
    assert plain in turn.knowledge_base.retrieved[0].text  # ordinary links are kept
    assert "[temporary link removed]" in turn.knowledge_base.retrieved[0].text
    assert "[temporary link removed]" in turn.aws_context.retrieved[0].text
    with sqlite3.connect(rig.db_path) as db:
        dump = " ".join(str(value) for row in db.execute("SELECT data_json FROM result_items") for value in row)
    assert "SECRETTOKEN" not in dump and "X-Amz-Signature" not in dump
