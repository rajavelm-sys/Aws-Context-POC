"""Live checks of every endpoint against the real AWS resources (read-only).

    python -m pytest -m integration

The assistant tests call Bedrock (a few cents in total). Everything else only reads.
"""

from __future__ import annotations

import base64
import re
import urllib.error
import urllib.parse
import urllib.request

import pytest

from app.utils.validators import decode_document_id
from tests.integration import ground_truth as truth

pytestmark = pytest.mark.integration


# --------------------------------------------------------------------------- health
def test_health_reports_every_aws_service_ok(live):
    body = live.client.get("/api/health?refresh=true").json()
    assert body["status"] == "ok", body["aws"]["services"]
    assert {k: v["status"] for k, v in body["aws"]["services"].items()} == {
        "credentials": "ok", "s3": "ok", "knowledge_base": "ok", "agent_context": "ok",
    }
    # The account id is masked in every response: eight asterisks and the last four digits, which are the end of the
    # account number that this project's bucket name carries.
    assert body["aws"]["account_id"] == "********" + live.settings.s3_bucket_name[-4:]
    assert "token" not in str(body).lower() and "secret" not in str(body).lower()


# --------------------------------------------------------------------------- documents
def test_documents_are_the_known_pdfs_in_four_categories(live):  # the counts are in ground_truth.py
    body = live.client.get("/api/documents").json()
    assert body["total"] == truth.DOCUMENT_COUNT and body["truncated"] is False
    categories: dict[str, int] = {}
    for doc in body["documents"]:
        assert doc["name"].lower().endswith(".pdf") and doc["file_type"] == "pdf"
        assert doc["s3_key"].startswith(live.settings.s3_prefix)
        assert decode_document_id(doc["document_id"], live.settings.s3_prefix) == doc["s3_key"]
        assert doc["size_bytes"] > 0 and doc["last_modified"]
        categories[doc["category"]] = categories.get(doc["category"], 0) + 1
    assert categories == truth.CATEGORIES


def test_document_metadata_and_errors(live):
    first = live.client.get("/api/documents").json()["documents"][0]
    detail = live.client.get(f"/api/documents/{first['document_id']}")
    assert detail.status_code == 200 and detail.json()["size_bytes"] == first["size_bytes"]

    outside = base64.urlsafe_b64encode(b"some-other-prefix/x.pdf").decode().rstrip("=")
    assert live.client.get(f"/api/documents/{outside}").status_code == 400
    missing = base64.urlsafe_b64encode((live.settings.s3_prefix + "invoices/DOES-NOT-EXIST.pdf").encode()).decode().rstrip("=")
    response = live.client.get(f"/api/documents/{missing}")
    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"


def test_the_preview_url_serves_the_pdf_inline_and_is_not_a_public_link(live):
    doc = next(d for d in live.client.get("/api/documents").json()["documents"] if d["category"] == "invoices")
    response = live.client.get(f"/api/documents/{doc['document_id']}/preview")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    preview = response.json()
    url = urllib.parse.urlparse(preview["url"])
    query = urllib.parse.parse_qs(url.query)
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"] and preview["expires_in_seconds"] == 300

    request = urllib.request.Request(preview["url"], headers={"Range": "bytes=0-7"})
    with urllib.request.urlopen(request, timeout=30) as served:
        assert served.status == 206
        assert served.headers["Content-Type"] == "application/pdf" and served.headers["Content-Disposition"] == "inline"
        assert served.read() == b"%PDF-1.4"

    unsigned = f"{url.scheme}://{url.netloc}{url.path}"
    with pytest.raises(urllib.error.HTTPError) as anonymous:
        urllib.request.urlopen(unsigned, timeout=30)
    assert anonymous.value.code == 403  # the document is not public

    tampered = preview["url"].replace("X-Amz-Signature=", "X-Amz-Signature=00")
    with pytest.raises(urllib.error.HTTPError) as altered:
        urllib.request.urlopen(tampered, timeout=30)
    assert altered.value.code == 403


# --------------------------------------------------------------------------- invoices
def test_invoices_are_extracted_exactly_from_the_documents(live):
    body = live.client.get("/api/invoices").json()
    # The test invoice's payment status cannot be read (no end marker in its text), so the list is "partial" with one note.
    assert body["total"] == len(truth.INVOICES) and body["retrieval_status"] == truth.INVOICES_RETRIEVAL_STATUS
    assert body["notes"] == truth.INVOICE_NOTES
    found = {i["invoice_number"]: i for i in body["invoices"]}
    assert set(found) == set(truth.INVOICES)
    for number, expected in truth.INVOICES.items():
        invoice = found[number]
        for field, value in expected.items():
            assert invoice[field] == value, f"{number}.{field}: {invoice[field]!r} != {value!r}"
        assert invoice["missing_fields"] == truth.INVOICE_MISSING_FIELDS.get(number, []) and invoice["warnings"] == []
        source = invoice["sources"][0]
        expected_name = truth.INVOICE_DOCUMENT_NAMES.get(number)
        name_ok = source["document_name"] == expected_name if expected_name else source["document_name"].startswith(number)
        assert name_ok and source["s3_key"].startswith(live.settings.s3_prefix + "invoices/"), source["document_name"]


def test_one_invoice_by_number(live):
    response = live.client.get("/api/invoices/INV-002")
    assert response.status_code == 200 and response.json()["outstanding_amount"] == 2200.0
    assert live.client.get("/api/invoices/inv-002").status_code == 200  # case does not matter
    unknown = live.client.get("/api/invoices/INV-999")
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "not_found"
    assert live.client.get("/api/invoices/%3Cscript%3E").status_code == 400


# --------------------------------------------------------------------------- dashboard
def test_the_dashboard_metrics_come_from_the_documents(live):
    body = live.client.get("/api/dashboard/overview").json()
    assert body["total_documents"] == {"status": "available", "value": truth.DOCUMENT_COUNT, "unit": "documents", "reason": None}
    assert body["invoice_count"]["value"] == len(truth.INVOICES) and body["supplier_count"]["value"] == truth.SUPPLIER_COUNT
    assert all(note in body["notes"] for note in truth.INVOICE_NOTES)  # what could not be read is still said
    assert body["outstanding_amount"] == {"status": "available", "value": truth.TOTAL_OUTSTANDING, "unit": "USD", "reason": None}
    assert {c["category"]: c["count"] for c in body["categories"]} == truth.CATEGORIES
    assert len(body["recent_documents"]) == 5


# --------------------------------------------------------------------------- assistant
def test_the_assistant_answers_from_the_documents_with_real_citations(live):
    response = live.client.post("/api/assistant/ask", json={"question": "What is the outstanding balance on invoice INV-002?"})
    assert response.status_code == 200
    body = response.json()
    assert body["retrieval_status"] == "answered_with_citations"
    assert "2,200" in body["answer"]

    names = {s["document_name"] for s in body["sources"]}
    assert "INV-002_supplier_invoice.pdf" in names

    # Only cited documents are listed, and every one of them is a real, previewable document.
    cited = {r["s3_key"] for c in body["citations"] for r in c["references"]}
    assert cited == {s["s3_key"] for s in body["sources"]}
    for source in body["sources"]:
        assert source["s3_key"].startswith(live.settings.s3_prefix)
        assert live.client.get(f"/api/documents/{source['document_id']}").status_code == 200
    for citation in body["citations"]:
        assert 0 <= citation["span_start"] <= citation["span_end"] <= len(body["answer"])


_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_DATE = re.compile(rf"\b\d{{1,2}} {_MONTH} \d{{4}}\b")
# Every wording a model uses to say a thing is absent. The model's phrasing varies between runs ("isn't",
# "doesn't", "no document", "not found", ...), so this is deliberately broad.
_ABSENCE = re.compile(
    r"(?i)(isn't|is not|aren't|are not|doesn't|does not|don't|do not|didn't|did not|no (?:document|field|mention|record|such)|"
    r"not (?:contain|found|mention|present|available|labell?ed|listed|specified)|cannot find|couldn't find|unable to find|(?:wasn't|was not|weren't|were not) able to find|there is no)"
)


def test_the_assistant_does_not_invent_a_value_that_is_not_in_the_documents(live):
    """The documents have effective, invoice, due and payment dates, but no 'initial release date'.

    What matters is that the answer says so and does not present any date as the release date. The model's wording
    varies, so the check is on meaning (absence signalled; no date labelled as the release date), not on one phrase.
    """
    response = live.client.post(
        "/api/assistant/ask", json={"question": "What is the initial release date mentioned in the available documents?"}
    )
    assert response.status_code == 200
    body = response.json()
    answer = body["answer"] or ""
    assert _ABSENCE.search(answer), f"the answer does not say that the term is absent:\n{answer}"
    assert body["retrieval_status"] in {"answered_with_citations", "no_relevant_information"}

    # No sentence may claim that a date IS the initial release date.
    claims = re.findall(rf"(?i)initial release date[^.\n|]{{0,40}}\b(?:is|was|:)\b[^.\n|]{{0,30}}{_DATE.pattern}", answer)
    assert claims == [], f"the answer presents a date as the initial release date: {claims}"

    # The answer is allowed to mention real dates (the model offers the nearest fields), but it must cite sources for them.
    if _DATE.search(answer):
        assert body["sources"], "the answer quotes dates but cites no source"


def test_a_question_outside_the_documents_is_not_presented_as_cited(live):
    body = live.client.post("/api/assistant/ask", json={"question": "Who won the football world cup in 1998?"}).json()
    assert body["sources"] == []  # nothing is passed off as a source
    assert body["retrieval_status"] in {"answered_without_citations", "no_relevant_information"}
    if body["retrieval_status"] == "answered_without_citations":
        assert body["message"]


# --------------------------------------------------------------------------- graph
def independent_census(live):
    """Read the whole agent context without GraphService: unfiltered searches, one search per node type seen,
    then a traversal from every node until no new node appears. Returns (node ids by type, edge keys)."""
    from app.aws.context_service import unwrap_properties

    context, agent_context_id = live.clients.context, live.settings.aws_context_agent_context_id
    nodes: dict[str, str | None] = {}

    def search(query, **extra):
        token = None
        for _ in range(10):
            request = dict(agentContextId=agent_context_id, query=query, searchType="AUTO", maxResults=50, **extra)
            if token:
                request["nextToken"] = token
            response = context.search_agent_context(**request)
            for item in response.get("items", []):
                nodes[item["nodeId"]] = unwrap_properties(item.get("properties")).get("nodeType")
            token = response.get("nextToken")
            if not token or not response.get("items"):
                break

    for query in ("entity", "ontology", "invoice", "supplier", "document", "property"):
        search(query)
    for node_type in sorted({t for t in nodes.values() if t}):
        search("entity", filter={"equalTo": {"key": "nodeType", "value": {"stringValue": node_type}}})

    edges: set[tuple[str, str, str | None]] = set()
    frontier, done = list(nodes), set()
    while frontier:
        done.update(frontier)
        new: list[str] = []
        for node_id in frontier:
            token = None
            for _ in range(20):
                request = dict(agentContextId=agent_context_id, nodeId=node_id, traversalStrategy={"direction": "BOTH", "maxDepth": 1}, maxResults=200)
                if token:
                    request["nextToken"] = token
                response = context.traverse_agent_context(**request)
                for item in response.get("items", []):
                    if item["nodeId"] not in nodes:
                        nodes[item["nodeId"]] = unwrap_properties(item.get("properties")).get("nodeType")
                        new.append(item["nodeId"])
                    for path_edge in item.get("pathEdges", []):
                        edge_type = unwrap_properties(path_edge.get("properties")).get("edgeType")
                        edges.add((path_edge["edgeId"]["from"], path_edge["edgeId"]["to"], edge_type if isinstance(edge_type, str) else None))
                token = response.get("nextToken")
                if not token:
                    break
        frontier = [n for n in new if n not in done]
    return nodes, edges


def test_the_graph_has_the_same_entities_and_relationships_as_an_independent_read_of_aws_context(live):
    body = live.client.get("/api/graph?refresh=true").json()
    assert body["complete"] is True and body["truncated"] is False, (
        f"the graph is incomplete (complete={body['complete']}, truncated={body['truncated']}); notes: {body['notes']}"
    )
    api_nodes = [n["id"] for n in body["nodes"]]
    api_edges = [(e["source"], e["target"], e["type"]) for e in body["edges"]]
    assert len(set(api_nodes)) == len(api_nodes), "no entity is returned twice"
    assert len(set(api_edges)) == len(api_edges), "no relationship is returned twice"

    nodes, edges = independent_census(live)
    assert set(api_nodes) == set(nodes), f"missing {sorted(set(nodes) - set(api_nodes))[:3]}, extra {sorted(set(api_nodes) - set(nodes))[:3]}"
    assert set(api_edges) == edges, f"missing {len(edges - set(api_edges))}, extra {len(set(api_edges) - edges)}"
    from collections import Counter

    assert Counter(n["type"] for n in body["nodes"]) == Counter(nodes.values())
    assert Counter(e["type"] for e in body["edges"]) == Counter(k[2] for k in edges)
    ids = set(api_nodes)
    for source, target, _ in api_edges:
        assert source in ids and target in ids  # an edge never points outside the returned nodes


def test_the_graph_contains_the_ontology_and_the_data(live):
    body = live.client.get("/api/graph").json()
    counts = body["node_type_counts"]
    ontology_labels = [k for k, v in counts.items() if k not in ("Document", "API", "Ontology Class", "Ontology Property", "Retrieval Instruction", "Unknown")]
    assert len(ontology_labels) == truth.ONTOLOGY_NODE_TYPES
    assert {k for k in ontology_labels if counts[k] == 0} == truth.EMPTY_ONTOLOGY_TYPES
    assert counts["Document"] == truth.GRAPH_DOCUMENT_NODES
    assert counts["Ontology Class"] == truth.ONTOLOGY_NODE_TYPES, "every ontology type is also a class node"
    assert counts["Ontology Property"] > 0
    assert any("No entities were extracted" in n for n in body["notes"])
    for node in body["nodes"]:
        assert node["id"]

def test_graph_documents_map_back_to_real_files(live):
    graph = live.client.get("/api/graph").json()
    document_nodes = [n for n in graph["nodes"] if n["type_label"] == "Document"]
    keys = {d["s3_key"] for d in live.client.get("/api/documents").json()["documents"]}
    for node in document_nodes:
        source = node["properties"].get("bedrockDocument", "")
        assert source.endswith(tuple(keys)), f"{node['id']} does not point at a known S3 object"
