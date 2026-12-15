"""The extracted-document download: the one place the backend fetches a URL that AWS hands it."""

import io
import json
import urllib.error
import urllib.request

import pytest

from app.aws.bedrock_service import (
    MAX_EXTRACTED_BYTES, BedrockService, _RefuseRedirects, download_json, is_amazonaws_https,
)
from app.utils.exceptions import AccessDenied, AwsServiceUnavailable
from tests.helpers import BUCKET, DS_ID, KB_ID, PREFIX, make_clients, make_settings, stub

GOOD = "https://fmkb-ing-extracted-text-prod-us-east-1.s3.amazonaws.com/path/doc.json?X-Amz-Signature=abc"


@pytest.mark.parametrize(
    "url",
    [
        GOOD,
        "https://s3.amazonaws.com/bucket/key",
        "https://amazonaws.com/x",
        "HTTPS://Bucket.S3.AmazonAWS.com/x",
    ],
)
def test_https_amazonaws_urls_are_accepted(url):
    assert is_amazonaws_https(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "http://bucket.s3.amazonaws.com/x",  # not https
        "https://evil.example.com/x",
        "https://amazonaws.com.evil.com/x",  # the real host is evil.com
        "https://evil-amazonaws.com/x",  # a different domain that merely ends in the same letters
        "https://amazonaws.com@evil.com/x",  # user-info trick: the host is evil.com
        "https://evil.com/amazonaws.com",
        "https://127.0.0.1/x",
        "file:///etc/passwd",
        "ftp://bucket.s3.amazonaws.com/x",
        "//bucket.s3.amazonaws.com/x",
        "",
    ],
)
def test_other_urls_are_refused(url):
    assert is_amazonaws_https(url) is False
    with pytest.raises(AwsServiceUnavailable):
        download_json(url)  # refused before any network call (the unit-test guard would fail the test otherwise)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def patch_open(monkeypatch, body=None, error=None):
    opened = []

    def fake_open(self, request, timeout=None):
        opened.append((request.full_url, timeout))
        if error:
            raise error
        return FakeResponse(body)

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)
    return opened


def test_a_json_document_is_downloaded_with_a_timeout(monkeypatch):
    opened = patch_open(monkeypatch, json.dumps({"ok": True}).encode())
    assert download_json(GOOD) == {"ok": True}
    assert opened == [(GOOD, 20)]


@pytest.mark.parametrize("error", [urllib.error.URLError("boom"), TimeoutError("slow"), ConnectionResetError("reset")])
def test_network_failures_become_a_502_without_leaking_the_url(monkeypatch, error):
    patch_open(monkeypatch, error=error)
    with pytest.raises(AwsServiceUnavailable) as info:
        download_json(GOOD)
    assert "X-Amz-Signature" not in info.value.message and "amazonaws" not in info.value.message


def test_a_redirect_is_refused_rather_than_followed():
    handler = _RefuseRedirects()
    request = urllib.request.Request(GOOD)
    assert handler.redirect_request(request, None, 302, "Found", {}, "https://evil.example.com/") is None


def test_an_oversized_download_is_refused(monkeypatch):
    patch_open(monkeypatch, b"x" * (MAX_EXTRACTED_BYTES + 5))
    with pytest.raises(AwsServiceUnavailable) as info:
        download_json(GOOD)
    assert "larger than" in info.value.message


def test_invalid_json_is_refused(monkeypatch):
    patch_open(monkeypatch, b"<html>not json</html>")
    with pytest.raises(AwsServiceUnavailable) as info:
        download_json(GOOD)
    assert "not valid JSON" in info.value.message


# --------------------------------------------------------------------------- GetDocumentContent
def make_service(fetch):
    settings = make_settings()
    clients = make_clients(settings)
    return BedrockService(clients, settings, fetch_json=fetch), stub(clients.bedrock_agent_runtime)


def test_get_extracted_document_requests_the_extracted_format_for_the_exact_object():
    seen = []
    service, runtime_stub = make_service(lambda url: seen.append(url) or {"nonPlainTextDocumentContent": []})
    runtime_stub.add_response(
        "get_document_content",
        {"mimeType": "application/json", "presignedUrl": GOOD},
        {"knowledgeBaseId": KB_ID, "dataSourceId": DS_ID, "documentId": f"s3://{BUCKET}/{PREFIX}invoices/A.pdf", "outputFormat": "EXTRACTED"},
    )
    assert service.get_extracted_document(f"{PREFIX}invoices/A.pdf") == {"nonPlainTextDocumentContent": []}
    assert seen == [GOOD]


def test_a_non_object_document_is_refused():
    service, runtime_stub = make_service(lambda url: ["not", "an", "object"])
    runtime_stub.add_response("get_document_content", {"mimeType": "application/json", "presignedUrl": GOOD})
    with pytest.raises(AwsServiceUnavailable):
        service.get_extracted_document(f"{PREFIX}invoices/A.pdf")


def test_get_document_content_errors_name_the_operation_and_permission():
    service, runtime_stub = make_service(lambda url: {})
    runtime_stub.add_client_error(
        "get_document_content", service_error_code="AccessDeniedException",
        service_message="User is not authorized to perform: bedrock:GetDocumentContent on resource: *", http_status_code=403,
    )
    with pytest.raises(AccessDenied) as info:
        service.get_extracted_document(f"{PREFIX}invoices/A.pdf")
    assert info.value.details["missing_permission"] == "bedrock:GetDocumentContent"
