"""Invoice extraction from knowledge-base documents (stubbed; all data is fictional)."""

from decimal import Decimal

import pytest

from app.aws.bedrock_service import BedrockService
from app.aws.s3_service import S3Service
from app.dependencies import provide_invoice_service
from app.schemas.document import SourceReference
from app.services.document_service import DocumentService
from app.services.invoice_service import InvoiceService, parse_invoice, parse_money
from app.utils.cache import TTLCache
from app.utils.exceptions import AccessDenied, AwsCredentialsError, Conflict, NotFound
from tests.helpers import (
    BUCKET, DS_ID, KB_ID, PREFIX, app_with, extracted_invoice, extracted_invoice_text_layout, load_fixture, make_clients, make_settings, s3_list_response, stub,
)

SOURCE = SourceReference(document_id="id", document_name="TST.pdf", s3_key=f"{PREFIX}invoices/TST.pdf")


# =========================================================================== #
# Parsing (pure functions)
# =========================================================================== #
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("USD 4,200.00", ("USD", Decimal("4200.00"))),
        ("USD 0.00", ("USD", Decimal("0.00"))),
        ("eur 12.5", ("EUR", Decimal("12.5"))),
        ("1,000 USD", ("USD", Decimal("1000"))),
        ("15000", (None, Decimal("15000"))),
        ("Included for POC", (None, None)),
        ("USD", (None, None)),
        ("", (None, None)),
        (None, (None, None)),
        ("USD 1,2,3x", (None, None)),
    ],
)
def test_parse_money(text, expected):
    assert parse_money(text) == expected


def test_a_complete_invoice_is_read_by_label():
    invoice = parse_invoice(extracted_invoice(), SOURCE)
    assert invoice.invoice_number == "TST-1"
    assert invoice.supplier == "Test Supplier Ltd"
    assert invoice.supplier_id == "SUP-T1"
    assert invoice.purchase_order_number == "PO-T1"
    assert invoice.invoice_date == "01 Jan 2030"
    assert invoice.due_date == "31 Jan 2030"
    assert invoice.payment_terms == "Net 30 days"
    assert (invoice.amount, invoice.currency) == (100.0, "USD")
    assert invoice.amount_paid == 40.0
    assert invoice.outstanding_amount == 60.0
    assert invoice.payment_status == "Pending test status"
    assert invoice.missing_fields == [] and invoice.warnings == []
    assert invoice.sources == [SOURCE]  # the source reference is preserved


def test_labels_are_matched_case_insensitively_and_ignoring_extra_spaces():
    data = extracted_invoice()
    table = data["nonPlainTextDocumentContent"][1]
    table["tableRows"] = [["  INVOICE   NUMBER ", "  TST-9  "], ["supplier", "Other Ltd"]]
    invoice = parse_invoice(data, SOURCE)
    assert (invoice.invoice_number, invoice.supplier) == ("TST-9", "Other Ltd")


def test_fields_that_are_not_in_the_document_are_null_and_listed():
    invoice = parse_invoice(extracted_invoice(po=None, due=None, supplier=None), SOURCE)
    assert invoice.purchase_order_number is None and invoice.due_date is None and invoice.supplier is None
    assert invoice.missing_fields == ["supplier", "due_date", "purchase_order_number"]
    assert invoice.invoice_number == "TST-1"  # the rest is still extracted


def test_a_missing_total_is_reported_not_guessed_from_the_line_items():
    invoice = parse_invoice(extracted_invoice(drop_labels=["Total due"]), SOURCE)
    assert invoice.amount is None and invoice.currency is None
    assert "amount" in invoice.missing_fields and "currency" in invoice.missing_fields


def test_a_missing_payment_status_block_leaves_status_paid_and_outstanding_empty():
    invoice = parse_invoice(extracted_invoice(status=None), SOURCE)
    assert invoice.payment_status is None and invoice.amount_paid is None and invoice.outstanding_amount is None
    assert {"payment_status", "outstanding_amount"} <= set(invoice.missing_fields)


def test_an_unreadable_total_gives_a_warning_and_no_number():
    invoice = parse_invoice(extracted_invoice(total="to be agreed"), SOURCE)
    assert invoice.amount is None
    assert any("not a readable amount" in w for w in invoice.warnings)


def test_inconsistent_amounts_are_flagged():
    invoice = parse_invoice(extracted_invoice(total="USD 100.00", paid="USD 40.00", outstanding="USD 70.00"), SOURCE)
    assert any("does not equal total" in w for w in invoice.warnings)
    assert invoice.outstanding_amount == 70.0  # reported as written; the warning says it cannot be trusted


def test_a_currency_mismatch_is_flagged():
    invoice = parse_invoice(extracted_invoice(outstanding="EUR 60.00"), SOURCE)
    assert any("currency" in w.lower() for w in invoice.warnings)


def test_status_text_is_taken_as_written_and_overdue_is_never_computed():
    invoice = parse_invoice(extracted_invoice(status="Partially paid; balance overdue", due="01 Jan 2020"), SOURCE)
    assert invoice.payment_status == "Partially paid; balance overdue"
    invoice = parse_invoice(extracted_invoice(status="Pending approval", due="01 Jan 2020"), SOURCE)
    assert "overdue" not in (invoice.payment_status or "").lower()  # a past due date does not change the text


def test_a_document_that_is_not_an_invoice_extracts_nothing():
    data = {"nonPlainTextDocumentContent": [{"elementType": "TEXT", "text": "A policy document.", "tableRows": []}]}
    invoice = parse_invoice(data, SOURCE)
    assert invoice.invoice_number is None
    assert set(invoice.missing_fields) == {
        "invoice_number", "supplier", "invoice_date", "due_date", "purchase_order_number",
        "amount", "currency", "payment_status", "outstanding_amount",
    }


def test_empty_extracted_json_does_not_crash():
    assert parse_invoice({}, SOURCE).invoice_number is None
    assert parse_invoice({"nonPlainTextDocumentContent": None}, SOURCE).invoice_number is None


def test_status_text_split_over_lines_is_still_read():
    data = extracted_invoice(status=None)
    data["nonPlainTextDocumentContent"].append(
        {"elementType": "TEXT", "text": "Payment status Current status: Paid in full.\nAmount paid: USD\n9.00. Outstanding balance: USD\n0.00.", "tableRows": []}
    )
    invoice = parse_invoice(data, SOURCE)
    assert (invoice.payment_status, invoice.amount_paid, invoice.outstanding_amount) == ("Paid in full", 9.0, 0.0)


# =========================================================================== #
# Service: reading every invoice document
# =========================================================================== #
def make_service(documents: dict[str, dict | Exception], extra_keys=(), **kwargs):
    """An InvoiceService over stubbed S3 and a fake extracted-document fetcher. ``documents`` maps file name -> content.

    One S3 listing is queued (the invoice folder plus a contract and any ``extra_keys``).
    """
    settings = make_settings()
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    runtime_stub = stub(clients.bedrock_agent_runtime)
    keys = [f"{PREFIX}invoices/{name}" for name in documents] + [f"{PREFIX}contracts/CNT-1.pdf"] + list(extra_keys)
    fetched: list[str] = []
    contents = {f"https://download.amazonaws.com/{name}": content for name, content in documents.items()}

    def fetch(url: str):
        fetched.append(url)
        content = contents[url]
        if isinstance(content, Exception):
            raise content
        return content

    for name, content in documents.items():
        if isinstance(content, AccessDenied):  # simulate the AWS call failing instead of the download
            runtime_stub.add_client_error(
                "get_document_content", service_error_code="AccessDeniedException",
                service_message="not authorized to perform: bedrock:GetDocumentContent on resource: *", http_status_code=403,
            )
        else:
            runtime_stub.add_response(
                "get_document_content",
                {"mimeType": "application/json", "presignedUrl": f"https://download.amazonaws.com/{name}"},
                {"knowledgeBaseId": KB_ID, "dataSourceId": DS_ID, "documentId": f"s3://{BUCKET}/{PREFIX}invoices/{name}", "outputFormat": "EXTRACTED"},
            )
    s3_stub.add_response("list_objects_v2", s3_list_response(keys))
    s3 = S3Service(clients, settings)
    service = InvoiceService(
        DocumentService(s3, settings), BedrockService(clients, settings, fetch_json=fetch), settings, max_workers=1, **kwargs
    )
    return service, s3_stub, runtime_stub, fetched


def three_invoices():
    return {
        "A.pdf": extracted_invoice(number="TST-1", supplier_id="SUP-1", total="USD 100.00", paid="USD 40.00", outstanding="USD 60.00"),
        "B.pdf": extracted_invoice(number="TST-2", supplier_id="SUP-2", total="USD 50.00", paid="USD 0.00", outstanding="USD 50.00"),
        "C.pdf": extracted_invoice(number="TST-3", supplier_id="SUP-1", total="USD 10.00", paid="USD 10.00", outstanding="USD 0.00"),
    }


def test_all_invoice_documents_are_read_and_non_invoice_folders_are_ignored():
    service, s3_stub, runtime_stub, fetched = make_service(three_invoices())
    result = service.list_invoices()
    assert result.total == 3 and result.retrieval_status == "complete" and result.notes == []
    assert [i.invoice_number for i in result.invoices] == ["TST-1", "TST-2", "TST-3"]
    assert all(i.sources[0].s3_key.startswith(f"{PREFIX}invoices/") for i in result.invoices)
    assert len(fetched) == 3  # the contract in another folder was not read
    runtime_stub.assert_no_pending_responses()
    s3_stub.assert_no_pending_responses()


def test_the_outstanding_total_is_the_exact_sum_of_complete_data():
    service, *_ = make_service(three_invoices())
    snapshot = service.snapshot()
    assert snapshot.outstanding_total() == (110.0, "USD", None)


def test_decimal_sums_do_not_accumulate_float_errors():
    docs = {
        "A.pdf": extracted_invoice(number="T-1", total="USD 0.30", paid="USD 0.20", outstanding="USD 0.10"),
        "B.pdf": extracted_invoice(number="T-2", total="USD 0.30", paid="USD 0.10", outstanding="USD 0.20"),
    }
    service, *_ = make_service(docs)
    assert service.snapshot().outstanding_total()[0] == 0.3  # 0.1 + 0.2 in floats would be 0.30000000000000004


def test_one_unreadable_invoice_makes_the_status_partial_and_the_total_unavailable():
    docs = three_invoices()
    docs["B.pdf"] = {"nonPlainTextDocumentContent": []}  # fetched fine, but contains no invoice
    service, *_ = make_service(docs)
    snapshot = service.snapshot()
    assert snapshot.status == "partial" and len(snapshot.invoices) == 2
    assert any("B.pdf" in n and "No invoice number" in n for n in snapshot.notes)
    total, currency, reason = snapshot.outstanding_total()
    assert total is None and currency is None and "1 of 3" in reason


def test_a_document_that_cannot_be_downloaded_is_reported_and_blocks_the_total():
    from app.utils.exceptions import AwsServiceUnavailable

    docs = three_invoices()
    docs["C.pdf"] = AwsServiceUnavailable("The extracted document could not be downloaded.")
    service, *_ = make_service(docs)
    snapshot = service.snapshot()
    assert snapshot.status == "partial" and "C.pdf" in snapshot.failures
    assert snapshot.outstanding_total()[0] is None


def test_duplicate_invoice_numbers_block_the_total_and_the_detail_lookup():
    docs = three_invoices()
    docs["C.pdf"] = extracted_invoice(number="tst-1", supplier_id="SUP-9", total="USD 5.00", paid="USD 0.00", outstanding="USD 5.00")
    service, *_ = make_service(docs)
    snapshot = service.snapshot()
    assert snapshot.status == "partial" and snapshot.duplicate_numbers == {"tst-1": ["A.pdf", "C.pdf"]}
    assert "more than one document" in snapshot.outstanding_total()[2]
    assert any("appears in 2 documents" in n for n in snapshot.notes)
    service2, *_ = make_service(docs)
    with pytest.raises(Conflict) as info:
        service2.get_invoice("TST-1")
    assert info.value.details["documents"] == ["A.pdf", "C.pdf"]


def test_inconsistent_amounts_block_the_total():
    docs = three_invoices()
    docs["B.pdf"] = extracted_invoice(number="TST-2", total="USD 50.00", paid="USD 0.00", outstanding="USD 99.00")
    service, *_ = make_service(docs)
    snapshot = service.snapshot()
    assert snapshot.status == "partial"
    assert snapshot.outstanding_total() == (None, None, "1 invoice(s) have inconsistent amounts")


def test_more_than_one_currency_blocks_the_total():
    docs = three_invoices()
    docs["B.pdf"] = extracted_invoice(number="TST-2", total="EUR 50.00", paid="EUR 0.00", outstanding="EUR 50.00")
    service, *_ = make_service(docs)
    assert service.snapshot().outstanding_total() == (None, None, "the invoices use more than one currency")


def test_a_missing_outstanding_balance_blocks_the_total():
    docs = three_invoices()
    docs["B.pdf"] = extracted_invoice(number="TST-2", status=None)
    service, *_ = make_service(docs)
    total, _, reason = service.snapshot().outstanding_total()
    assert total is None and "no readable outstanding balance" in reason


def test_missing_fields_are_surfaced_in_the_notes():
    docs = three_invoices()
    docs["B.pdf"] = extracted_invoice(number="TST-2", po=None, total="USD 50.00", paid="USD 0.00", outstanding="USD 50.00")
    service, *_ = make_service(docs)
    result = service.list_invoices()
    assert result.retrieval_status == "partial"
    assert any("TST-2: could not extract purchase_order_number" in n for n in result.notes)


def test_no_invoice_documents_is_complete_with_a_note_not_an_error():
    settings = make_settings()
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    s3_stub.add_response("list_objects_v2", s3_list_response([f"{PREFIX}contracts/CNT-1.pdf"]))
    service = InvoiceService(DocumentService(S3Service(clients, settings), settings), BedrockService(clients, settings, fetch_json=lambda u: {}), settings)
    result = service.list_invoices()
    assert result.total == 0 and result.retrieval_status == "complete"
    assert "No PDF documents were found" in result.notes[0]
    s3_stub.add_response("list_objects_v2", s3_list_response([f"{PREFIX}contracts/CNT-1.pdf"]))
    assert service.snapshot().outstanding_total()[0] is None  # nothing to total is not a total of zero


def test_when_every_read_fails_for_an_aws_reason_that_error_is_raised():
    docs = {name: AccessDenied("denied") for name in ("A.pdf", "B.pdf", "C.pdf")}
    service, *_ = make_service(docs)
    with pytest.raises(AccessDenied) as info:
        service.snapshot()
    assert info.value.details["operation"] == "GetDocumentContent"
    assert info.value.details["missing_permission"] == "bedrock:GetDocumentContent"


def test_parsed_invoices_are_cached_while_the_s3_object_is_unchanged():
    cache: TTLCache = TTLCache(60)
    docs = three_invoices()
    service, s3_stub, _, fetched = make_service(docs, cache=cache)
    service.snapshot()
    assert len(fetched) == 3
    # second read: same S3 listing (same keys, sizes, last-modified), no new GetDocumentContent queued
    s3_stub.add_response("list_objects_v2", s3_list_response([f"{PREFIX}invoices/{n}" for n in docs] + [f"{PREFIX}contracts/CNT-1.pdf"]))
    again = service.snapshot()
    assert len(fetched) == 3 and len(again.invoices) == 3


def test_a_changed_s3_object_is_read_again():
    cache: TTLCache = TTLCache(60)
    docs = {"A.pdf": extracted_invoice(number="TST-1")}
    service, s3_stub, runtime_stub, fetched = make_service(docs, cache=cache)
    service.snapshot()
    runtime_stub.add_response(
        "get_document_content", {"mimeType": "application/json", "presignedUrl": "https://download.amazonaws.com/A.pdf"}
    )
    s3_stub.add_response("list_objects_v2", s3_list_response([f"{PREFIX}invoices/A.pdf"], sizes={f"{PREFIX}invoices/A.pdf": 9999}))
    service.snapshot()
    assert len(fetched) == 2  # the size changed, so the cache entry no longer applies


# =========================================================================== #
# Detail lookup
# =========================================================================== #
def test_one_invoice_is_found_by_number_ignoring_case_and_spaces():
    service, *_ = make_service(three_invoices())
    assert service.get_invoice("  tst-2 ").invoice_number == "TST-2"


def test_an_unknown_invoice_is_a_404():
    service, *_ = make_service(three_invoices())
    with pytest.raises(NotFound) as info:
        service.get_invoice("NOPE-1")
    assert "NOPE-1" in info.value.message


def test_the_404_mentions_unreadable_documents_when_there_are_some():
    docs = three_invoices()
    docs["C.pdf"] = {"nonPlainTextDocumentContent": []}
    service, *_ = make_service(docs)
    with pytest.raises(NotFound) as info:
        service.get_invoice("TST-3")
    assert "could not be read" in info.value.message and info.value.details["unreadable_documents"] == ["C.pdf"]


# =========================================================================== #
# HTTP
# =========================================================================== #
def test_invoice_endpoints_end_to_end():
    docs = three_invoices()
    service, s3_stub, _, fetched = make_service(docs)
    client = app_with({provide_invoice_service: service})
    listing = client.get("/api/invoices")
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 3 and body["retrieval_status"] == "complete"
    assert body["invoices"][0]["sources"][0]["document_name"] == "A.pdf"

    # The S3 listing is read on every request; the parsed invoices come from the cache (no new downloads).
    s3_stub.add_response("list_objects_v2", s3_list_response([f"{PREFIX}invoices/{n}" for n in docs] + [f"{PREFIX}contracts/CNT-1.pdf"]))
    detail = client.get("/api/invoices/TST-2")
    assert detail.status_code == 200 and detail.json()["supplier_id"] == "SUP-2"
    assert len(fetched) == 3


def test_invoice_number_with_slashes_is_routable_and_validated():
    service, *_ = make_service({"A.pdf": extracted_invoice(number="INV/2030/001")})
    client = app_with({provide_invoice_service: service})
    ok = client.get("/api/invoices/INV/2030/001")
    assert ok.status_code == 200 and ok.json()["invoice_number"] == "INV/2030/001"
    bad = client.get("/api/invoices/%3Cscript%3E")
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "validation_error"


def test_invoice_credentials_failure_is_a_503_with_the_error_envelope():
    docs = {name: AwsCredentialsError("expired") for name in ("A.pdf",)}
    service, *_ = make_service(docs)
    client = app_with({provide_invoice_service: service})
    response = client.get("/api/invoices")
    assert response.status_code == 503 and response.json()["error"]["code"] == "aws_credentials_unavailable"

# =========================================================================== #
# Fallback: labelled values in running text (the layout of a newly uploaded invoice)
# =========================================================================== #
REAL_INVOICE = "invoice_inv_test_2026_004_extraction.json"
REAL_INVOICE_NAME = "INV-TEST-2026-004_supplier_invoice_clean.pdf"


def text_element(text):
    return {"elementType": "TEXT", "text": text, "tableRows": []}


def with_text(data, *texts):
    data["nonPlainTextDocumentContent"].extend(text_element(t) for t in texts)
    return data


def text_only(*texts):
    return {"nonPlainTextDocumentContent": [text_element(t) for t in texts]}


# ---- normal ---------------------------------------------------------------- #
def test_a_header_given_as_running_text_is_read_by_its_labels():
    invoice = parse_invoice(extracted_invoice_text_layout(), SOURCE)
    assert (invoice.invoice_number, invoice.supplier_id, invoice.supplier) == ("TXT-1", "SUP-X1", "Text Layout Supplies Ltd")
    assert (invoice.invoice_date, invoice.due_date, invoice.purchase_order_number, invoice.payment_terms) == (
        "05 Feb 2030", "07 Mar 2030", "PO-X1", "Net 30 days",
    )
    assert (invoice.amount, invoice.currency, invoice.amount_paid, invoice.outstanding_amount) == (500.0, "USD", 100.0, 400.0)
    assert invoice.payment_status == "Awaiting approval"
    assert invoice.missing_fields == [] and invoice.warnings == []
    assert invoice.sources == [SOURCE]


def test_the_real_test_invoice_is_read_from_its_running_text():
    """INV-TEST-2026-004: the header and the totals are running text. Only its line items are a table."""
    invoice = parse_invoice(load_fixture(REAL_INVOICE), SOURCE)
    assert invoice.invoice_number == "INV-TEST-2026-004"
    assert invoice.supplier == "POC Demo Supplies Pvt. Ltd."
    assert invoice.supplier_id == "SUP-TEST-004"
    assert invoice.purchase_order_number == "PO-TEST-004"
    assert invoice.invoice_date == "13 Dec 2026" and invoice.due_date == "12 Jan 2027"
    assert invoice.payment_terms == "Net 30 days"
    assert (invoice.amount, invoice.currency, invoice.amount_paid, invoice.outstanding_amount) == (2450.0, "USD", 0.0, 2450.0)
    assert invoice.warnings == []


def test_the_real_test_invoices_payment_status_stays_empty_because_nothing_marks_where_it_ends():
    """"Payment Status Pending approval" is followed by a disclaimer with no label or punctuation: no value boundary."""
    invoice = parse_invoice(load_fixture(REAL_INVOICE), SOURCE)
    assert invoice.payment_status is None
    assert invoice.missing_fields == ["payment_status"]


def test_a_colon_after_a_label_is_accepted():
    invoice = parse_invoice(text_only("Invoice Number: N-1 Invoice Date: 01 Jan 2030 Notes: none"), SOURCE)
    assert (invoice.invoice_number, invoice.invoice_date) == ("N-1", "01 Jan 2030")


def test_the_longest_label_wins_so_supplier_id_is_not_read_as_a_supplier_name():
    invoice = parse_invoice(text_only("Supplier ID SUP-9 Invoice Number N-1 Address: 1 Road"), SOURCE)
    assert invoice.supplier_id == "SUP-9" and invoice.supplier is None


def test_a_payment_status_with_a_following_label_is_read():
    invoice = parse_invoice(text_only("Payment Status Pending approval Amount Paid USD 0.00 Notes x"), SOURCE)
    assert invoice.payment_status == "Pending approval" and invoice.amount_paid == 0.0


def test_the_plain_text_of_a_document_is_scanned_too():
    invoice = parse_invoice({"plainTextDocumentContent": "Invoice Number N-9 Invoice Date 01 Jan 2030 Notes"}, SOURCE)
    assert (invoice.invoice_number, invoice.invoice_date) == ("N-9", "01 Jan 2030")


@pytest.mark.parametrize("date", ["13 Dec 2026", "13 December 2026", "Dec 13, 2026", "2026-12-13", "13/12/2026", "13.12.2026"])
def test_the_usual_date_shapes_are_accepted_as_written(date):
    assert parse_invoice(text_only(f"Invoice Date {date} Notes"), SOURCE).invoice_date == date


# ---- the table-based layout is unchanged ----------------------------------- #
def test_a_complete_table_invoice_gets_the_same_result_with_and_without_other_label_like_text():
    plain = parse_invoice(extracted_invoice(), SOURCE)
    noisy = parse_invoice(
        with_text(extracted_invoice(), "Invoice Number X-1 Total Due USD 1.00 Amount Paid USD 9.00 Payment Status Other Notes"), SOURCE
    )
    assert noisy == plain  # nothing is missing, so the text is not consulted


# ---- mixed layout ----------------------------------------------------------- #
def test_a_value_from_a_table_is_never_replaced_by_text():
    data = with_text(extracted_invoice(number="TBL-1"), "Invoice Number OTHER-9 Invoice Date 01 Jan 1999 Notes")
    invoice = parse_invoice(data, SOURCE)
    assert (invoice.invoice_number, invoice.invoice_date) == ("TBL-1", "01 Jan 2030")
    assert invoice.warnings == []


def test_text_fills_only_the_fields_the_table_did_not_give():
    data = with_text(extracted_invoice(po=None, due=None), "Purchase Order PO-TXT Due Date 20 Feb 2030 Notes")
    invoice = parse_invoice(data, SOURCE)
    assert (invoice.purchase_order_number, invoice.due_date) == ("PO-TXT", "20 Feb 2030")
    assert (invoice.invoice_number, invoice.supplier, invoice.invoice_date) == ("TST-1", "Test Supplier Ltd", "01 Jan 2030")
    assert invoice.missing_fields == [] and invoice.warnings == []


def test_the_total_from_a_table_is_kept_and_the_rest_of_the_financials_come_from_text():
    data = with_text(extracted_invoice(status=None), "Amount Paid USD 30.00 Outstanding Amount USD 70.00 Payment Status Part paid Notes end")
    invoice = parse_invoice(data, SOURCE)
    assert (invoice.amount, invoice.currency) == (100.0, "USD")
    assert (invoice.amount_paid, invoice.outstanding_amount, invoice.payment_status) == (30.0, 70.0, "Part paid")
    assert invoice.warnings == []


def test_the_status_block_wins_over_labelled_text():
    data = with_text(extracted_invoice(), "Amount Paid USD 99.00 Outstanding Amount USD 1.00 Payment Status Other Notes x")
    invoice = parse_invoice(data, SOURCE)
    assert (invoice.amount_paid, invoice.outstanding_amount, invoice.payment_status) == (40.0, 60.0, "Pending test status")


def test_a_repeated_label_in_text_is_not_even_looked_at_when_the_table_has_the_field():
    invoice = parse_invoice(with_text(extracted_invoice(), "Invoice Number A-1 Invoice Number B-2 Notes"), SOURCE)
    assert invoice.invoice_number == "TST-1" and invoice.warnings == []


def test_the_text_fallback_does_not_look_for_a_total_when_a_table_row_gave_one_even_an_unreadable_one():
    invoice = parse_invoice(with_text(extracted_invoice(total="to be agreed"), "Total Due USD 100.00 Notes"), SOURCE)
    assert invoice.amount is None
    assert len([w for w in invoice.warnings if "not a readable amount" in w]) == 1


def test_the_repeated_text_of_a_table_element_is_ignored():
    """The knowledge base repeats a table's surrounding text in `sectionBody`. It is not scanned."""
    data = extracted_invoice_text_layout()
    data["nonPlainTextDocumentContent"][1]["sectionBody"] = "Invoice Number OTHER-5 Notes"
    data["nonPlainTextDocumentContent"][1]["text"] = "Invoice Number OTHER-6 Notes"
    invoice = parse_invoice(data, SOURCE)
    assert invoice.invoice_number == "TXT-1" and invoice.warnings == []


# ---- ambiguous -------------------------------------------------------------- #
def test_a_label_given_twice_with_different_values_leaves_the_field_empty_and_warns():
    data = with_text(extracted_invoice_text_layout(), "Invoice Number OTHER-1 Notes")
    invoice = parse_invoice(data, SOURCE)
    assert invoice.invoice_number is None and "invoice_number" in invoice.missing_fields
    assert any("invoice number is given more than once" in w and "'TXT-1'" in w and "'OTHER-1'" in w for w in invoice.warnings)
    assert invoice.supplier_id == "SUP-X1"  # the other fields are not affected


def test_a_label_given_twice_with_the_same_value_is_used_without_a_warning():
    invoice = parse_invoice(with_text(extracted_invoice_text_layout(), "Invoice Number TXT-1 Notes"), SOURCE)
    assert invoice.invoice_number == "TXT-1" and invoice.warnings == []


def test_the_same_amount_written_two_ways_is_not_a_conflict():
    invoice = parse_invoice(with_text(extracted_invoice_text_layout(), "Total Due USD 500 Notes"), SOURCE)
    assert invoice.amount == 500.0 and invoice.warnings == []


def test_two_different_totals_leave_the_amount_empty_and_warn():
    invoice = parse_invoice(with_text(extracted_invoice_text_layout(), "Total Due USD 999.00 Notes"), SOURCE)
    assert invoice.amount is None and invoice.currency is None
    assert any("invoice total is given more than once" in w for w in invoice.warnings)
    assert (invoice.amount_paid, invoice.outstanding_amount) == (100.0, 400.0)


def test_two_different_labels_for_the_same_field_with_different_values_are_a_conflict():
    invoice = parse_invoice(text_only("Due Date 01 Mar 2030 Payment Due Date 02 Mar 2030 Notes"), SOURCE)
    assert invoice.due_date is None and any("due date is given more than once" in w for w in invoice.warnings)


def test_a_conflicting_total_blocks_the_outstanding_total_of_the_whole_service():
    docs = {**three_invoices(), "T.pdf": with_text(extracted_invoice_text_layout(), "Total Due USD 999.00 Notes")}
    service, *_ = make_service(docs)
    total, currency, reason = service.snapshot().outstanding_total()
    assert total is None and currency is None  # a total that cannot be trusted is never summed
    assert reason == "1 invoice(s) have no readable outstanding balance or currency"


def test_a_title_in_capitals_is_not_a_supplier_label():
    invoice = parse_invoice(text_only("SUPPLIER INVOICE POC TEST DOCUMENT Invoice Number N-1 Address: 1 Road"), SOURCE)
    assert invoice.supplier is None and invoice.invoice_number == "N-1"


def test_a_heading_in_title_case_is_not_taken_as_a_supplier_name():
    invoice = parse_invoice(text_only("Supplier Invoice POC Test Address: 1 Road Invoice Number N-1 Notes"), SOURCE)
    assert invoice.supplier is None


def test_a_bare_supplier_label_needs_a_terminator_after_the_value():
    invoice = parse_invoice(text_only("Invoice Number N-1 Supplier Acme Ltd Invoice Date 01 Jan 2030 Notes"), SOURCE)
    assert invoice.supplier is None  # the value ends at another label, not at a terminator
    assert invoice.invoice_date == "01 Jan 2030"


@pytest.mark.parametrize("label", ["Supplier", "Vendor"])
def test_a_bare_supplier_or_vendor_label_followed_by_a_terminator_is_read(label):
    assert parse_invoice(text_only(f"{label} Acme Trading Co. Address: 1 Road"), SOURCE).supplier == "Acme Trading Co."


def test_an_explicit_supplier_name_label_needs_no_terminator():
    invoice = parse_invoice(text_only("Supplier Name Acme Ltd Invoice Date 01 Jan 2030 Notes"), SOURCE)
    assert invoice.supplier == "Acme Ltd"


@pytest.mark.parametrize(
    "text",
    ["invoice number N-1 invoice date 01 Jan 2030 Notes", "Invoice number N-1 Invoice date 01 Jan 2030 Notes", "INVOICE NUMBER N-1 INVOICE DATE 01 JAN 2030 Notes"],
)
def test_labels_are_matched_only_as_printed_in_title_case(text):
    invoice = parse_invoice(text_only(text), SOURCE)
    assert invoice.invoice_number is None and invoice.invoice_date is None


# ---- fail closed ------------------------------------------------------------ #
def test_a_label_with_nothing_after_it_has_no_value():
    assert parse_invoice(text_only("Invoice Number N-1"), SOURCE).invoice_number is None
    assert parse_invoice(text_only("Invoice Number"), SOURCE).invoice_number is None


def test_the_last_label_of_a_text_has_no_value_even_when_words_follow_it():
    invoice = parse_invoice(text_only("Payment Status Pending approval This is a fictional invoice and nothing marks where the status ends."), SOURCE)
    assert invoice.payment_status is None


def test_a_value_that_does_not_have_the_shape_of_its_field_is_left_empty():
    invoice = parse_invoice(text_only("Invoice Number two words Invoice Date soon Due Date 31 Jan 2030 Notes"), SOURCE)
    assert invoice.invoice_number is None and invoice.invoice_date is None
    assert invoice.due_date == "31 Jan 2030"  # a neighbour with a good value is still read


def test_an_over_long_value_is_left_empty():
    assert parse_invoice(text_only("Payment Terms " + "x" * 130 + " Notes"), SOURCE).payment_terms is None


def test_a_label_in_a_sentence_does_not_produce_a_value():
    invoice = parse_invoice(text_only("Please quote the Invoice Number on all letters. Total Due USD 5.00 Notes"), SOURCE)
    assert invoice.invoice_number is None and invoice.amount == 5.0


def test_an_unreadable_amount_in_text_gives_the_usual_warning_and_no_number():
    invoice = parse_invoice(text_only("Total Due to be agreed Amount Paid USD 0.00 Notes"), SOURCE)
    assert invoice.amount is None and invoice.amount_paid == 0.0
    assert any("not a readable amount" in w and "Total Due" in w for w in invoice.warnings)


def test_inconsistent_amounts_read_from_text_are_flagged_like_those_from_tables():
    invoice = parse_invoice(with_text(extracted_invoice_text_layout(outstanding="USD 999.00")), SOURCE)
    assert invoice.outstanding_amount == 999.0 and any("does not equal total" in w for w in invoice.warnings)


def test_a_currency_mismatch_between_text_values_is_flagged():
    invoice = parse_invoice(extracted_invoice_text_layout(outstanding="EUR 400.00"), SOURCE)
    assert any("currency" in w.lower() for w in invoice.warnings)


def test_a_policy_document_with_no_invoice_labels_still_extracts_nothing():
    data = {"nonPlainTextDocumentContent": [text_element("A payment policy. Approval is needed above the limit. Notes apply.")]}
    invoice = parse_invoice(data, SOURCE)
    assert invoice.invoice_number is None and invoice.warnings == []


@pytest.mark.parametrize("data", [{"nonPlainTextDocumentContent": [{"elementType": "TEXT", "text": None}]}, {"plainTextDocumentContent": 5}, {"nonPlainTextDocumentContent": [{"elementType": "TEXT"}]}])
def test_odd_text_elements_do_not_crash_the_fallback(data):
    assert parse_invoice(data, SOURCE).invoice_number is None


# ---- through the service ---------------------------------------------------- #
def test_the_real_test_invoice_is_listed_beside_table_invoices_and_reported_as_partial():
    service, s3_stub, runtime_stub, fetched = make_service({**three_invoices(), REAL_INVOICE_NAME: load_fixture(REAL_INVOICE)})
    result = service.list_invoices()
    assert result.total == 4
    assert [i.invoice_number for i in result.invoices] == ["INV-TEST-2026-004", "TST-1", "TST-2", "TST-3"]
    assert result.retrieval_status == "partial"
    assert result.notes == ["INV-TEST-2026-004: could not extract payment_status."]
    runtime_stub.assert_no_pending_responses()


def test_the_real_test_invoice_is_found_by_its_number():
    service, *_ = make_service({**three_invoices(), REAL_INVOICE_NAME: load_fixture(REAL_INVOICE)})
    invoice = service.get_invoice("inv-test-2026-004")
    assert invoice.supplier_id == "SUP-TEST-004" and invoice.outstanding_amount == 2450.0
    assert invoice.sources[0].document_name == REAL_INVOICE_NAME


def test_the_outstanding_total_includes_the_text_layout_invoice():
    service, *_ = make_service({**three_invoices(), REAL_INVOICE_NAME: load_fixture(REAL_INVOICE)})
    total, currency, reason = service.snapshot().outstanding_total()
    assert (total, currency, reason) == (60.0 + 50.0 + 0.0 + 2450.0, "USD", None)


# =========================================================================== #
# A layout with a totals table and colon-labelled running text (the uploaded invoice INV-DEMO-2026-105)
# =========================================================================== #
DEMO_INVOICE = "invoice_inv_demo_2026_105_extraction.json"  # the knowledge base's real extraction of the uploaded PDF


def table_only(*rows):
    return {"nonPlainTextDocumentContent": [{"elementType": "TABLE", "text": "", "tableRows": [list(r) for r in rows]}]}


def test_the_uploaded_demo_invoice_is_read_completely():
    """Totals are a 2-column table without a header; supplier and status are colon-labelled running text."""
    invoice = parse_invoice(load_fixture(DEMO_INVOICE), SOURCE)
    assert invoice.invoice_number == "INV-DEMO-2026-105"
    assert invoice.supplier == "BluePeak Office Supplies Pvt. Ltd."
    assert invoice.supplier_id == "SUP-DEMO-105"
    assert (invoice.invoice_date, invoice.due_date, invoice.purchase_order_number) == ("14 December 2026", "13 January 2027", "PO-DEMO-105")
    assert (invoice.amount, invoice.currency, invoice.amount_paid, invoice.outstanding_amount) == (825.0, "USD", 200.0, 625.0)
    assert invoice.payment_status == "Partially Paid"
    assert invoice.missing_fields == [] and invoice.warnings == []


def test_total_invoice_amount_is_a_total_label_in_a_table_and_in_text():
    assert parse_invoice(table_only(["Total Invoice Amount", "USD 825.00"]), SOURCE).amount == 825.0
    assert parse_invoice(text_only("Total Invoice Amount USD 825.00 Notes x"), SOURCE).amount == 825.0


def test_a_subtotal_or_tax_row_is_never_taken_as_the_total():
    invoice = parse_invoice(table_only(["Subtotal", "USD 750.00"], ["Tax (10%)", "USD 75.00"]), SOURCE)
    assert invoice.amount is None and "amount" in invoice.missing_fields


def test_amount_paid_and_outstanding_are_read_from_table_rows():
    invoice = parse_invoice(table_only(["Total Amount", "USD 100.00"], ["Amount Paid", "USD 40.00"], ["Outstanding Balance", "USD 60.00"]), SOURCE)
    assert (invoice.amount, invoice.amount_paid, invoice.outstanding_amount, invoice.currency) == (100.0, 40.0, 60.0, "USD")
    assert invoice.warnings == []


def test_an_unreadable_paid_or_outstanding_row_is_a_warning_and_is_not_looked_for_in_the_text():
    data = table_only(["Amount Paid", "see attached"], ["Outstanding Amount", "USD 60.00"])
    data["nonPlainTextDocumentContent"].append(text_element("Amount Paid USD 99.00 Notes x"))
    invoice = parse_invoice(data, SOURCE)
    assert invoice.amount_paid is None
    assert any("'amount paid' is not a readable amount" in w for w in invoice.warnings)
    assert invoice.outstanding_amount == 60.0


def test_table_amounts_that_do_not_add_up_are_flagged_not_corrected():
    invoice = parse_invoice(table_only(["Total Amount", "USD 100.00"], ["Amount Paid", "USD 40.00"], ["Outstanding Amount", "USD 70.00"]), SOURCE)
    assert invoice.outstanding_amount == 70.0
    assert any("does not equal total" in w for w in invoice.warnings)


def test_the_status_block_still_wins_over_table_rows():
    data = table_only(["Amount Paid", "USD 1.00"], ["Outstanding Amount", "USD 2.00"])
    data["nonPlainTextDocumentContent"].append(text_element("Current status: Paid. Amount paid: USD 5.00. Outstanding balance: USD 0.00"))
    invoice = parse_invoice(data, SOURCE)
    assert (invoice.payment_status, invoice.amount_paid, invoice.outstanding_amount) == ("Paid", 5.0, 0.0)


def test_a_bare_supplier_label_is_read_when_both_labels_are_written_with_a_colon():
    invoice = parse_invoice(text_only("Supplier: Acme Trading Ltd. Supplier ID: SUP-1 Notes x"), SOURCE)
    assert invoice.supplier == "Acme Trading Ltd." and invoice.supplier_id == "SUP-1"


@pytest.mark.parametrize(
    "text",
    [
        "Supplier Acme Trading Ltd. Supplier ID: SUP-1 Notes x",  # no colon after the bare label
        "Supplier: Acme Trading Ltd. Supplier ID SUP-1 Notes x",  # no colon after the next label
        "Supplier: Invoice Number: N-1 Notes x",  # nothing between the labels
        "Supplier: Supplier Invoice Number: N-1 Notes x",  # a value that starts like another label
    ],
)
def test_a_bare_supplier_label_without_colons_on_both_sides_is_still_not_read(text):
    assert parse_invoice(text_only(text), SOURCE).supplier is None


def test_bank_reference_ends_a_payment_status():
    invoice = parse_invoice(text_only("Payment Status: Partially Paid Bank Reference: REF-1 (fictional) Notes: x"), SOURCE)
    assert invoice.payment_status == "Partially Paid"


def test_a_payment_status_that_runs_into_a_sentence_is_still_not_read():
    """Unchanged rule: with no label or terminator after it, nothing marks where the value ends."""
    invoice = parse_invoice(text_only("Payment Status Pending approval This is a fictional invoice created solely to test"), SOURCE)
    assert invoice.payment_status is None



# =========================================================================== #
# The printed lines of the PDF, for a value at the end of a line (INV-TEST-2026-004's payment status)
# =========================================================================== #
REAL_INVOICE_LINES = "invoice_inv_test_2026_004_pdf_lines.json"  # the real PDF's lines (pypdf, read from S3 read-only)


def test_the_real_test_invoices_payment_status_is_read_from_its_own_printed_line():
    """The knowledge base joins the lines ("... Pending approval This is a fictional ..."); the PDF ends the line."""
    invoice = parse_invoice(load_fixture(REAL_INVOICE), SOURCE, pdf_lines=load_fixture(REAL_INVOICE_LINES))
    assert invoice.payment_status == "Pending approval"
    assert invoice.missing_fields == [] and invoice.warnings == []
    # everything else is what the knowledge base's text gave, unchanged
    assert (invoice.amount, invoice.amount_paid, invoice.outstanding_amount, invoice.currency) == (2450.0, 0.0, 2450.0, "USD")
    assert invoice.supplier == "POC Demo Supplies Pvt. Ltd." and invoice.payment_terms == "Net 30 days"


def test_without_the_pdf_lines_the_result_is_exactly_as_before():
    assert parse_invoice(load_fixture(REAL_INVOICE), SOURCE, pdf_lines=None) == parse_invoice(load_fixture(REAL_INVOICE), SOURCE)
    assert parse_invoice(load_fixture(REAL_INVOICE), SOURCE, pdf_lines=[]).payment_status is None


def test_a_line_value_never_replaces_a_value_the_knowledge_base_gave():
    data = text_only("Payment Status Paid Amount Paid USD 5.00 Notes x")
    invoice = parse_invoice(data, SOURCE, pdf_lines=["Payment Status Overdue", "Amount Paid USD 9.00"])
    assert invoice.payment_status == "Paid" and invoice.amount_paid == 5.0


def test_a_table_value_is_never_replaced_by_a_line():
    invoice = parse_invoice(extracted_invoice(), SOURCE, pdf_lines=["Invoice Number OTHER-1", "Total Due USD 1.00"])
    assert invoice.invoice_number == parse_invoice(extracted_invoice(), SOURCE).invoice_number
    assert invoice.amount == parse_invoice(extracted_invoice(), SOURCE).amount


def test_a_field_with_conflicting_values_in_the_text_is_not_filled_from_the_lines():
    data = text_only("Payment Status Paid Notes x", "Payment Status Unpaid Notes y")
    invoice = parse_invoice(data, SOURCE, pdf_lines=["Payment Status Paid"])
    assert invoice.payment_status is None
    assert any("given more than once" in w for w in invoice.warnings)


def test_on_a_line_the_value_ends_at_the_next_label_or_at_the_end_of_the_line():
    invoice = parse_invoice({}, SOURCE, pdf_lines=["Invoice Number N-1 Invoice Date 01 Jan 2030", "Payment Status Awaiting approval"])
    assert (invoice.invoice_number, invoice.invoice_date, invoice.payment_status) == ("N-1", "01 Jan 2030", "Awaiting approval")


def test_a_label_alone_on_its_line_has_no_value():
    invoice = parse_invoice({}, SOURCE, pdf_lines=["Payment Status", "Pending approval"])
    assert invoice.payment_status is None


@pytest.mark.parametrize("line", ["Supplier", "Supplier Copy", "Supplier Invoice Number N-1"])
def test_on_a_line_a_bare_supplier_label_needs_a_colon(line):
    assert parse_invoice({}, SOURCE, pdf_lines=[line]).supplier is None


def test_on_a_line_a_bare_supplier_label_with_a_colon_is_read():
    assert parse_invoice({}, SOURCE, pdf_lines=["Supplier: Acme Trading Ltd."]).supplier == "Acme Trading Ltd."


def test_conflicting_line_values_leave_the_field_empty_with_a_warning():
    invoice = parse_invoice({}, SOURCE, pdf_lines=["Payment Status Paid", "Payment Status Unpaid"])
    assert invoice.payment_status is None
    assert any("given more than once" in w for w in invoice.warnings)


def test_a_line_value_must_still_have_the_shape_of_its_field():
    long_status = "Payment Status " + "x" * 80
    invoice = parse_invoice({}, SOURCE, pdf_lines=[long_status, "Invoice Date someday", "Amount Paid lots"])
    assert invoice.payment_status is None and invoice.invoice_date is None and invoice.amount_paid is None


# ---- the service: when the PDF is read, and what a failure does -------------- #
class FakePdfSource:
    """Stands in for S3Service.get_pdf_bytes."""

    def __init__(self, data=b"%PDF-fake", error=None):
        self.data, self.error, self.calls = data, error, []

    def get_pdf_bytes(self, key, max_bytes):
        self.calls.append((key, max_bytes))
        if self.error:
            raise self.error
        return self.data


def _lines_reader(lines):
    seen = []

    def read(data):
        seen.append(data)
        return lines

    read.seen = seen
    return read


def test_the_service_reads_the_pdf_lines_only_for_an_incomplete_invoice():
    pdf = FakePdfSource()
    reader = _lines_reader(load_fixture(REAL_INVOICE_LINES))
    service, *_ = make_service({"A.pdf": extracted_invoice(number="TST-1"), "T.pdf": load_fixture(REAL_INVOICE)}, s3=pdf, line_reader=reader)
    result = service.list_invoices()
    by_number = {i.invoice_number: i for i in result.invoices}
    assert by_number["INV-TEST-2026-004"].payment_status == "Pending approval"
    assert by_number["INV-TEST-2026-004"].missing_fields == []
    assert [key for key, _ in pdf.calls] == [f"{PREFIX}invoices/T.pdf"]  # the complete invoice A.pdf is not read again
    assert len(reader.seen) == 1


def test_the_lines_are_read_once_and_then_come_from_the_cache():
    pdf = FakePdfSource()
    service, *_ = make_service({"T.pdf": load_fixture(REAL_INVOICE)}, s3=pdf, line_reader=_lines_reader(load_fixture(REAL_INVOICE_LINES)))
    document = next(d for d in service._documents.list_documents().documents if d.name == "T.pdf")
    service._read_one(document)
    service._read_one(document)
    assert len(pdf.calls) == 1


@pytest.mark.parametrize("error", [AccessDenied("no s3:GetObject"), NotFound("gone"), AwsCredentialsError("expired")])
def test_a_pdf_that_cannot_be_read_keeps_the_knowledge_base_result(error):
    service, *_ = make_service({"T.pdf": load_fixture(REAL_INVOICE)}, s3=FakePdfSource(error=error), line_reader=_lines_reader(["Payment Status X"]))
    invoice = service.list_invoices().invoices[0]
    assert invoice.payment_status is None and invoice.missing_fields == ["payment_status"]


@pytest.mark.parametrize("data,lines", [(None, ["Payment Status X"]), (b"%PDF-1", None)])
def test_a_pdf_too_large_or_not_extractable_keeps_the_knowledge_base_result(data, lines):
    service, *_ = make_service({"T.pdf": load_fixture(REAL_INVOICE)}, s3=FakePdfSource(data=data), line_reader=_lines_reader(lines))
    assert service.list_invoices().invoices[0].payment_status is None


def test_without_an_s3_source_nothing_more_is_read():
    service, *_ = make_service({"T.pdf": load_fixture(REAL_INVOICE)})
    assert service.list_invoices().invoices[0].payment_status is None



# =========================================================================== #
# The currency printed in the column header of a totals table (INV-GRAPH-201: "Amount (USD)" | "825.00")
# =========================================================================== #
GRAPH_INVOICE = "invoice_inv_graph_201_extraction.json"  # the knowledge base's real extraction of the uploaded PDF


def header_table(header, *rows):
    return {"nonPlainTextDocumentContent": [{"elementType": "TABLE", "text": "", "tableColumnHeaders": [list(header)], "tableRows": [list(header), *[list(r) for r in rows]]}]}


GRAPH_INVOICE_LINES = "invoice_inv_graph_201_pdf_lines.json"  # the real PDF's lines (read-only from S3)


def test_the_uploaded_graph_invoice_gets_its_currency_from_the_column_header():
    """The knowledge base's text alone: amounts and currency are read; PO and status run into unknown labels."""
    invoice = parse_invoice(load_fixture(GRAPH_INVOICE), SOURCE)
    assert invoice.invoice_number == "INV-GRAPH-201" and invoice.supplier == "BluePeak Office Supplies Pvt. Ltd."
    assert (invoice.amount, invoice.currency, invoice.amount_paid, invoice.outstanding_amount) == (825.0, "USD", 200.0, 625.0)
    assert invoice.missing_fields == ["purchase_order_number", "payment_status"] and invoice.warnings == []


def test_the_uploaded_graph_invoice_is_complete_with_its_printed_lines():
    """As the application reads it: the printed lines end "Purchase Order: PO-GRAPH-201" and the status on their line."""
    invoice = parse_invoice(load_fixture(GRAPH_INVOICE), SOURCE, pdf_lines=load_fixture(GRAPH_INVOICE_LINES))
    assert invoice.purchase_order_number == "PO-GRAPH-201" and invoice.payment_status == "Partially Paid"
    assert (invoice.amount, invoice.currency, invoice.amount_paid, invoice.outstanding_amount) == (825.0, "USD", 200.0, 625.0)
    assert invoice.missing_fields == [] and invoice.warnings == []


def test_a_plain_amount_takes_the_currency_of_its_column_header():
    invoice = parse_invoice(header_table(["Description", "Amount (EUR)"], ["Total Amount", "100.00"], ["Amount Paid", "40.00"], ["Outstanding Amount", "60.00"]), SOURCE)
    assert (invoice.amount, invoice.currency) == (100.0, "EUR") and invoice.warnings == []


@pytest.mark.parametrize("header", ["Amount", "Amount (usd)", "Amount (US Dollars)", "Amount USD", "Amount (USD) total", "Amount (US)"])
def test_a_header_without_a_bracketed_three_letter_code_gives_no_currency(header):
    invoice = parse_invoice(header_table(["Description", header], ["Total Amount", "100.00"]), SOURCE)
    assert invoice.amount == 100.0 and invoice.currency is None and "currency" in invoice.missing_fields


def test_a_currency_written_in_the_cell_wins_over_the_header():
    invoice = parse_invoice(header_table(["Description", "Amount (USD)"], ["Total Amount", "EUR 100.00"]), SOURCE)
    assert invoice.currency == "EUR"


def test_a_header_currency_that_differs_from_another_written_currency_is_flagged():
    invoice = parse_invoice(header_table(["Description", "Amount (USD)"], ["Total Amount", "100.00"], ["Amount Paid", "EUR 40.00"], ["Outstanding Amount", "60.00"]), SOURCE)
    assert invoice.currency == "USD"
    assert any("differs from the invoice currency" in w for w in invoice.warnings)


def test_a_header_currency_applies_only_to_its_own_table():
    data = header_table(["Description", "Amount (USD)"], ["Subtotal", "10.00"])
    data["nonPlainTextDocumentContent"].append({"elementType": "TABLE", "text": "", "tableColumnHeaders": [], "tableRows": [["Total Amount", "100.00"]]})
    invoice = parse_invoice(data, SOURCE)
    assert invoice.amount == 100.0 and invoice.currency is None


def test_a_header_currency_in_another_column_is_not_used():
    invoice = parse_invoice(header_table(["Total Amount", "100.00", "Price (USD)"]), SOURCE)
    assert invoice.currency is None
