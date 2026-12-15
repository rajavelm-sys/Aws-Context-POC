"""The text lines of a stored PDF, read in a separate process.

Why: the knowledge base's extraction joins the lines of a text block into one run of text, so the END of a value is
lost when nothing else follows it on the page ("Payment Status Pending approval" and, on the next line, "This is a
fictional invoice..."). The PDF itself still has the line break. The invoice parser uses these lines only for fields
that the knowledge base's text left empty (see ``invoice_service.parse_invoice``).

The PDF is parsed with pypdf in its own process, with a time limit and without the AWS variables of the backend, exactly
like the upload check (``validators._inspect_isolated``). Any failure gives ``None``: the parser then keeps what it had.
"""
from __future__ import annotations

import io
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

EXTRACTION_TIMEOUT_SECONDS = 15
MAX_PAGES = 20
MAX_LINES = 2000
MAX_LINE_LENGTH = 300
_SCRIPT = Path(__file__)


def text_lines(data: bytes) -> dict[str, Any]:
    """``{"status": "ok", "lines": [...]}`` or ``{"status": "unreadable", "detail": ...}``. Runs in the child process."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return {"status": "unreadable", "detail": "the PDF is encrypted"}
        lines: list[str] = []
        for page in reader.pages[:MAX_PAGES]:
            for line in (page.extract_text() or "").splitlines():
                line = " ".join(line.split())
                if line:
                    lines.append(line[:MAX_LINE_LENGTH])
                if len(lines) >= MAX_LINES:
                    return {"status": "ok", "lines": lines}
        return {"status": "ok", "lines": lines}
    except Exception as exc:  # noqa: BLE001 - any failure means "no lines"
        return {"status": "unreadable", "detail": f"the PDF text could not be read ({type(exc).__name__})"}


def extract_lines_isolated(data: bytes) -> list[str] | None:
    """The text lines of ``data``, read in a separate process. ``None`` on any failure (timeout, crash, bad output)."""
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "SystemRoot", "windir") if key in os.environ}  # no AWS variables
    try:
        completed = subprocess.run(
            [sys.executable, "-I", str(_SCRIPT)],
            input=data,
            capture_output=True,
            timeout=EXTRACTION_TIMEOUT_SECONDS,
            env=env,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None
    if completed.returncode != 0:
        return None
    try:
        result = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(result, dict) or result.get("status") != "ok" or not isinstance(result.get("lines"), list):
        return None
    lines = [line for line in result["lines"] if isinstance(line, str)]
    return lines[:MAX_LINES]


if __name__ == "__main__":  # pragma: no cover - exercised through extract_lines_isolated in the tests
    # Only in this child process: pypdf warnings would otherwise go to stderr. The backend process is never changed
    # (the upload check listens to pypdf warnings there).
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    try:
        outcome = text_lines(sys.stdin.buffer.read())
    except BaseException as exc:  # MemoryError and friends: report instead of dying silently
        outcome = {"status": "unreadable", "detail": f"extraction failed ({type(exc).__name__})"}
    sys.stdout.write(json.dumps(outcome))
    sys.stdout.flush()
