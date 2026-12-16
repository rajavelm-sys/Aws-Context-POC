"""Dashboard metrics: available with a value, or unavailable with a reason. Never estimated (stubbed AWS)."""

import pytest

from app.dependencies import provide_dashboard_service
from app.services.dashboard_service import DashboardService
from app.utils.exceptions import AccessDenied, AwsCredentialsError, AwsServiceUnavailable
from tests.test_invoices import PREFIX, extracted_invoice, make_service, three_invoices
from tests.helpers import app_with, extracted_invoice_text_layout, load_fixture, s3_list_response


def make_dashboard(documents: dict, extra_keys=(), **kwargs):
    """A DashboardService over the stubbed invoice service. ``extra_keys`` adds other PDFs to the one S3 listing."""
    invoices, s3_stub, runtime_stub, fetched = make_service(documents, extra_keys=extra_keys, **kwargs)
    return DashboardService(invoices._documents, invoices), s3_stub, fetched


def overview(documents, extra_keys=(), **kwargs):
    dashboard, s3_stub, fetched = make_dashboard(documents, extra_keys, **kwargs)
    return dashboard.overview()


def test_every_metric_is_available_for_complete_data():
    result = overview(three_invoices())
    assert result.total_documents.model_dump() == {"status": "available", "value": 4, "unit": "documents", "reason": None}
    assert result.invoice_count.value == 3 and result.invoice_count.status == "available"
    assert result.supplier_count.value == 2  # SUP-1 appears twice
    assert (result.outstanding_amount.status, result.outstanding_amount.value, result.outstanding_amount.unit) == ("available", 110.0, "USD")
    assert result.categories[0].model_dump() == {"category": "contracts", "label": "Supplier Contract", "count": 1}
    assert {c.category: c.count for c in result.categories} == {"contracts": 1, "invoices": 3}


def test_recent_documents_are_the_latest_five_by_modification_time():
    docs = three_invoices()
    result = overview(docs, extra_keys=[f"{PREFIX}payment_reports/PAY-{i}.pdf" for i in range(4)])
    assert len(result.recent_documents) == 5 and result.total_documents.value == 8


def test_an_unreadable_invoice_makes_the_invoice_metrics_unavailable_not_smaller():
    docs = three_invoices()
    docs["B.pdf"] = {"nonPlainTextDocumentContent": []}
    result = overview(docs)
    for metric in (result.invoice_count, result.supplier_count, result.outstanding_amount):
        assert metric.status == "unavailable" and metric.value is None and metric.reason
    assert "2 of 3" in result.invoice_count.reason
    assert result.total_documents.status == "available"  # the document count does not depend on invoice parsing


def test_the_outstanding_amount_is_unavailable_with_the_reason_when_data_is_inconsistent():
    docs = three_invoices()
    docs["B.pdf"] = extracted_invoice(number="TST-2", supplier_id="SUP-2", total="USD 50.00", paid="USD 0.00", outstanding="USD 5.00")
    result = overview(docs)
    assert result.outstanding_amount.status == "unavailable"
    assert "inconsistent" in result.outstanding_amount.reason
    assert result.invoice_count.status == "available"  # the invoices were read; only the total is refused


def test_duplicate_invoice_numbers_make_the_total_unavailable():
    docs = three_invoices()
    docs["C.pdf"] = extracted_invoice(number="TST-1", supplier_id="SUP-9", total="USD 5.00", paid="USD 0.00", outstanding="USD 5.00")
    result = overview(docs)
    assert result.outstanding_amount.status == "unavailable" and "more than one document" in result.outstanding_amount.reason


def test_suppliers_cannot_be_counted_without_supplier_ids():
    docs = three_invoices()
    docs["B.pdf"] = extracted_invoice(number="TST-2", supplier_id=None, total="USD 50.00", paid="USD 0.00", outstanding="USD 50.00")
    result = overview(docs)
    assert result.supplier_count.status == "unavailable" and "no supplier ID" in result.supplier_count.reason
    assert result.invoice_count.status == "available"


REAL_INVOICE_NAME = "INV-TEST-2026-004_supplier_invoice_clean.pdf"


def test_an_invoice_whose_header_is_running_text_is_counted_like_any_other():
    """INV-TEST-2026-004 (its recorded extraction) next to three table invoices: the cards come back."""
    docs = {**three_invoices(), REAL_INVOICE_NAME: load_fixture("invoice_inv_test_2026_004_extraction.json")}
    result = overview(docs)
    assert result.total_documents.value == 5  # four invoices and the contract
    assert (result.invoice_count.status, result.invoice_count.value) == ("available", 4)
    assert (result.supplier_count.status, result.supplier_count.value) == ("available", 3)  # SUP-1, SUP-2, SUP-TEST-004
    assert (result.outstanding_amount.status, result.outstanding_amount.value, result.outstanding_amount.unit) == ("available", 2560.0, "USD")
    assert "INV-TEST-2026-004: could not extract payment_status." in result.notes  # what could not be read is still said


def test_a_text_layout_invoice_without_a_readable_invoice_number_still_degrades_the_cards():
    docs = {**three_invoices(), "T.pdf": extracted_invoice_text_layout(number=None)}
    result = overview(docs)
    for metric in (result.invoice_count, result.supplier_count, result.outstanding_amount):
        assert metric.status == "unavailable" and metric.value is None
    assert "3 of 4" in result.invoice_count.reason


def test_an_ambiguous_supplier_id_in_text_makes_the_supplier_count_unavailable_not_guessed():
    data = extracted_invoice_text_layout()
    data["nonPlainTextDocumentContent"].append({"elementType": "TEXT", "text": "Supplier ID SUP-OTHER Notes", "tableRows": []})
    result = overview({**three_invoices(), "T.pdf": data})
    assert result.supplier_count.status == "unavailable" and "no supplier ID" in result.supplier_count.reason
    assert result.invoice_count.status == "available" and result.invoice_count.value == 4

def test_no_invoice_folder_makes_the_invoice_metrics_unavailable_not_zero():
    from app.aws.bedrock_service import BedrockService
    from app.aws.s3_service import S3Service
    from app.services.document_service import DocumentService
    from app.services.invoice_service import InvoiceService
    from tests.helpers import make_clients, make_settings, stub

    settings = make_settings()
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    s3_stub.add_response("list_objects_v2", s3_list_response([f"{PREFIX}contracts/CNT-1.pdf"]))
    documents = DocumentService(S3Service(clients, settings), settings)
    dashboard = DashboardService(documents, InvoiceService(documents, BedrockService(clients, settings, fetch_json=lambda u: {}), settings))
    result = dashboard.overview()
    assert result.invoice_count.status == "unavailable" and result.invoice_count.value is None
    assert result.outstanding_amount.value is None and "no documents" in result.outstanding_amount.reason.lower()
    assert result.total_documents.value == 1


def test_an_invoice_read_failure_degrades_the_invoice_metrics_but_not_the_page():
    docs = {name: AwsServiceUnavailable("could not download") for name in ("A.pdf", "B.pdf", "C.pdf")}
    result = overview(docs)
    assert result.total_documents.status == "available"
    assert result.outstanding_amount.status == "unavailable" and "could not be read" in result.outstanding_amount.reason


def test_a_failing_s3_listing_fails_the_whole_dashboard_with_the_real_error():
    from app.aws.bedrock_service import BedrockService
    from app.aws.s3_service import S3Service
    from app.services.document_service import DocumentService
    from app.services.invoice_service import InvoiceService
    from tests.helpers import make_clients, make_settings, stub

    settings = make_settings()
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    s3_stub.add_client_error("list_objects_v2", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)
    documents = DocumentService(S3Service(clients, settings), settings)
    dashboard = DashboardService(documents, InvoiceService(documents, BedrockService(clients, settings, fetch_json=lambda u: {}), settings))
    with pytest.raises(AccessDenied):
        dashboard.overview()


def test_a_truncated_listing_makes_the_document_count_unavailable(monkeypatch):
    monkeypatch.setattr("app.aws.s3_service.MAX_LISTED_OBJECTS", 1)
    result = overview(three_invoices())
    assert result.total_documents.status == "unavailable" and "size limit" in result.total_documents.reason


def test_the_overview_lists_s3_only_once():
    """The invoice service reuses the dashboard's listing. A second listing would hit an unstubbed call and fail."""
    dashboard, s3_stub, fetched = make_dashboard(three_invoices())
    dashboard.overview()
    s3_stub.assert_no_pending_responses()  # exactly the one queued listing was used
    assert len(fetched) == 3


def test_notes_explain_that_figures_come_from_the_last_ingestion():
    result = overview(three_invoices())
    assert any("last ingestion" in n for n in result.notes)


def test_dashboard_endpoint_end_to_end():
    dashboard, *_ = make_dashboard(three_invoices())
    client = app_with({provide_dashboard_service: dashboard})
    response = client.get("/api/dashboard/overview")
    assert response.status_code == 200
    body = response.json()
    assert body["outstanding_amount"] == {"status": "available", "value": 110.0, "unit": "USD", "reason": None}
    assert body["invoice_count"]["value"] == 3
    assert len(body["recent_documents"]) == 4 and body["generated_at"]


def test_dashboard_endpoint_returns_the_translated_error_when_credentials_are_missing():
    from app.aws.bedrock_service import BedrockService
    from app.aws.s3_service import S3Service
    from app.services.document_service import DocumentService
    from app.services.invoice_service import InvoiceService
    from tests.helpers import make_clients, make_settings, stub

    settings = make_settings()
    clients = make_clients(settings)
    stub(clients.s3).add_client_error("list_objects_v2", service_error_code="ExpiredToken", service_message="expired", http_status_code=400)
    documents = DocumentService(S3Service(clients, settings), settings)
    dashboard = DashboardService(documents, InvoiceService(documents, BedrockService(clients, settings, fetch_json=lambda u: {}), settings))
    response = app_with({provide_dashboard_service: dashboard}).get("/api/dashboard/overview")
    assert response.status_code == 503 and response.json()["error"]["code"] == "aws_credentials_unavailable"
    assert AwsCredentialsError.status_code == 503
