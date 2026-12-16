"""Uploading a new document: validation, duplicate checks, the S3 write and its confirmation (stubbed S3, no AWS).

Every S3 request is checked by botocore's Stubber against the real S3 service model, so a malformed
PutObject or HeadObject fails here.
"""

import base64
import hashlib

import pytest

from app.aws import s3_service
from app.aws.s3_service import S3Service
from app.dependencies import provide_settings, provide_upload_service
from app.schemas.upload import ProcessingStatus
from app.services.document_service import DocumentService
from app.services.upload_service import UploadService
from app.utils.exceptions import (
    AccessDenied,
    AwsServiceUnavailable,
    Conflict,
    PayloadTooLarge,
    UnsupportedMediaType,
    ValidationFailed,
)
from app.utils.validators import encode_document_id, sanitize_upload_filename, validate_pdf_content, validate_upload_category
from tests.helpers import BUCKET, MODIFIED, PREFIX, app_with, make_clients, make_settings, stub
from tests.pdf_factory import pdf_with_javascript, valid_pdf

HEADER = b"%PDF-1.4\n"
FOOTER = b"\ntrailer\n<< /Root 1 0 R >>\nstartxref\n9\n%%EOF\n"


def make_pdf(body: bytes = b"") -> bytes:
    """A real, well-formed PDF. ``body`` only sets how much padding it carries (to test the size limit)."""
    return valid_pdf(padding=len(body))


def entry(key: str, etag: str = "0" * 32, size: int = 1234) -> dict:
    return {"Key": key, "Size": size, "LastModified": MODIFIED, "ETag": f'"{etag}"', "StorageClass": "STANDARD"}


def listing(*entries: dict) -> dict:
    return {"Name": BUCKET, "Prefix": PREFIX, "KeyCount": len(entries), "MaxKeys": 1000, "IsTruncated": False, "Contents": list(entries)}


EXISTING_INVOICE = f"{PREFIX}invoices/INV-001.pdf"
EXISTING_CONTRACT = f"{PREFIX}contracts/CNT-001.pdf"
EXISTING = listing(entry(EXISTING_INVOICE, etag="a" * 32), entry(EXISTING_CONTRACT, etag="b" * 32))


def checksum_b64(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


def put_params(key: str, data: bytes) -> dict:
    return {
        "Bucket": BUCKET,
        "Key": key,
        "Body": data,
        "ContentType": "application/pdf",
        "ChecksumSHA256": checksum_b64(data),
        "IfNoneMatch": "*",
        "Metadata": {"sha256": hashlib.sha256(data).hexdigest(), "uploaded-by": "finance-document-intelligence"},
    }


def head_response(data: bytes, *, size: int | None = None, checksum: str | None = "same") -> dict:
    response = {"ContentLength": len(data) if size is None else size, "LastModified": MODIFIED, "ETag": '"c0ffee"'}
    if checksum == "same":
        response["ChecksumSHA256"] = checksum_b64(data)
    elif checksum:
        response["ChecksumSHA256"] = checksum
    return response


@pytest.fixture()
def parts():
    settings = make_settings()
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    s3 = S3Service(clients, settings)
    service = UploadService(s3, DocumentService(s3, settings), settings)
    return settings, s3_stub, service


# =========================================================================== #
# File names
# =========================================================================== #
@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        ("INV-004.pdf", "INV-004.pdf"),
        ("Invoice 004 (Acme Ltd).pdf", "Invoice_004_Acme_Ltd.pdf"),
        ("scan.PDF", "scan.pdf"),
        ("a.exe.pdf", "a_exe.pdf"),  # a dot inside the name cannot hide a second extension
        ("factüra.pdf", "fact_ra.pdf"),
        ("  padded name .pdf", "padded_name.pdf"),
        ("x" * 150 + ".pdf", "x" * 100 + ".pdf"),
    ],
)
def test_file_names_are_made_safe_for_an_s3_key(raw, stored):
    assert sanitize_upload_filename(raw) == stored


@pytest.mark.parametrize("raw", ["../a.pdf", "a/b.pdf", "a\\b.pdf", "a\x00.pdf", "a\n.pdf", "a..b.pdf", "", "   ", "x" * 256 + ".pdf"])
def test_file_names_with_paths_control_characters_or_no_name_are_refused(raw):
    with pytest.raises(ValidationFailed):
        sanitize_upload_filename(raw)


@pytest.mark.parametrize("raw", ["invoice.exe", "invoice.pdf.exe", "invoice.docx", "invoice", "invoice.pdf "[:-1] + "x"])
def test_other_file_types_are_refused_by_name(raw):
    with pytest.raises(UnsupportedMediaType):
        sanitize_upload_filename(raw)


@pytest.mark.parametrize("raw", [".pdf", "___.pdf", "---.pdf", "(((.pdf"])
def test_a_name_without_letters_or_digits_is_refused(raw):
    with pytest.raises(ValidationFailed):
        sanitize_upload_filename(raw)


def test_a_non_string_name_is_refused():
    with pytest.raises(ValidationFailed):
        sanitize_upload_filename(None)  # type: ignore[arg-type]


def test_the_category_must_be_an_existing_folder():
    assert validate_upload_category("invoices", {"invoices", "contracts"}) == "invoices"
    for bad in ("Invoices", "invoices/", "../invoices", "new_folder", "", "invoices ", None):
        with pytest.raises(ValidationFailed) as info:
            validate_upload_category(bad, {"invoices", "contracts"})  # type: ignore[arg-type]
        assert info.value.details["allowed_categories"] == ["contracts", "invoices"]


# =========================================================================== #
# File content
# =========================================================================== #
def test_a_complete_pdf_passes():
    validate_pdf_content(make_pdf(), 10_000)


def test_a_pdf_header_must_be_the_first_bytes():
    for junk in (b"\xef\xbb\xbf", b" ", b"\n", b"<html>"):
        with pytest.raises(UnsupportedMediaType):
            validate_pdf_content(junk + make_pdf(), 10_000)


@pytest.mark.parametrize("data", [b"", b"x" * 10])
def test_an_empty_or_tiny_non_pdf_is_refused(data):
    with pytest.raises((ValidationFailed, UnsupportedMediaType)):
        validate_pdf_content(data, 10_000)


def test_a_file_over_the_limit_is_refused_first():
    with pytest.raises(PayloadTooLarge) as info:
        validate_pdf_content(make_pdf(b"x" * 5000), 1000)
    assert info.value.details == {"max_bytes": 1000}


@pytest.mark.parametrize(
    "data",
    [
        b"MZ\x90\x00 this is an executable " + FOOTER,
        b"<html>%PDF-1.4 inside text but not at the start" + b" " * 1100 + FOOTER,
        b"%PDF-9.9\n" + FOOTER,
        b"PK\x03\x04 a zip file renamed to .pdf",
    ],
)
def test_content_that_is_not_a_pdf_is_refused_whatever_the_file_name_says(data):
    with pytest.raises(UnsupportedMediaType):
        validate_pdf_content(data, 10_000)


def test_a_cut_off_pdf_is_refused():
    with pytest.raises(ValidationFailed):
        validate_pdf_content(make_pdf()[:-12], 10_000)  # the end-of-file marker is gone
    with pytest.raises(ValidationFailed):
        validate_pdf_content(HEADER + b"1 0 obj << >> endobj", 10_000)


# What a PDF may contain (scripts, launch actions, attachments...) is tested in tests/test_pdf_validation.py.


# =========================================================================== #
# The upload
# =========================================================================== #
def test_a_new_invoice_is_uploaded_checked_and_confirmed(parts):
    _, s3_stub, service = parts
    data = make_pdf()
    key = f"{PREFIX}invoices/INV-004.pdf"
    s3_stub.add_response("list_objects_v2", EXISTING, {"Bucket": BUCKET, "Prefix": PREFIX, "MaxKeys": 1000})
    s3_stub.add_response("put_object", {"ETag": '"c0ffee"', "ChecksumSHA256": checksum_b64(data)}, put_params(key, data))
    s3_stub.add_response("head_object", head_response(data), {"Bucket": BUCKET, "Key": key, "ChecksumMode": "ENABLED"})

    result = service.upload(category="invoices", filename="INV-004.pdf", data=data)

    assert result.status is ProcessingStatus.UPLOADED
    assert result.document.s3_key == key and result.document.category == "invoices" and result.document.name == "INV-004.pdf"
    assert result.document.document_id == encode_document_id(key)
    assert result.document.size_bytes == len(data)
    assert result.sha256 == hashlib.sha256(data).hexdigest()
    assert "not searchable" in result.message
    s3_stub.assert_no_pending_responses()


def test_the_name_is_made_safe_before_it_becomes_part_of_the_key(parts):
    _, s3_stub, service = parts
    data = make_pdf()
    key = f"{PREFIX}invoices/Invoice_004_Acme_Ltd.pdf"
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_response("put_object", {}, put_params(key, data))
    s3_stub.add_response("head_object", head_response(data))
    assert service.upload(category="invoices", filename="Invoice 004 (Acme Ltd).pdf", data=data).document.s3_key == key


@pytest.mark.parametrize(
    ("category", "filename", "data", "error"),
    [
        ("invoices", "x.exe", make_pdf(), UnsupportedMediaType),
        ("invoices", "x.pdf", b"not a pdf at all", UnsupportedMediaType),
        ("invoices", "x.pdf", b"", ValidationFailed),
        ("invoices", "../x.pdf", make_pdf(), ValidationFailed),
        ("invoices", "x.pdf", pdf_with_javascript(), UnsupportedMediaType),
    ],
)
def test_an_invalid_file_is_refused_before_AWS_is_called_at_all(parts, category, filename, data, error):
    _, s3_stub, service = parts  # no response is queued: any AWS call would fail the test
    with pytest.raises(error):
        service.upload(category=category, filename=filename, data=data)
    s3_stub.assert_no_pending_responses()


def test_a_file_over_the_size_limit_is_refused_before_AWS_is_called():
    settings = make_settings(upload_max_bytes=1024)
    clients = make_clients(settings)
    s3 = S3Service(clients, settings)
    service = UploadService(s3, DocumentService(s3, settings), settings)
    with pytest.raises(PayloadTooLarge):
        service.upload(category="invoices", filename="big.pdf", data=make_pdf(b"x" * 2000))


def test_an_unknown_folder_is_refused_and_nothing_is_written(parts):
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", EXISTING)
    with pytest.raises(ValidationFailed) as info:
        service.upload(category="receipts", filename="r.pdf", data=make_pdf())
    assert info.value.details["allowed_categories"] == sorted(["invoices", "contracts", "payment_reports", "payment_policies"])  # the catalogue; "receipts" is none of them
    s3_stub.assert_no_pending_responses()  # no put_object was queued, so none was made


def test_a_name_that_already_exists_is_refused_and_nothing_is_written(parts):
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", EXISTING)
    with pytest.raises(Conflict) as info:
        service.upload(category="invoices", filename="INV-001.pdf", data=make_pdf())
    assert info.value.details["reason"] == "name_exists"
    s3_stub.assert_no_pending_responses()


def test_the_same_content_under_another_name_is_refused_and_names_the_existing_document(parts):
    _, s3_stub, service = parts
    data = make_pdf()
    same = listing(entry(EXISTING_INVOICE, etag=hashlib.md5(data).hexdigest()), entry(EXISTING_CONTRACT, etag="b" * 32))
    s3_stub.add_response("list_objects_v2", same)
    with pytest.raises(Conflict) as info:
        service.upload(category="contracts", filename="copy-of-invoice.pdf", data=data)
    assert "INV-001.pdf" in info.value.message
    assert info.value.details["reason"] == "same_content"
    assert info.value.details["existing_document_id"] == encode_document_id(EXISTING_INVOICE)
    s3_stub.assert_no_pending_responses()


def test_a_multipart_etag_is_never_mistaken_for_a_match(parts):
    _, s3_stub, service = parts
    data = make_pdf()
    key = f"{PREFIX}invoices/new.pdf"
    s3_stub.add_response("list_objects_v2", listing(entry(EXISTING_INVOICE, etag=hashlib.md5(data).hexdigest() + "-2")))
    s3_stub.add_response("put_object", {}, put_params(key, data))
    s3_stub.add_response("head_object", head_response(data))
    assert service.upload(category="invoices", filename="new.pdf", data=data).status is ProcessingStatus.UPLOADED


def test_a_name_taken_after_the_check_is_still_refused_because_s3_never_overwrites(parts):
    """Two uploads of one name at the same moment: S3 answers the conditional write with 412 and nothing changes."""
    _, s3_stub, service = parts
    data = make_pdf()
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_client_error("put_object", service_error_code="PreconditionFailed", service_message="At least one of the pre-conditions you specified did not hold", http_status_code=412)
    with pytest.raises(Conflict) as info:
        service.upload(category="invoices", filename="INV-004.pdf", data=data)
    assert info.value.details["reason"] == "name_exists"
    s3_stub.assert_no_pending_responses()  # and no head_object was attempted


def test_a_missing_upload_permission_is_reported_with_the_iam_action(parts):
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_client_error("put_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)
    with pytest.raises(AccessDenied) as info:
        service.upload(category="invoices", filename="INV-004.pdf", data=make_pdf())
    assert info.value.details["missing_permission"] == "s3:PutObject"
    assert "PutObject" in info.value.message


def test_an_s3_failure_is_not_reported_as_success(parts):
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_client_error("put_object", service_error_code="InternalError", service_message="We encountered an internal error", http_status_code=500)
    with pytest.raises(AwsServiceUnavailable):
        service.upload(category="invoices", filename="INV-004.pdf", data=make_pdf())


@pytest.mark.parametrize("mismatch", ["size", "checksum"])
def test_success_is_not_reported_when_s3_holds_something_different(parts, mismatch):
    _, s3_stub, service = parts
    data = make_pdf()
    key = f"{PREFIX}invoices/INV-004.pdf"
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_response("put_object", {}, put_params(key, data))
    if mismatch == "size":
        s3_stub.add_response("head_object", head_response(data, size=len(data) - 1))
    else:
        s3_stub.add_response("head_object", head_response(data, checksum=checksum_b64(b"something else")))
    with pytest.raises(AwsServiceUnavailable) as info:
        service.upload(category="invoices", filename="INV-004.pdf", data=data)
    assert info.value.details["reason"] == "verification_failed"


def test_an_object_that_is_not_there_after_the_upload_is_not_reported_as_uploaded(parts):
    _, s3_stub, service = parts
    data = make_pdf()
    key = f"{PREFIX}invoices/INV-004.pdf"
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_response("put_object", {}, put_params(key, data))
    s3_stub.add_client_error("head_object", service_error_code="404", service_message="Not Found", http_status_code=404)
    with pytest.raises(Exception) as info:
        service.upload(category="invoices", filename="INV-004.pdf", data=data)
    assert "not found" in str(info.value).lower()


def test_a_listing_that_may_be_partial_stops_the_upload(parts, monkeypatch):
    _, s3_stub, service = parts
    monkeypatch.setattr(s3_service, "MAX_LISTED_OBJECTS", 1)
    s3_stub.add_response("list_objects_v2", EXISTING)
    with pytest.raises(Conflict):
        service.upload(category="invoices", filename="INV-004.pdf", data=make_pdf())


def test_an_s3_object_without_a_stored_checksum_is_still_confirmed_by_its_size(parts):
    """S3 verified the SHA-256 on receipt; a HEAD that returns no checksum can only be compared by size."""
    _, s3_stub, service = parts
    data = make_pdf()
    key = f"{PREFIX}invoices/INV-004.pdf"
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_response("put_object", {}, put_params(key, data))
    s3_stub.add_response("head_object", head_response(data, checksum=None))
    assert service.upload(category="invoices", filename="INV-004.pdf", data=data).status is ProcessingStatus.UPLOADED


def test_options_list_the_existing_folders_types_and_limit(parts):
    settings, s3_stub, service = parts
    loose = f"{PREFIX}loose.pdf"
    s3_stub.add_response("list_objects_v2", listing(entry(EXISTING_INVOICE), entry(EXISTING_CONTRACT), entry(loose)))
    options = service.options()
    assert options.categories == ["invoices", "contracts", "payment_reports", "payment_policies"]  # the catalogue; a PDF at the prefix root is not a folder
    assert options.accepted_extensions == [".pdf"] and options.accepted_content_types == ["application/pdf"]
    assert options.max_bytes == settings.upload_max_bytes


# =========================================================================== #
# HTTP
# =========================================================================== #
@pytest.fixture()
def api(parts):
    settings, s3_stub, service = parts
    return app_with({provide_upload_service: service, provide_settings: settings}), s3_stub


def post(client, data, *, category="invoices", filename="INV-004.pdf", content_type="application/pdf"):
    return client.post("/api/documents/upload", params={"category": category, "filename": filename}, content=data, headers={"Content-Type": content_type})


def test_the_upload_endpoint_returns_201_with_the_confirmed_document(api):
    client, s3_stub = api
    data = make_pdf()
    key = f"{PREFIX}invoices/INV-004.pdf"
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_response("put_object", {}, put_params(key, data))
    s3_stub.add_response("head_object", head_response(data))
    response = post(client, data)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "UPLOADED"
    assert body["document"]["s3_key"] == key and body["document"]["document_id"] == encode_document_id(key)
    assert body["sha256"] == hashlib.sha256(data).hexdigest()


def test_the_upload_endpoint_refuses_other_content_types(api):
    client, _ = api
    response = post(client, make_pdf(), content_type="text/plain")
    assert response.status_code == 415 and response.json()["error"]["code"] == "unsupported_media_type"


def test_the_upload_endpoint_refuses_an_oversized_body_without_reading_it_into_AWS_calls():
    settings = make_settings(upload_max_bytes=1024)
    clients = make_clients(settings)
    s3 = S3Service(clients, settings)
    service = UploadService(s3, DocumentService(s3, settings), settings)
    client = app_with({provide_upload_service: service, provide_settings: settings})
    response = post(client, make_pdf(b"x" * 5000))
    assert response.status_code == 413 and response.json()["error"]["code"] == "payload_too_large"
    assert response.json()["error"]["details"] == {"max_bytes": 1024}


def test_the_upload_endpoint_refuses_an_empty_body(api):
    client, _ = api
    response = client.post("/api/documents/upload", params={"category": "invoices", "filename": "a.pdf"}, content=b"", headers={"Content-Type": "application/pdf"})
    assert response.status_code == 400


def test_the_upload_endpoint_needs_a_folder_and_a_file_name(api):
    client, _ = api
    assert client.post("/api/documents/upload", content=make_pdf(), headers={"Content-Type": "application/pdf"}).status_code == 422  # the project's answer to a missing parameter
    assert client.post("/api/documents/upload", params={"category": "invoices"}, content=make_pdf(), headers={"Content-Type": "application/pdf"}).status_code == 422


def test_a_duplicate_is_a_409_with_the_standard_error_envelope(api):
    client, s3_stub = api
    s3_stub.add_response("list_objects_v2", EXISTING)
    response = post(client, make_pdf(), filename="INV-001.pdf")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict" and response.json()["error"]["details"]["reason"] == "name_exists"


def test_the_options_route_is_not_mistaken_for_a_document_id(api):
    client, s3_stub = api
    s3_stub.add_response("list_objects_v2", EXISTING)
    response = client.get("/api/documents/upload/options")
    assert response.status_code == 200
    assert response.json()["categories"] == ["invoices", "contracts", "payment_reports", "payment_policies"]


def test_get_on_the_upload_route_is_not_an_upload(api):
    client, _ = api
    assert client.get("/api/documents/upload").status_code in (400, 404, 405)  # "upload" is read as a document id, never as an upload
