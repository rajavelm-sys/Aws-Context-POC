"""S3 document listing, document metadata and PDF preview URL generation (all stubbed, no AWS)."""

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from app.aws.s3_service import MAX_LISTED_OBJECTS, S3Service
from app.dependencies import provide_document_service
from app.services.document_service import DocumentService
from app.utils.exceptions import NotFound, ValidationFailed
from app.utils.validators import encode_document_id
from tests.helpers import BUCKET, MODIFIED, PREFIX, app_with, make_clients, make_settings, s3_list_response, stub

INVOICE = f"{PREFIX}invoices/INV-A.pdf"
CONTRACT = f"{PREFIX}contracts/CNT-A.pdf"
POLICY = f"{PREFIX}payment_policies/POL-A.pdf"
ROOT_PDF = f"{PREFIX}loose.pdf"


@pytest.fixture()
def parts():
    settings = make_settings()
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    service = DocumentService(S3Service(clients, settings), settings)
    return settings, clients, s3_stub, service


# ------------------------------------------------------------------ listing
def test_listing_returns_only_pdfs_with_category_and_metadata(parts):
    _, _, s3_stub, service = parts
    keys = [PREFIX, f"{PREFIX}invoices/", INVOICE, f"{PREFIX}invoices/notes.txt", CONTRACT, ROOT_PDF, f"{PREFIX}reports/SCAN.PDF"]
    s3_stub.add_response(
        "list_objects_v2",
        s3_list_response(keys, sizes={INVOICE: 2999}),
        {"Bucket": BUCKET, "Prefix": PREFIX, "MaxKeys": 1000},
    )

    result = service.list_documents()

    assert result.total == 4 and result.truncated is False and result.prefix == PREFIX
    assert [(d.category, d.name) for d in result.documents] == [
        ("contracts", "CNT-A.pdf"),
        ("invoices", "INV-A.pdf"),
        ("reports", "SCAN.PDF"),  # upper-case extension is still a PDF
        ("uncategorized", "loose.pdf"),  # PDF directly under the prefix
    ]
    invoice = next(d for d in result.documents if d.name == "INV-A.pdf")
    assert invoice.size_bytes == 2999
    assert invoice.last_modified == MODIFIED
    assert invoice.file_type == "pdf"
    assert invoice.s3_key == INVOICE
    assert invoice.document_id == encode_document_id(INVOICE)
    s3_stub.assert_no_pending_responses()


def test_listing_follows_pagination(parts):
    _, _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", s3_list_response([INVOICE], token="more"))
    s3_stub.add_response("list_objects_v2", s3_list_response([CONTRACT]))
    assert {d.name for d in service.list_documents().documents} == {"INV-A.pdf", "CNT-A.pdf"}
    s3_stub.assert_no_pending_responses()


def test_an_empty_prefix_gives_an_empty_list(parts):
    _, _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", {"Name": BUCKET, "KeyCount": 0, "MaxKeys": 1000, "IsTruncated": False})
    result = service.list_documents()
    assert result.documents == [] and result.total == 0


def test_the_listing_reports_truncation_instead_of_silently_cutting(parts, monkeypatch):
    _, _, s3_stub, service = parts
    monkeypatch.setattr("app.aws.s3_service.MAX_LISTED_OBJECTS", 2)
    s3_stub.add_response("list_objects_v2", s3_list_response([INVOICE, CONTRACT, POLICY]))
    result = service.list_documents()
    assert result.truncated is True and result.total == 2
    assert MAX_LISTED_OBJECTS == 5000


def test_listing_translates_access_denied(parts):
    _, _, s3_stub, service = parts
    s3_stub.add_client_error("list_objects_v2", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)
    from app.utils.exceptions import AccessDenied

    with pytest.raises(AccessDenied) as info:
        service.list_documents()
    assert info.value.details["operation"] == "ListObjectsV2"


# ------------------------------------------------------------------ metadata
def test_document_metadata_comes_from_head_object(parts):
    _, _, s3_stub, service = parts
    s3_stub.add_response(
        "head_object",
        {"ContentLength": 3007, "LastModified": MODIFIED, "ContentType": "application/pdf"},
        {"Bucket": BUCKET, "Key": CONTRACT},
    )
    metadata = service.get_document(encode_document_id(CONTRACT))
    assert (metadata.name, metadata.category, metadata.size_bytes, metadata.last_modified) == ("CNT-A.pdf", "contracts", 3007, MODIFIED)
    assert metadata.s3_key == CONTRACT


def test_a_missing_document_is_a_clean_404(parts):
    _, _, s3_stub, service = parts
    s3_stub.add_client_error("head_object", service_error_code="404", service_message="Not Found", http_status_code=404)
    with pytest.raises(NotFound) as info:
        service.get_document(encode_document_id(INVOICE))
    assert info.value.message == "Document not found."


@pytest.mark.parametrize(
    "document_id",
    [
        encode_document_id("other-prefix/invoices/INV-A.pdf"),  # outside the configured prefix
        encode_document_id(f"{PREFIX}../secret.pdf"),  # traversal
        encode_document_id(f"{PREFIX}invoices/notes.txt"),  # not a PDF
        "!!!not-an-id!!!",
        "",
    ],
)
def test_bad_document_ids_are_rejected_before_any_aws_call(parts, document_id):
    _, _, s3_stub, service = parts  # no response is queued: any AWS call would fail the test
    with pytest.raises(ValidationFailed):
        service.get_document(document_id)
    with pytest.raises(ValidationFailed):
        service.preview(document_id)
    s3_stub.assert_no_pending_responses()


# ------------------------------------------------------------------ preview
def test_preview_returns_a_short_lived_sigv4_url_for_the_exact_object(parts):
    _, _, s3_stub, service = parts
    s3_stub.add_response("head_object", {"ContentLength": 10, "LastModified": MODIFIED}, {"Bucket": BUCKET, "Key": INVOICE})

    before = datetime.now(timezone.utc)
    preview = service.preview(encode_document_id(INVOICE))

    url = urlparse(preview.url)
    query = parse_qs(url.query)
    assert url.scheme == "https"
    assert url.hostname == f"{BUCKET}.s3.amazonaws.com"
    assert url.path == f"/{INVOICE}"
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]  # SigV4
    assert query["X-Amz-Expires"] == ["300"]
    assert query["response-content-type"] == ["application/pdf"]
    assert query["response-content-disposition"] == ["inline"]
    assert "X-Amz-Signature" in query
    assert preview.expires_in_seconds == 300
    assert before + timedelta(seconds=299) <= preview.expires_at <= before + timedelta(seconds=302)
    assert preview.document_id == encode_document_id(INVOICE)


def test_preview_never_contains_credentials(parts):
    _, _, s3_stub, service = parts
    s3_stub.add_response("head_object", {"ContentLength": 10, "LastModified": MODIFIED})
    text = service.preview(encode_document_id(INVOICE)).model_dump_json()
    assert "fake-secret-for-offline-tests" not in text  # the secret key is never part of a signed URL
    assert "AKIAFAKEFAKEFAKEFAKE" in text  # the access key id is (it names the signer), which is normal for SigV4


def test_preview_of_a_missing_document_is_a_404_and_no_url_is_made(parts):
    _, _, s3_stub, service = parts
    s3_stub.add_client_error("head_object", service_error_code="404", service_message="Not Found", http_status_code=404)
    with pytest.raises(NotFound):
        service.preview(encode_document_id(INVOICE))


def test_the_expiry_follows_the_configuration():
    settings = make_settings(preview_url_expiry_seconds=120)
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    s3_stub.add_response("head_object", {"ContentLength": 1, "LastModified": MODIFIED})
    preview = DocumentService(S3Service(clients, settings), settings).preview(encode_document_id(INVOICE))
    assert preview.expires_in_seconds == 120
    assert parse_qs(urlparse(preview.url).query)["X-Amz-Expires"] == ["120"]


def test_the_s3_service_itself_refuses_keys_outside_the_prefix(parts):
    """Defense in depth: even a caller that skips the id check cannot reach another prefix."""
    settings, clients, _, _ = parts
    s3 = S3Service(clients, settings)
    for key in ("other/a.pdf", f"{PREFIX}../a.pdf", f"{PREFIX}a.txt"):
        with pytest.raises(ValidationFailed):
            s3.head(key)
        with pytest.raises(ValidationFailed):
            s3.presign_get(key)


# ------------------------------------------------------------------ HTTP
def test_the_documents_endpoints_work_end_to_end(parts):
    settings, clients, s3_stub, service = parts
    client = app_with({provide_document_service: service})

    s3_stub.add_response("list_objects_v2", s3_list_response([INVOICE, CONTRACT]))
    listing = client.get("/api/documents")
    assert listing.status_code == 200
    body = listing.json()
    assert [d["name"] for d in body["documents"]] == ["CNT-A.pdf", "INV-A.pdf"]
    document_id = body["documents"][1]["document_id"]

    s3_stub.add_response("head_object", {"ContentLength": 55, "LastModified": MODIFIED})
    detail = client.get(f"/api/documents/{document_id}")
    assert detail.status_code == 200 and detail.json()["size_bytes"] == 55

    s3_stub.add_response("head_object", {"ContentLength": 55, "LastModified": MODIFIED})
    preview = client.get(f"/api/documents/{document_id}/preview")
    assert preview.status_code == 200
    assert preview.headers["cache-control"] == "no-store"  # the URL is a bearer credential
    assert preview.json()["url"].startswith(f"https://{BUCKET}.s3.amazonaws.com/")


def test_http_errors_use_the_error_envelope(parts):
    _, _, s3_stub, service = parts
    client = app_with({provide_document_service: service})

    bad = client.get("/api/documents/not-a-valid-id!!")
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "validation_error"

    outside = client.get(f"/api/documents/{encode_document_id('other-prefix/a.pdf')}/preview")
    assert outside.status_code == 400

    s3_stub.add_client_error("head_object", service_error_code="404", service_message="Not Found", http_status_code=404)
    missing = client.get(f"/api/documents/{encode_document_id(INVOICE)}")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"

    s3_stub.add_client_error("list_objects_v2", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)
    denied = client.get("/api/documents")
    assert denied.status_code == 403
    assert denied.json()["error"]["details"]["operation"] == "ListObjectsV2"
