"""Shared helpers for unit tests.

Nothing here talks to AWS. Clients are real botocore clients (so request and response shapes are
checked against the installed AWS service models) whose calls are answered by ``Stubber``, or, for
event streams, by a recording fake that validates the request against the same models.

All data built here is obviously fictional (test names, dates in 2030). It exists only to exercise
the parsers and formatters; the application itself contains no data.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

import boto3
from botocore.stub import Stubber
from botocore.validate import ParamValidator

from app.aws.aws_clients import AwsClients
from app.config import Settings

PREFIX = "test-prefix/"
BUCKET = "test-finance-bucket"
KB_ID = "KBTEST0001"
DS_ID = "DSTEST0001"
CONTEXT_ID = "ac-test-context"
NODE_NS = "CUSTOM::TEST_NAMESPACE::V::"
MODIFIED = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = dict(
        s3_bucket_name=BUCKET,
        s3_prefix=PREFIX,
        bedrock_knowledge_base_id=KB_ID,
        bedrock_data_source_id=DS_ID,
        aws_context_agent_context_id=CONTEXT_ID,
        aws_context_connection_name="test-connection",
    )
    values.update(overrides)
    return Settings(**values)


def make_clients(settings: Settings | None = None) -> AwsClients:
    """Real (offline) clients with FAKE static credentials, so signing works without any AWS identity."""
    session = boto3.session.Session(
        aws_access_key_id="AKIAFAKEFAKEFAKEFAKE",
        aws_secret_access_key="fake-secret-for-offline-tests",
        region_name="us-east-1",
    )
    return AwsClients(settings or make_settings(), session=session)


def stub(client: Any) -> Stubber:
    stubber = Stubber(client)
    stubber.activate()
    return stubber


def assert_valid_request(client: Any, operation: str, params: dict[str, Any]) -> None:
    """Fail unless ``params`` is a valid request for ``operation`` according to the AWS service model."""
    shape = client.meta.service_model.operation_model(operation).input_shape
    report = ParamValidator().validate(params, shape)
    assert not report.has_errors(), report.generate_report()


# --------------------------------------------------------------------------- #
# Event streams (Stubber does not support them)
# --------------------------------------------------------------------------- #
class FakeStream:
    """An iterable event stream that records whether it was closed. An Exception item is raised when reached."""

    def __init__(self, events: Iterable[Any]) -> None:
        self._events = list(events)
        self.closed = False

    def __iter__(self):
        for event in self._events:
            if isinstance(event, BaseException):
                raise event
            yield event

    def close(self) -> None:
        self.closed = True


def install_stream(client: Any, method: str, operation: str, events: Iterable[Any], calls: list[dict[str, Any]]) -> FakeStream:
    """Replace ``client.<method>`` with a fake that validates the request, records it and returns a stream."""
    stream = FakeStream(events)

    def fake(**params: Any) -> dict[str, Any]:
        assert_valid_request(client, operation, params)
        calls.append(params)
        return {"stream": stream}

    setattr(client, method, fake)
    return stream


# --------------------------------------------------------------------------- #
# S3
# --------------------------------------------------------------------------- #
def s3_entry(key: str, size: int = 1234, modified: datetime = MODIFIED) -> dict[str, Any]:
    return {"Key": key, "Size": size, "LastModified": modified, "ETag": '"etag"', "StorageClass": "STANDARD"}


def s3_list_response(keys: Iterable[str], *, token: str | None = None, sizes: dict[str, int] | None = None) -> dict[str, Any]:
    entries = [s3_entry(k, (sizes or {}).get(k, 1234)) for k in keys]
    response: dict[str, Any] = {"Name": BUCKET, "Prefix": PREFIX, "KeyCount": len(entries), "MaxKeys": 1000, "IsTruncated": token is not None}
    if entries:
        response["Contents"] = entries
    if token:
        response["NextContinuationToken"] = token
    return response


# --------------------------------------------------------------------------- #
# Knowledge base documents
# --------------------------------------------------------------------------- #
def _table(rows: list[list[str]], section: str) -> dict[str, Any]:
    return {"elementType": "TABLE", "text": "", "sectionTitle": section, "tableRows": rows, "tableRowsCount": len(rows)}


def _text(text: str) -> dict[str, Any]:
    return {"elementType": "TEXT", "text": text, "tableRows": []}


def extracted_invoice(
    number: str | None = "TST-1",
    supplier: str | None = "Test Supplier Ltd",
    supplier_id: str | None = "SUP-T1",
    po: str | None = "PO-T1",
    date: str | None = "01 Jan 2030",
    due: str | None = "31 Jan 2030",
    terms: str | None = "Net 30 days",
    total: str | None = "USD 100.00",
    paid: str | None = "USD 40.00",
    outstanding: str | None = "USD 60.00",
    status: str | None = "Pending test status",
    drop_labels: Iterable[str] = (),
) -> dict[str, Any]:
    """The extracted-document JSON of a fictional invoice, in the shape GetDocumentContent returns."""
    header = [["Field", "Value"]]
    for label, value in [
        ("Invoice number", number), ("Supplier ID", supplier_id), ("Supplier", supplier), ("Purchase order", po),
        ("Invoice date", date), ("Payment due date", due), ("Payment terms", terms),
    ]:
        if value is not None and label not in set(drop_labels):
            header.append([label, value])
    lines = [["Description", "Amount"], ["Test service", total or ""], ["Subtotal", total or ""], ["Tax", "Included"]]
    if total is not None and "Total due" not in set(drop_labels):
        lines.append(["Total due", total])
    elements = [_text("TEST INVOICE Invoice details "), _table(header, "Invoice details"), _text(" Line item "), _table(lines, "Line item")]
    if status is not None and paid is not None and outstanding is not None:
        elements.append(
            _text(f" Payment status Current status: {status}. Amount paid: {paid}. Outstanding balance: {outstanding}. Related records None.")
        )
    return {"documentType": "PDF", "outputFormat": "JSON", "plainTextDocumentContent": None, "nonPlainTextDocumentContent": elements}


def extracted_invoice_text_layout(
    number: str | None = "TXT-1",
    supplier_id: str | None = "SUP-X1",
    supplier: str | None = "Text Layout Supplies Ltd",
    po: str | None = "PO-X1",
    date: str | None = "05 Feb 2030",
    due: str | None = "07 Mar 2030",
    terms: str | None = "Net 30 days",
    total: str | None = "USD 500.00",
    paid: str | None = "USD 100.00",
    outstanding: str | None = "USD 400.00",
    status: str | None = "Awaiting approval",
    status_ends_with_a_label: bool = True,
) -> dict[str, Any]:
    """The extracted-document JSON of a fictional invoice whose header and totals are RUNNING TEXT, not a table.

    This is the layout the knowledge base returned for a newly uploaded invoice. A ``None`` leaves that label out.
    ``status_ends_with_a_label`` puts a terminator ("Notes") after the status, so that its value has an end.
    """

    def part(label: str, value: str | None) -> str:
        return f"{label} {value} " if value is not None else ""

    header = (
        "TEXT LAYOUT INVOICE FICTIONAL ONLY "
        + part("Invoice Number", number) + part("Invoice Date", date) + part("Supplier ID", supplier_id)
        + part("Due Date", due) + part("Purchase Order", po) + part("Payment Terms", terms) + part("Supplier", supplier)
        + "Address: 1 Test Street Email: accounts@example.invalid Bill To Test Buyer"
    )
    totals = (
        f" Subtotal {total} Tax Included "
        + part("Total Due", total) + part("Amount Paid", paid) + part("Outstanding Amount", outstanding)
        + part("Payment Status", status)
        + ("Notes This is a fictional invoice." if status_ends_with_a_label else "This is a fictional invoice.")
    )
    elements = [
        _text(header),
        _table([["Description", "Quantity", "Unit Price (USD)", "Amount (USD)"], ["Test service", "1", "500.00", "500.00"]], "Bill To"),
        _text(totals),
    ]
    return {"documentType": "PDF", "outputFormat": "JSON", "plainTextDocumentContent": None, "nonPlainTextDocumentContent": elements}


def load_fixture(name: str) -> dict[str, Any]:
    """A JSON file from ``tests/fixtures`` (read fresh each time, so a test may change it)."""
    import json
    from pathlib import Path

    return json.loads((Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# Bedrock agentic retrieval
# --------------------------------------------------------------------------- #
def chunk(key: str | None, text: str = "chunk text", page: float | None = 1.0, *, use_uri: bool = False, **extra: Any) -> dict[str, Any]:
    metadata: dict[str, Any] = {"_document_title": (key or "unknown.pdf").rsplit("/", 1)[-1], **extra}
    if page is not None:
        metadata["_excerpt_page_number"] = page
    if key is not None:
        if use_uri:
            metadata["_source_uri"] = f"https://{BUCKET}.s3.amazonaws.com/{key}"
        else:
            metadata["_document_id"] = f"s3://{BUCKET}/{key}"
    return {"content": {"mimeType": "text/plain", "text": text}, "metadata": metadata, "sourceRetriever": {"identifier": KB_ID}}


def agentic_result(answer: str | None, results: list[dict[str, Any]], citations: list[tuple[int, int, list[int]]]) -> dict[str, Any]:
    event: dict[str, Any] = {"results": results}
    if answer is not None:
        event["generatedResponse"] = {
            "answer": answer,
            "citations": [
                {"startIndex": s, "endIndex": e, "references": [{"resultIndex": i} for i in idx]} for s, e, idx in citations
            ],
        }
    return {"result": event}


def trace_event() -> dict[str, Any]:
    return {"traceEvent": {"id": "t1", "timestamp": 1, "attributes": {"step": "Planning", "status": "SUCCEEDED", "message": "ok"}}}


# --------------------------------------------------------------------------- #
# AWS Context
# --------------------------------------------------------------------------- #
def agent_context_response(ontology_ids: Iterable[str] = ("arn:aws:context:us-east-1:111122223333:ontology/ont-test",), status: str = "ACTIVE") -> dict[str, Any]:
    mappings = [{"ontologyId": o} for o in ontology_ids]
    response: dict[str, Any] = {
        "id": CONTEXT_ID,
        "arn": f"arn:aws:context:us-east-1:111122223333:agent-context/{CONTEXT_ID}",
        "name": "test-context",
        "status": status,
        "createdAt": MODIFIED,
        "updatedAt": MODIFIED,
        "encryptionConfig": {"encryptionMode": "AWS_OWNED"},
    }
    if mappings:
        response["connectionMappings"] = [
            {"connectionId": "arn:aws:context:us-east-1:111122223333:connection/conn-test", "ontologyMappings": mappings}
        ]
    return response


def ontology_response(type_names: Iterable[str] | None, ontology_id: str = "ont-test") -> dict[str, Any]:
    response: dict[str, Any] = {
        "arn": f"arn:aws:context:us-east-1:111122223333:ontology/{ontology_id}",
        "id": ontology_id,
        "version": "1.0.0",
        "status": "PUBLISHED",
        "updatedAt": MODIFIED,
    }
    if type_names is not None:
        response["template"] = json.dumps({"Ontology": {"NodeTypeDefs": [{"typeName": t} for t in type_names], "EdgeTypeDefs": []}})
    return response


def string_value(value: str) -> dict[str, str]:
    return {"stringValue": value}


def search_item(node_id: str, node_type: str | None = None, **props: Any) -> dict[str, Any]:
    properties: dict[str, Any] = {k: v if isinstance(v, dict) else string_value(str(v)) for k, v in props.items()}
    if node_type is not None:
        properties["nodeType"] = string_value(node_type)
    return {"nodeId": node_id, "entityType": "NODE", "score": 0.5, "properties": properties}


def search_response(items: list[dict[str, Any]], token: str | None = None) -> dict[str, Any]:
    response: dict[str, Any] = {"items": items}
    if token:
        response["nextToken"] = token
    return response


def traverse_item(node_id: str, node_type: str | None, edges: list[tuple[str, str, str]], **props: Any) -> dict[str, Any]:
    properties: dict[str, Any] = {k: string_value(str(v)) for k, v in props.items()}
    if node_type is not None:
        properties["nodeType"] = string_value(node_type)
    return {
        "nodeId": node_id,
        "depth": 1,
        "properties": properties,
        "pathEdges": [
            {"edgeId": {"from": f, "to": t}, "properties": {"edgeType": string_value(et)}} for f, t, et in edges
        ],
    }


def traverse_response(items: list[dict[str, Any]], token: str | None = None) -> dict[str, Any]:
    response: dict[str, Any] = {"items": items}
    if token:
        response["nextToken"] = token
    return response


# --------------------------------------------------------------------------- #
# FastAPI wiring
# --------------------------------------------------------------------------- #
# The application only accepts requests that come from this machine and are addressed to a local name (see app/security.py),
# so test clients present themselves like the real browser does: Host 127.0.0.1:8000, client address 127.0.0.1.
LOCAL_BASE_URL = "http://127.0.0.1:8000"
LOCAL_CLIENT = ("127.0.0.1", 50000)


def local_test_client(app: Any, **kwargs: Any):
    from fastapi.testclient import TestClient

    return TestClient(app, base_url=LOCAL_BASE_URL, client=LOCAL_CLIENT, **kwargs)


def app_with(overrides: dict[Callable[..., Any], Any]):
    """A FastAPI test client whose dependency providers are replaced by the given instances."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    def returning(instance: Any) -> Callable[[], Any]:
        # A closure with NO parameters: a lambda default argument would be read by FastAPI as a query parameter.
        def provide() -> Any:
            return instance

        return provide

    app = create_app()
    for provider, instance in overrides.items():
        app.dependency_overrides[provider] = returning(instance)
    return local_test_client(app, raise_server_exceptions=False)
