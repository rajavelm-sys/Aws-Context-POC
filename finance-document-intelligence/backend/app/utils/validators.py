"""Input validation helpers.

These functions sit on the trust boundary between the HTTP request and AWS.
The S3 bucket is ALWAYS taken from configuration, never from the request, and
every S3 key coming from a client is validated against the configured prefix
before it is used.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any

from app.utils.exceptions import PayloadTooLarge, UnsupportedMediaType, ValidationFailed

MAX_S3_KEY_LENGTH = 1024
MAX_QUESTION_LENGTH = 2000
MAX_INVOICE_NUMBER_LENGTH = 64

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
# Conservative whitelist: letters, digits and the separators invoice numbers use.
_INVOICE_NUMBER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/# ]{0,%d}$" % (MAX_INVOICE_NUMBER_LENGTH - 1))


# --------------------------------------------------------------------------- #
# S3 keys and document ids
# --------------------------------------------------------------------------- #
def validate_document_key(key: str, prefix: str) -> str:
    """Return ``key`` unchanged if it is a safe PDF key inside ``prefix``.

    Rejects: empty keys, keys outside the configured prefix, path traversal
    ("." or ".." segments), backslashes, control characters, over-long keys and
    anything that is not a ``.pdf`` object.
    """
    if not isinstance(key, str) or not key:
        raise ValidationFailed("Document key must be a non-empty string.")
    if len(key) > MAX_S3_KEY_LENGTH:
        raise ValidationFailed("Document key is too long.")
    if _CONTROL_CHARS.search(key):
        raise ValidationFailed("Document key contains invalid characters.")
    if "\\" in key or key.startswith("/"):
        raise ValidationFailed("Document key is not a valid S3 key.")
    if any(segment in (".", "..") for segment in key.split("/")):
        raise ValidationFailed("Document key must not contain path traversal segments.")
    if prefix and not key.startswith(prefix):
        raise ValidationFailed("Document is outside the configured S3 prefix.")
    if key.endswith("/"):
        raise ValidationFailed("Document key must refer to an object, not a folder.")
    if not key.lower().endswith(".pdf"):
        raise ValidationFailed("Only PDF documents are supported.")
    return key


def encode_document_id(key: str) -> str:
    """Turn an S3 key into an opaque, URL-path-safe document id (base64url, no padding)."""
    return base64.urlsafe_b64encode(key.encode("utf-8")).decode("ascii").rstrip("=")


def decode_document_id(document_id: str, prefix: str) -> str:
    """Decode a document id and validate the resulting S3 key against ``prefix``."""
    if not isinstance(document_id, str) or not document_id or len(document_id) > 2048:
        raise ValidationFailed("Invalid document id.")
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", document_id):
        raise ValidationFailed("Invalid document id.")
    padded = document_id + "=" * (-len(document_id) % 4)
    try:
        key = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise ValidationFailed("Invalid document id.") from None
    return validate_document_key(key, prefix)


# --------------------------------------------------------------------------- #
# Free-text inputs
# --------------------------------------------------------------------------- #
def validate_question(question: str) -> str:
    """Trim and validate a natural-language question for the assistant."""
    if not isinstance(question, str):
        raise ValidationFailed("Question must be text.")
    cleaned = question.strip()
    if not cleaned:
        raise ValidationFailed("Question must not be empty.")
    if len(cleaned) > MAX_QUESTION_LENGTH:
        raise ValidationFailed(f"Question must be at most {MAX_QUESTION_LENGTH} characters.")
    if _CONTROL_CHARS.search(cleaned.replace("\n", " ").replace("\t", " ")):
        raise ValidationFailed("Question contains invalid characters.")
    return cleaned


def validate_invoice_number(invoice_number: str) -> str:
    """Validate an invoice number taken from a URL path before it is used in a query."""
    if not isinstance(invoice_number, str):
        raise ValidationFailed("Invoice number must be text.")
    cleaned = invoice_number.strip()
    if not _INVOICE_NUMBER_RE.match(cleaned):
        raise ValidationFailed(
            "Invoice number may contain only letters, digits, spaces and . _ - / # "
            f"(max {MAX_INVOICE_NUMBER_LENGTH} characters)."
        )
    return cleaned


# --------------------------------------------------------------------------- #
# Uploads
# --------------------------------------------------------------------------- #
MAX_UPLOAD_NAME_LENGTH = 255  # what a client may send
MAX_STORED_STEM_LENGTH = 100  # what is stored (the S3 key stays short and readable)
_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9_\-]+")
# The header must be the very first bytes. The PDF standard tolerates text before it, but a file that starts with
# anything else is how a file that is also something else (a "polyglot") gets in, so it is refused.
_PDF_HEADER = re.compile(rb"%PDF-(1\.[0-7]|2\.0)")
# The structure of the PDF (scripts, launch actions, embedded files, RichMedia, XFA) is checked by
# ``app/utils/pdf_inspector.py``, which reads the PDF with pypdf. It runs as a separate process with a time limit,
# because a parser that reads untrusted files must not be able to hang or crash the API. Anything that cannot be
# inspected completely is refused.
PDF_INSPECTION_TIMEOUT_SECONDS = 15
_INSPECTOR_SCRIPT = Path(__file__).with_name("pdf_inspector.py")
_FINDING_TEXT = {
    "JavaScript": "JavaScript",
    "Launch action": "a launch action",
    "embedded file": "an embedded file",
    "file attachment": "a file attachment",
    "RichMedia": "RichMedia content",
    "XFA form": "an XFA form",
}


def sanitize_upload_filename(filename: str) -> str:
    """The name a document is stored under: a safe stem plus ``.pdf``.

    A name that contains a path, a control character or a non-PDF extension is refused (a path in a file
    name means the client is not a browser file picker). Everything else is made safe for an S3 key: letters,
    digits, ``_`` and ``-`` are kept, any other run of characters becomes one ``_``, and dots inside the name
    are replaced too, so ``invoice.exe.pdf`` cannot pass for something else.
    """
    if not isinstance(filename, str) or not filename.strip():
        raise ValidationFailed("A file name is required.")
    if len(filename) > MAX_UPLOAD_NAME_LENGTH:
        raise ValidationFailed("The file name is too long.")
    if _CONTROL_CHARS.search(filename):
        raise ValidationFailed("The file name contains invalid characters.")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise ValidationFailed("The file name must not contain a path.")
    name = unicodedata.normalize("NFKC", filename).strip()
    if not name.lower().endswith(".pdf"):
        raise UnsupportedMediaType("Only PDF documents (.pdf) can be uploaded.")
    stem = _UNSAFE_NAME_CHARS.sub("_", name[: -len(".pdf")]).strip("_-")[:MAX_STORED_STEM_LENGTH].strip("_-")
    if not stem:
        raise ValidationFailed("The file name has no usable letters or digits.")
    return f"{stem}.pdf"


def validate_upload_category(category: str, known: set[str]) -> str:
    """The folder a document is stored in. It must be one of the known categories (the finance catalogue, or a folder that already
    holds documents): a folder name typed by a person is never accepted, so no arbitrary folder is created."""
    if not isinstance(category, str) or category not in known:
        raise ValidationFailed(
            "Choose one of the available document categories.",
            details={"allowed_categories": sorted(known)},
        )
    return category


def _inspect_isolated(data: bytes) -> dict[str, Any]:
    """Run the inspector in its own process. Every failure (timeout, crash, bad output) is "unreadable"."""
    unreadable = {"status": "unreadable", "detail": "the PDF could not be checked"}
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "SystemRoot", "windir") if key in os.environ}  # nothing else, in particular no AWS variables
    try:
        completed = subprocess.run(
            [sys.executable, "-I", str(_INSPECTOR_SCRIPT)],
            input=data,
            capture_output=True,
            timeout=PDF_INSPECTION_TIMEOUT_SECONDS,
            env=env,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return {"status": "unreadable", "detail": "the PDF took too long or could not be checked"}
    if completed.returncode != 0:
        return unreadable
    try:
        result = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return unreadable
    return result if isinstance(result, dict) and result.get("status") in ("ok", "rejected", "unreadable") else unreadable


# Replaceable so that the many tests that are not about this check do not start a process each time.
_run_inspection = _inspect_isolated


def _describe_findings(findings: dict[str, list[str]]) -> str:
    parts = []
    for kind, names in findings.items():
        label = _FINDING_TEXT.get(kind, kind)
        shown = ", ".join(str(n) for n in names[:3])
        parts.append(f"{label} ({shown})" if shown else label)
    text = "The PDF contains " + ", ".join(parts) + ", which is not accepted."
    if "embedded file" in findings or "file attachment" in findings:
        text += " Export or print the document to a new PDF without attachments (for example Content Credentials) and upload that."
    return text


def validate_pdf_content(data: bytes, max_bytes: int) -> None:
    """Check that ``data`` is a complete, plain PDF of an acceptable size. Raises, or returns when it is fine."""
    if not data:
        raise ValidationFailed("The file is empty.")
    if len(data) > max_bytes:
        raise PayloadTooLarge(
            f"The file is larger than the {max_bytes // (1024 * 1024)} MB limit." if max_bytes >= 1024 * 1024 else "The file is too large.",
            details={"max_bytes": max_bytes},
        )
    if not _PDF_HEADER.match(data):
        raise UnsupportedMediaType("The file content is not a PDF (no PDF header).")
    tail = data[-2048:]
    if b"%%EOF" not in tail or b"startxref" not in tail:
        raise ValidationFailed("The PDF is incomplete or damaged (no end-of-file marker).")
    try:
        result = _run_inspection(data)
    except Exception:  # whatever goes wrong while checking, the file is not accepted
        result = {"status": "unreadable"}
    status = result.get("status") if isinstance(result, dict) else None
    if status == "ok":
        return
    if status == "rejected":
        findings = {str(k): [str(n) for n in v] for k, v in (result.get("findings") or {}).items()}
        raise UnsupportedMediaType(_describe_findings(findings), details={"findings": findings})
    raise ValidationFailed(
        "The PDF could not be checked safely (it may be damaged, encrypted or too complex), so it was not uploaded.",
        details={"reason": "pdf_inspection_failed"},
    )