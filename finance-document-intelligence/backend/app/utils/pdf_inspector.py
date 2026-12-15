"""Structural inspection of an uploaded PDF for content the application does not accept.

Why not search the bytes?
-------------------------
A search of the raw bytes for ``/JavaScript`` or ``/EmbeddedFile`` has two faults. It can match harmless data (text
in a content stream, binary data in an image) and reject a good invoice. It also cannot see names that are written
with hex escapes (``/J#61vaScript``) or that sit inside a compressed object stream, so a real script can pass.

This module reads the PDF with ``pypdf`` and looks only at what the PDF itself defines: the keys and the name
values of its dictionaries. pypdf resolves hex-escaped names, objects inside compressed object streams and
incremental updates (a later revision that adds an attachment, as signing tools do). Text, strings and the
content of streams are never looked at, so words in an invoice cannot trigger anything.

What is rejected (each one a dictionary the PDF defines):

* JavaScript: an action with ``/S /JavaScript``, any ``/JS`` entry, a ``/JavaScript`` names tree
* Launch actions: ``/S /Launch``
* Embedded files and attachments: ``/EF`` (a file specification that carries a file), ``/EmbeddedFiles``,
  ``/Type /EmbeddedFile``, annotations of subtype ``/FileAttachment``
* RichMedia: annotations of subtype ``/RichMedia`` and their content and settings
* XFA forms: an ``/XFA`` entry

Fail closed: a PDF that cannot be read, is encrypted, or is too large or deep to inspect completely is reported
``unreadable`` and the upload is refused. It is never accepted on the strength of a partial inspection. pypdf is
used in its strict mode, and any warning it logs while reading also counts as "not inspected completely": in its
lenient mode it silently drops a dictionary entry it cannot parse, which would let a malformed action that a
forgiving viewer still honours go unseen.

pypdf has had denial-of-service advisories for crafted files. This module therefore does as little as possible
(no text extraction, no stream decoding other than the object streams pypdf needs to find objects), and the upload
validator runs it as a separate process with a time limit (see ``app.utils.validators``). The module can be run as
a script: it reads the PDF from standard input and prints one JSON line.
"""

from __future__ import annotations

import io
import json
import logging
import sys
from typing import Any

MAX_OBJECTS = 50_000  # more objects than this in a 10 MB invoice is not an invoice
MAX_DEPTH = 64
MAX_NODES = 2_000_000

JAVASCRIPT = "JavaScript"
LAUNCH = "Launch action"
EMBEDDED_FILE = "embedded file"
ATTACHMENT = "file attachment"
RICH_MEDIA = "RichMedia"
XFA = "XFA form"


# Warnings pypdf logs for things that are normal. Everything else it warns about counts as "not inspected completely".
# "Xref table not zero-indexed" is logged whenever the first cross-reference section does not start at object 0, which
# is how every incremental update (a PDF saved again, or signed) looks. In strict mode pypdf raises by itself if an
# object does not match its cross-reference entry, so the dangerous case is already covered.
_BENIGN_WARNINGS = ("Xref table not zero-indexed.",)


class _TooComplex(Exception):
    """The PDF is nested or large beyond what is inspected completely."""


class _Warnings(logging.Handler):
    """Collects what pypdf warns about while it reads (for example an entry it dropped)."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage()[:120])


def _scan(root: Any, findings: dict[str, set[str]], budget: list[int]) -> None:
    """Look at every dictionary reachable from ``root`` without following indirect references."""
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

    stack: list[tuple[Any, int]] = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        budget[0] += 1
        if budget[0] > MAX_NODES or depth > MAX_DEPTH:
            raise _TooComplex()
        if isinstance(node, IndirectObject):
            continue  # every indirect object is visited on its own, so nothing is missed and nothing loops
        if isinstance(node, DictionaryObject):
            _check_dictionary(node, findings)
            for value in node.values():
                if isinstance(value, (DictionaryObject, ArrayObject)):
                    stack.append((value, depth + 1))
        elif isinstance(node, ArrayObject):
            for value in node:
                if isinstance(value, (DictionaryObject, ArrayObject)):
                    stack.append((value, depth + 1))


def _name(value: Any) -> str | None:
    """A PDF name as text, resolving an indirect reference to a name."""
    try:
        resolved = value.get_object() if hasattr(value, "get_object") else value
    except Exception:  # an unreadable reference is not a name
        return None
    return str(resolved) if isinstance(resolved, str) else None


def _check_dictionary(d: Any, findings: dict[str, set[str]]) -> None:
    action = _name(d.get("/S")) if "/S" in d else None
    if action == "/JavaScript" or "/JS" in d or "/JavaScript" in d:
        findings.setdefault(JAVASCRIPT, set())
    if action == "/Launch":
        findings.setdefault(LAUNCH, set())
    if "/EF" in d or "/EmbeddedFiles" in d or _name(d.get("/Type")) == "/EmbeddedFile":
        names = findings.setdefault(EMBEDDED_FILE, set())
        for key in ("/UF", "/F"):
            label = d.get(key)
            if isinstance(label, str) and label.strip():
                names.add(_safe(label))
        if "/EmbeddedFiles" in d:
            names.update(_name_tree_names(d["/EmbeddedFiles"]))
    subtype = _name(d.get("/Subtype")) if "/Subtype" in d else None
    if subtype == "/FileAttachment":
        findings.setdefault(ATTACHMENT, set())
    if subtype == "/RichMedia" or "/RichMediaContent" in d or "/RichMediaSettings" in d:
        findings.setdefault(RICH_MEDIA, set())
    if "/XFA" in d:
        findings.setdefault(XFA, set())


def _safe(text: str) -> str:
    """A name taken from the PDF, made safe to show: no control characters, at most 80 characters."""
    return "".join(c for c in text if c.isprintable())[:80].strip()


def _name_tree_names(tree: Any) -> set[str]:
    """The names in the first level of an /EmbeddedFiles name tree (for the message only)."""
    names: set[str] = set()
    try:
        tree = tree.get_object()
        items = tree.get("/Names")
        items = items.get_object() if items is not None else []
        for position in range(0, len(items), 2):
            label = items[position]
            if isinstance(label, str) and _safe(label):
                names.add(_safe(label))
    except Exception:  # the names are only for the message; the finding itself is already recorded
        pass
    return names


def inspect(data: bytes) -> dict[str, Any]:
    """Inspect a PDF. Returns one of:

    ``{"status": "ok"}``                                    nothing unacceptable was found, and all of it was inspected
    ``{"status": "rejected", "findings": {kind: [names]}}`` unacceptable content was found
    ``{"status": "unreadable", "detail": "..."}``           the PDF could not be inspected completely
    """
    warnings = _Warnings()
    pypdf_log = logging.getLogger("pypdf")
    pypdf_log.addHandler(warnings)
    try:
        from pypdf import PdfReader
        from pypdf.generic import IndirectObject

        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted:
            return {"status": "unreadable", "detail": "the PDF is encrypted"}
        ids: list[tuple[int, int]] = [(number, generation) for generation, entries in reader.xref.items() for number in entries]
        ids += [(number, 0) for number in reader.xref_objStm]
        if not ids:
            return {"status": "unreadable", "detail": "the PDF has no objects"}
        if len(ids) > MAX_OBJECTS:
            return {"status": "unreadable", "detail": "the PDF has too many objects to inspect"}

        findings: dict[str, set[str]] = {}
        budget = [0]
        _scan(reader.trailer, findings, budget)
        for number, generation in ids:
            obj = IndirectObject(number, generation, reader).get_object()
            if obj is not None:
                _scan(obj, findings, budget)
        problems = [m for m in warnings.messages if not m.startswith(_BENIGN_WARNINGS)]
        if problems and not findings:  # a rejection is the safe answer and says more, so it comes first
            return {"status": "unreadable", "detail": "the PDF is malformed: " + problems[0]}
    except _TooComplex:
        return {"status": "unreadable", "detail": "the PDF is too deeply nested or too large to inspect"}
    except Exception as exc:  # any failure to read (RecursionError included) means the file was not inspected: refuse it
        return {"status": "unreadable", "detail": f"the PDF could not be read ({type(exc).__name__})"}
    finally:
        pypdf_log.removeHandler(warnings)
    if findings:
        return {"status": "rejected", "findings": {kind: sorted(names) for kind, names in sorted(findings.items())}}
    return {"status": "ok"}


if __name__ == "__main__":  # pragma: no cover - exercised through the isolated runner in the tests
    try:
        result = inspect(sys.stdin.buffer.read())
    except BaseException as exc:  # MemoryError and friends: report instead of dying silently
        result = {"status": "unreadable", "detail": f"inspection failed ({type(exc).__name__})"}
    sys.stdout.write(json.dumps(result))
    sys.stdout.flush()
