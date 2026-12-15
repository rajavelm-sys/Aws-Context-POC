"""Reading the printed lines of a stored PDF (no AWS): the isolated extractor and S3Service.get_pdf_bytes."""
from __future__ import annotations

import io

import pytest
from botocore.response import StreamingBody

from app.aws.s3_service import S3Service
from app.utils import pdf_text
from app.utils.exceptions import NotFound, ValidationFailed
from tests.helpers import BUCKET, PREFIX, make_clients, make_settings, stub
from tests.pdf_factory import pdf

TWO_LINES = b"BT /F1 12 Tf 20 150 Td (Payment Status Pending approval) Tj 0 -20 Td (This is a fictional invoice) Tj ET"


def test_the_lines_of_a_pdf_are_read_in_a_separate_process():
    lines = pdf_text.extract_lines_isolated(pdf(text=TWO_LINES))
    assert lines == ["Payment Status Pending approval", "This is a fictional invoice"]


def test_the_in_process_reader_gives_the_same_lines():
    assert pdf_text.text_lines(pdf(text=TWO_LINES)) == {"status": "ok", "lines": ["Payment Status Pending approval", "This is a fictional invoice"]}


@pytest.mark.parametrize("data", [b"", b"not a pdf", b"%PDF-1.4 broken"])
def test_anything_that_is_not_a_readable_pdf_gives_no_lines(data):
    assert pdf_text.extract_lines_isolated(data) is None


def test_the_extractor_gets_no_aws_variables(monkeypatch):
    seen = {}

    def fake_run(args, **kwargs):
        seen.update(kwargs)

        class Done:
            returncode = 0
            stdout = b'{"status": "ok", "lines": ["a"]}'

        return Done()

    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "SECRET")
    monkeypatch.setattr(pdf_text.subprocess, "run", fake_run)
    assert pdf_text.extract_lines_isolated(b"%PDF-") == ["a"]
    assert not any(k.startswith("AWS") for k in seen["env"]) and seen["timeout"] == pdf_text.EXTRACTION_TIMEOUT_SECONDS


@pytest.mark.parametrize("stdout,code", [(b"garbage", 0), (b'{"status": "unreadable"}', 0), (b'{"status": "ok", "lines": "x"}', 0), (b'{"status": "ok", "lines": []}', 1)])
def test_bad_output_from_the_extractor_gives_no_lines(monkeypatch, stdout, code):
    class Done:
        returncode = code

    Done.stdout = stdout
    monkeypatch.setattr(pdf_text.subprocess, "run", lambda *a, **k: Done())
    assert pdf_text.extract_lines_isolated(b"%PDF-") is None


def test_a_timeout_gives_no_lines(monkeypatch):
    def slow(*a, **k):
        raise pdf_text.subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(pdf_text.subprocess, "run", slow)
    assert pdf_text.extract_lines_isolated(b"%PDF-") is None


# ---- S3Service.get_pdf_bytes ---------------------------------------------------- #
KEY = f"{PREFIX}invoices/T.pdf"


def _service():
    settings = make_settings()
    clients = make_clients(settings)
    return S3Service(clients, settings), stub(clients.s3)


def _body(data: bytes) -> dict:
    return {"Body": StreamingBody(io.BytesIO(data), len(data)), "ContentLength": len(data)}


def test_a_stored_pdf_is_read_with_get_object():
    s3, s3_stub = _service()
    s3_stub.add_response("get_object", _body(b"%PDF-1.4 data"), {"Bucket": BUCKET, "Key": KEY})
    assert s3.get_pdf_bytes(KEY, 1000) == b"%PDF-1.4 data"
    s3_stub.assert_no_pending_responses()


def test_a_pdf_over_the_limit_is_not_returned():
    s3, s3_stub = _service()
    s3_stub.add_response("get_object", _body(b"x" * 50), {"Bucket": BUCKET, "Key": KEY})
    assert s3.get_pdf_bytes(KEY, 10) is None


def test_a_missing_pdf_is_not_found():
    s3, s3_stub = _service()
    s3_stub.add_client_error("get_object", service_error_code="NoSuchKey", http_status_code=404)
    with pytest.raises(NotFound):
        s3.get_pdf_bytes(KEY, 1000)


@pytest.mark.parametrize("key", ["other-prefix/x.pdf", f"{PREFIX}../secret.pdf", f"{PREFIX}invoices/x.txt"])
def test_a_key_outside_the_prefix_is_refused_before_aws_is_called(key):
    s3, s3_stub = _service()
    with pytest.raises(ValidationFailed):
        s3.get_pdf_bytes(key, 1000)
    s3_stub.assert_no_pending_responses()


def test_reading_lines_in_process_does_not_change_the_pypdf_logger_the_upload_check_relies_on():
    import logging

    before = logging.getLogger("pypdf").level
    pdf_text.text_lines(pdf(text=TWO_LINES))
    assert logging.getLogger("pypdf").level == before
