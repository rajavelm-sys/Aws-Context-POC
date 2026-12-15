import base64

import pytest

from app.utils.exceptions import ValidationFailed
from app.utils.validators import (
    decode_document_id,
    encode_document_id,
    validate_document_key,
    validate_invoice_number,
    validate_question,
)

PREFIX = "test-prefix/"


# ---------------------------- document keys ---------------------------------- #
def test_valid_key_is_returned_unchanged():
    key = "test-prefix/invoices/Invoice 001.PDF"
    assert validate_document_key(key, PREFIX) == key


@pytest.mark.parametrize(
    "key",
    [
        "",
        "other-prefix/invoices/a.pdf",  # outside the configured prefix
        "test-prefix/../secret.pdf",  # traversal
        "test-prefix/./a.pdf",
        "test-prefix/a/../../b.pdf",
        "/test-prefix/a.pdf",  # leading slash
        "test-prefix\\a.pdf",  # backslash
        "test-prefix/a.txt",  # not a PDF
        "test-prefix/folder/",  # folder marker
        "test-prefix/a\x00.pdf",  # control character
        "test-prefix/" + "x" * 1100 + ".pdf",  # too long
    ],
)
def test_unsafe_keys_are_rejected(key):
    with pytest.raises(ValidationFailed):
        validate_document_key(key, PREFIX)


def test_prefix_check_is_a_real_prefix_not_substring():
    with pytest.raises(ValidationFailed):
        validate_document_key("evil/test-prefix/a.pdf", PREFIX)


def test_empty_prefix_allows_any_pdf_key_without_traversal():
    assert validate_document_key("a/b.pdf", "") == "a/b.pdf"
    with pytest.raises(ValidationFailed):
        validate_document_key("a/../b.pdf", "")


# ---------------------------- document ids ----------------------------------- #
def test_document_id_round_trip_with_spaces_and_unicode():
    key = "test-prefix/Rechnungen/Müller & Söhne 2024.pdf"
    document_id = encode_document_id(key)
    assert "/" not in document_id and "=" not in document_id and "+" not in document_id
    assert decode_document_id(document_id, PREFIX) == key


@pytest.mark.parametrize("bad", ["", "not base64!", "a/b", "%2e%2e", "x" * 3000])
def test_malformed_document_ids_are_rejected(bad):
    with pytest.raises(ValidationFailed):
        decode_document_id(bad, PREFIX)


def test_document_id_for_key_outside_prefix_is_rejected():
    outside = encode_document_id("other-prefix/a.pdf")
    with pytest.raises(ValidationFailed):
        decode_document_id(outside, PREFIX)


def test_document_id_for_traversal_key_is_rejected():
    sneaky = encode_document_id("test-prefix/../other/a.pdf")
    with pytest.raises(ValidationFailed):
        decode_document_id(sneaky, PREFIX)


def test_document_id_that_is_not_utf8_is_rejected():
    not_text = base64.urlsafe_b64encode(b"\xff\xfe\xfa").decode().rstrip("=")
    with pytest.raises(ValidationFailed):
        decode_document_id(not_text, PREFIX)


# ---------------------------- questions -------------------------------------- #
def test_question_is_trimmed():
    assert validate_question("  What is due?  ") == "What is due?"


def test_question_allows_newlines_and_tabs():
    assert validate_question("line one\nline two\tend") == "line one\nline two\tend"


@pytest.mark.parametrize("bad", ["", "   ", "\n\t", "a" * 2001, "hello\x00world", "bell\x07"])
def test_invalid_questions_are_rejected(bad):
    with pytest.raises(ValidationFailed):
        validate_question(bad)


def test_question_at_the_length_limit_is_accepted():
    assert len(validate_question("a" * 2000)) == 2000


# ---------------------------- invoice numbers --------------------------------- #
@pytest.mark.parametrize("good", ["INV-2024-001", "INV/2024/001", "A12", "inv_7.2", "INV #5", "  INV-1  "])
def test_valid_invoice_numbers(good):
    assert validate_invoice_number(good) == good.strip()


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "'; DROP TABLE x;--", "<script>", "-leading-dash", "a" * 65, "inv\x00", 'inv"quote', "inv\nline"],
)
def test_invalid_invoice_numbers(bad):
    with pytest.raises(ValidationFailed):
        validate_invoice_number(bad)
