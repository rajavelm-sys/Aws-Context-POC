"""Structural validation of uploaded PDFs: what is accepted, what is refused, and that it fails closed.

The PDFs are built by ``tests/pdf_factory.py`` with correct cross-reference tables, so they are read the way a real
invoice is. The first group runs the check in this process; the last group runs the real isolated runner.
"""

import hashlib
import re
import sys

import pytest

from app.aws.s3_service import S3Service
from app.dependencies import provide_settings, provide_upload_service
from app.schemas.upload import ProcessingStatus
from app.services.document_service import DocumentService
from app.services.upload_service import UploadService
from app.utils import pdf_inspector, validators
from app.utils.exceptions import AwsServiceUnavailable, Conflict, PayloadTooLarge, UnsupportedMediaType, ValidationFailed
from app.utils.validators import validate_pdf_content
from tests import pdf_factory as pf
from tests.helpers import BUCKET, PREFIX, app_with, make_clients, make_settings, stub
from tests.test_upload import EXISTING, EXISTING_INVOICE, checksum_b64, entry, head_response, listing, put_params

LIMIT = 10 * 1024 * 1024
OLD_RAW_SEARCH = re.compile(rb"/(JavaScript|JS|Launch|EmbeddedFiles?|RichMedia|XFA)(?![A-Za-z0-9])")  # what the validator used to do


def refused(data: bytes, error=UnsupportedMediaType):
    with pytest.raises(error) as info:
        validate_pdf_content(data, LIMIT)
    return info.value


# =========================================================================== #
# 1. Valid PDFs are accepted
# =========================================================================== #
@pytest.mark.parametrize(
    "make",
    [
        pf.valid_pdf,
        lambda: pf.valid_pdf(padding=200_000),
        pf.pdf_with_object_stream,  # PDF 1.5: compressed object stream and cross-reference stream
        lambda: pf.with_a_harmless_update(pf.valid_pdf()),  # saved again: an update whose cross-reference section starts at object 4
    ],
    ids=["plain", "with a large stream", "compressed object stream", "after a harmless update"],
)
def test_a_valid_pdf_is_accepted(make):
    validate_pdf_content(make(), LIMIT)


# =========================================================================== #
# 2-6. Scripts, launch actions, attachments, RichMedia and XFA are refused
# =========================================================================== #
@pytest.mark.parametrize(
    "make",
    [
        pf.pdf_with_javascript,
        pf.pdf_with_hex_escaped_javascript,  # /J#61vaScript: the raw bytes do not contain "/JavaScript"
        pf.pdf_with_javascript_in_a_link,
        pf.pdf_with_javascript_name_tree,
        lambda: pf.pdf_with_object_stream(b"/OpenAction << /S /JavaScript /JS (1) >>"),  # inside a compressed object stream
    ],
    ids=["open action", "hex-escaped name", "link annotation", "document name tree", "compressed object stream"],
)
def test_javascript_is_refused(make):
    error = refused(make())
    assert "JavaScript" in error.details["findings"] and "JavaScript" in error.message


def test_a_launch_action_is_refused():
    error = refused(pf.pdf_with_launch_action())
    assert list(error.details["findings"]) == ["Launch action"] and "launch action" in error.message


@pytest.mark.parametrize(
    "make",
    [
        pf.pdf_with_embedded_file,
        pf.pdf_with_file_attachment_annotation,
        lambda: pf.with_attachment_added_by_an_update(pf.valid_pdf()),  # a signing tool appends the attachment as an update
        lambda: pf.pdf_with_object_stream(b"/Names << /EmbeddedFiles << /Names [(a.txt) 9 0 R] >> >>"),
    ],
    ids=["name tree", "attachment annotation", "added by an incremental update", "compressed object stream"],
)
def test_embedded_files_and_attachments_are_refused(make):
    error = refused(make())
    assert "embedded file" in error.details["findings"]
    assert "embedded file" in error.message and "without attachments" in error.message


def test_the_name_of_an_embedded_file_is_shown_so_the_user_can_see_what_it_is():
    """The case that prompted this: a PDF with a "Content Credentials" manifest appended to it by a signing tool."""
    error = refused(pf.with_attachment_added_by_an_update(pf.valid_pdf(), name=b"Content Credentials"))
    assert error.details["findings"]["embedded file"] == ["Content Credentials"]
    assert "Content Credentials" in error.message


def test_the_original_revision_of_that_pdf_is_accepted_and_only_the_added_update_is_refused():
    base = pf.valid_pdf()
    validate_pdf_content(base, LIMIT)
    refused(pf.with_attachment_added_by_an_update(base))
    assert pf.with_attachment_added_by_an_update(base).startswith(base)  # the update is appended; nothing else changed


def test_richmedia_is_refused():
    assert list(refused(pf.pdf_with_richmedia()).details["findings"]) == ["RichMedia"]


def test_an_xfa_form_is_refused():
    assert list(refused(pf.pdf_with_xfa()).details["findings"]) == ["XFA form"]


# =========================================================================== #
# 7. Harmless text that looks like a marker is accepted (the false positive)
# =========================================================================== #
def test_a_pdf_that_only_contains_the_words_is_accepted():
    data = pf.pdf_with_harmless_matching_text()
    assert OLD_RAW_SEARCH.search(data), "the test data must contain what the old raw search matched"
    validate_pdf_content(data, LIMIT)


def test_the_old_raw_search_was_wrong_in_both_directions():
    """It refused the harmless PDF above, and it did not see these three: they are real scripts and attachments."""
    for hidden in (
        pf.pdf_with_hex_escaped_javascript(),
        pf.pdf_with_object_stream(b"/OpenAction << /S /JavaScript /JS (1) >>"),
        pf.pdf_with_object_stream(b"/Names << /EmbeddedFiles << /Names [(a.txt) 9 0 R] >> >>"),
    ):
        assert not OLD_RAW_SEARCH.search(hidden)
        refused(hidden)


# =========================================================================== #
# 8-10. Incomplete, wrong header, oversized
# =========================================================================== #
def test_a_pdf_without_its_end_marker_is_refused():
    refused(pf.valid_pdf()[:-12], ValidationFailed)


def test_a_pdf_cut_off_in_the_middle_is_refused_even_with_an_end_marker_added():
    data = pf.valid_pdf()
    refused(data[: len(data) // 2] + b"\nstartxref\n0\n%%EOF\n", ValidationFailed)


def test_a_pdf_whose_cross_reference_table_is_wrong_is_refused():
    data = pf.valid_pdf()
    broken = re.sub(rb"startxref\n\d+", b"startxref\n99999", data)
    assert broken != data
    assert refused(broken, ValidationFailed).details == {"reason": "pdf_inspection_failed"}


@pytest.mark.parametrize(
    "data",
    [b"%PDF-9.9\n" + pf.valid_pdf()[9:], b"\xef\xbb\xbf" + pf.valid_pdf(), b"<html>" + pf.valid_pdf(), b"PK\x03\x04 not a pdf", b""],
    ids=["unknown version", "byte order mark before the header", "text before the header", "a zip file", "empty"],
)
def test_a_wrong_header_is_refused(data):
    with pytest.raises((UnsupportedMediaType, ValidationFailed)):
        validate_pdf_content(data, LIMIT)


def test_an_oversized_pdf_is_refused_before_anything_is_read(monkeypatch):
    def must_not_run(_data):
        raise AssertionError("the PDF was inspected although it is over the limit")

    monkeypatch.setattr(validators, "_run_inspection", must_not_run)
    error = refused(pf.valid_pdf(padding=LIMIT + 1), PayloadTooLarge)
    assert error.details == {"max_bytes": LIMIT}  # the same maximum as before
    with pytest.raises(PayloadTooLarge):
        validate_pdf_content(pf.valid_pdf(padding=5000), 1000)

# =========================================================================== #
# Fail closed: whatever cannot be inspected completely is refused
# =========================================================================== #
def encrypted_pdf() -> bytes:
    return pf.pdf(trailer_extra=b"/Encrypt << /Filter /Standard /V 1 /R 2 /O (aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa) /U (bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb) /P -4 >>")


@pytest.mark.parametrize(
    "data",
    [
        encrypted_pdf(),
        b"%PDF-1.4\n" + b"garbage " * 300 + b"\nstartxref\n0\n%%EOF\n",
        pf.pdf(catalog_extra=b"/X " + b"[" * 3000 + b"]" * 3000),  # nesting that exhausts the parser
        pf.pdf(catalog_extra=b"/OpenAction << /S /JavaScript /JS (1"),  # an action that never ends: pypdf would drop the entry
    ],
    ids=["encrypted", "no objects", "nested too deeply", "unterminated action"],
)
def test_a_pdf_that_cannot_be_inspected_completely_is_refused(data):
    error = refused(data, ValidationFailed)
    assert error.details == {"reason": "pdf_inspection_failed"} and "not uploaded" in error.message


def test_a_pdf_with_too_many_objects_is_refused(monkeypatch):
    monkeypatch.setattr(pdf_inspector, "MAX_OBJECTS", 3)
    refused(pf.valid_pdf(), ValidationFailed)


def test_a_pdf_nested_deeper_than_the_inspection_depth_is_refused(monkeypatch):
    monkeypatch.setattr(pdf_inspector, "MAX_DEPTH", 3)
    refused(pf.pdf(catalog_extra=b"/X [[[[[[1]]]]]]"), ValidationFailed)


def test_an_inspector_that_crashes_does_not_let_the_file_through(monkeypatch):
    def boom(_data):
        raise RuntimeError("parser bug")

    monkeypatch.setattr(validators, "_run_inspection", boom)
    refused(pf.valid_pdf(), ValidationFailed)


@pytest.mark.parametrize("answer", [{}, {"status": "maybe"}, {"status": "rejected", "findings": None}])
def test_an_unexpected_answer_from_the_inspector_is_not_taken_as_ok(monkeypatch, answer):
    monkeypatch.setattr(validators, "_run_inspection", lambda _data: answer)
    with pytest.raises((UnsupportedMediaType, ValidationFailed)):
        validate_pdf_content(pf.valid_pdf(), LIMIT)


def test_a_warning_pypdf_logs_while_reading_makes_the_file_unreadable(monkeypatch):
    import logging

    import pypdf  # the inspector imports pypdf when it runs, so patching pypdf itself is enough

    original = pypdf.PdfReader

    class Noisy(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            logging.getLogger("pypdf").warning("Something was ignored while reading")

    monkeypatch.setattr(pypdf, "PdfReader", Noisy)
    result = pdf_inspector.inspect(pf.valid_pdf())
    assert result["status"] == "unreadable" and "Something was ignored" in result["detail"]


def test_a_rejection_is_reported_even_when_pypdf_also_warned(monkeypatch):
    import logging

    import pypdf

    original = pypdf.PdfReader

    class Noisy(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            logging.getLogger("pypdf").warning("Something was ignored while reading")

    monkeypatch.setattr(pypdf, "PdfReader", Noisy)
    assert pdf_inspector.inspect(pf.pdf_with_javascript())["status"] == "rejected"


def test_the_inspector_does_not_leave_its_log_handler_behind():
    import logging

    before = list(logging.getLogger("pypdf").handlers)
    pdf_inspector.inspect(pf.valid_pdf())
    pdf_inspector.inspect(b"not a pdf")
    assert logging.getLogger("pypdf").handlers == before


# =========================================================================== #
# The isolated runner: a separate process with a time limit and no AWS variables
# =========================================================================== #
@pytest.fixture()
def isolated(monkeypatch):
    monkeypatch.setattr(validators, "_run_inspection", validators._inspect_isolated)


def fake_inspector(tmp_path, body: str):
    script = tmp_path / "fake_inspector.py"
    script.write_text(body, encoding="utf-8")
    return script


def test_the_real_runner_accepts_a_valid_pdf_and_refuses_a_bad_one(isolated):
    validate_pdf_content(pf.valid_pdf(), LIMIT)
    error = refused(pf.with_attachment_added_by_an_update(pf.valid_pdf()))
    assert error.details["findings"] == {"embedded file": ["Content Credentials"]}
    assert refused(pf.pdf_with_hex_escaped_javascript()).details["findings"] == {"JavaScript": []}


def test_the_real_runner_gives_the_same_answer_as_the_in_process_check(isolated):
    for make in (pf.valid_pdf, pf.pdf_with_launch_action, pf.pdf_with_xfa, encrypted_pdf, pf.pdf_with_harmless_matching_text):
        assert validators._inspect_isolated(make()) == pdf_inspector.inspect(make())


def test_a_check_that_takes_too_long_is_stopped_and_the_file_is_refused(isolated, monkeypatch, tmp_path):
    import time

    monkeypatch.setattr(validators, "_INSPECTOR_SCRIPT", fake_inspector(tmp_path, "import time\ntime.sleep(60)\n"))
    monkeypatch.setattr(validators, "PDF_INSPECTION_TIMEOUT_SECONDS", 1)
    started = time.monotonic()
    refused(pf.valid_pdf(), ValidationFailed)
    assert time.monotonic() - started < 20, "the checking process was not stopped at the time limit"


@pytest.mark.parametrize(
    "body",
    [
        "import sys\nsys.exit(3)\n",  # crashes
        "print('this is not json')\n",  # garbage output
        "import sys\nprint('{\"status\": \"ok\"}')\nsys.exit(1)\n",  # says ok but did not finish normally
        "print('{\"status\": \"unexpected\"}')\n",
        "print('[1, 2]')\n",
        "raise MemoryError()\n",
    ],
    ids=["crash", "garbage", "ok but failed", "unknown status", "not an object", "out of memory"],
)
def test_any_failure_of_the_runner_refuses_the_file(isolated, monkeypatch, tmp_path, body):
    monkeypatch.setattr(validators, "_INSPECTOR_SCRIPT", fake_inspector(tmp_path, body))
    assert refused(pf.valid_pdf(), ValidationFailed).details == {"reason": "pdf_inspection_failed"}


def test_the_checking_process_receives_no_aws_credentials(isolated, monkeypatch, tmp_path):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFAKEFAKEFAKEFAKE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fake")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "fake")
    monkeypatch.setenv("AWS_PROFILE", "fake")
    script = fake_inspector(
        tmp_path,
        "import json, os\nprint(json.dumps({'status': 'unreadable', 'detail': ','.join(sorted(os.environ))}))\n",
    )
    monkeypatch.setattr(validators, "_INSPECTOR_SCRIPT", script)
    seen = validators._inspect_isolated(b"x")["detail"].upper()
    assert "AWS" not in seen and "AKIA" not in seen


def test_the_checking_process_runs_in_isolated_mode(isolated, monkeypatch, tmp_path):
    script = fake_inspector(tmp_path, "import json, sys\nprint(json.dumps({'status': 'unreadable', 'detail': str(sys.flags.isolated)}))\n")
    monkeypatch.setattr(validators, "_INSPECTOR_SCRIPT", script)
    assert validators._inspect_isolated(b"x")["detail"] == "1"
    assert sys.executable  # the same interpreter (and so the same installed pypdf) as the application


# =========================================================================== #
# 11-12. Duplicates and the S3 checksum are still enforced, now with real PDFs and the real check
# =========================================================================== #
@pytest.fixture()
def parts():
    settings = make_settings()
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    s3 = S3Service(clients, settings)
    return s3_stub, UploadService(s3, DocumentService(s3, settings), settings), settings


def test_a_pdf_with_an_attachment_is_refused_before_any_aws_call(parts):
    s3_stub, service, _ = parts  # nothing is queued: a call to S3 would fail the test
    with pytest.raises(UnsupportedMediaType) as info:
        service.upload(category="invoices", filename="INV-TEST.pdf", data=pf.with_attachment_added_by_an_update(pf.valid_pdf()))
    assert info.value.details["findings"]["embedded file"] == ["Content Credentials"]
    s3_stub.assert_no_pending_responses()


def test_the_same_name_is_still_refused_as_a_duplicate(parts):
    s3_stub, service, _ = parts
    s3_stub.add_response("list_objects_v2", EXISTING)
    with pytest.raises(Conflict) as info:
        service.upload(category="invoices", filename="INV-001.pdf", data=pf.valid_pdf())
    assert info.value.details["reason"] == "name_exists"
    s3_stub.assert_no_pending_responses()


def test_the_same_content_is_still_refused_as_a_duplicate(parts):
    s3_stub, service, _ = parts
    data = pf.valid_pdf()
    s3_stub.add_response("list_objects_v2", listing(entry(EXISTING_INVOICE, etag=hashlib.md5(data).hexdigest())))
    with pytest.raises(Conflict) as info:
        service.upload(category="invoices", filename="renamed.pdf", data=data)
    assert info.value.details["reason"] == "same_content"
    s3_stub.assert_no_pending_responses()


def test_the_upload_still_sends_the_sha256_and_confirms_it_with_a_head_request(parts):
    s3_stub, service, _ = parts
    data = pf.valid_pdf()
    key = f"{PREFIX}invoices/INV-TEST.pdf"
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_response("put_object", {}, put_params(key, data))  # ChecksumSHA256, IfNoneMatch and Metadata are checked here
    s3_stub.add_response("head_object", head_response(data), {"Bucket": BUCKET, "Key": key, "ChecksumMode": "ENABLED"})
    result = service.upload(category="invoices", filename="INV-TEST.pdf", data=data)
    assert result.status is ProcessingStatus.UPLOADED and result.sha256 == hashlib.sha256(data).hexdigest()
    s3_stub.assert_no_pending_responses()


def test_a_checksum_that_differs_after_the_upload_is_still_not_reported_as_success(parts):
    s3_stub, service, _ = parts
    data = pf.valid_pdf()
    key = f"{PREFIX}invoices/INV-TEST.pdf"
    s3_stub.add_response("list_objects_v2", EXISTING)
    s3_stub.add_response("put_object", {}, put_params(key, data))
    s3_stub.add_response("head_object", head_response(data, checksum=checksum_b64(b"something else")))
    with pytest.raises(AwsServiceUnavailable) as info:
        service.upload(category="invoices", filename="INV-TEST.pdf", data=data)
    assert info.value.details["reason"] == "verification_failed"


def test_the_http_answer_for_a_refused_attachment_names_it_in_the_standard_envelope(parts):
    s3_stub, service, settings = parts
    client = app_with({provide_upload_service: service, provide_settings: settings})
    response = client.post(
        "/api/documents/upload",
        params={"category": "invoices", "filename": "INV-TEST.pdf"},
        content=pf.with_attachment_added_by_an_update(pf.valid_pdf()),
        headers={"Content-Type": "application/pdf"},
    )
    assert response.status_code == 415
    error = response.json()["error"]
    assert error["code"] == "unsupported_media_type" and error["details"]["findings"] == {"embedded file": ["Content Credentials"]}
    s3_stub.assert_no_pending_responses()
