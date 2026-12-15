"""Builds small, well-formed PDFs for the upload tests (no AWS, no files on disk).

Every PDF has a correct cross-reference table, so the structural check reads it the way it reads a real invoice.
The "bad" PDFs are made by adding one dictionary to an otherwise ordinary document, which is what the check looks
for. Nothing here runs: a PDF is only ever parsed.
"""

from __future__ import annotations

import re
import zlib

CATALOG = 1
CONTENT_TEXT = b"BT /F1 12 Tf 20 100 Td (Invoice INV-001 Total 100.00) Tj ET"


def stream(entries: bytes, data: bytes) -> bytes:
    return b"<< " + entries + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"


def assemble(objects: dict[int, bytes], *, trailer_extra: bytes = b"", version: bytes = b"1.4") -> bytes:
    """A classic PDF (cross-reference table) made of the given numbered objects."""
    out = bytearray(b"%PDF-" + version + b"\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number + objects[number] + b"\nendobj\n"
    size = max(objects) + 1
    xref_at = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % size
    for number in range(1, size):
        out += (b"%010d 00000 n \n" % offsets[number]) if number in offsets else b"0000000000 65535 f \n"
    out += b"trailer\n<< /Size %d /Root %d 0 R %s >>\nstartxref\n%d\n%%%%EOF\n" % (size, CATALOG, trailer_extra, xref_at)
    return bytes(out)


def pdf(
    *,
    catalog_extra: bytes = b"",
    page_extra: bytes = b"",
    extra_objects: dict[int, bytes] | None = None,
    trailer_extra: bytes = b"",
    text: bytes = CONTENT_TEXT,
    padding: int = 0,
) -> bytes:
    """One page with some text. ``extra_objects`` are numbered 6 and up; ``padding`` adds an unused binary stream."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R " + catalog_extra + b" >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> " + page_extra + b" >>",
        4: stream(b"", text),
        5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        **(extra_objects or {}),
    }
    if padding:
        objects[max(objects) + 1] = stream(b"", b"\x00" * padding)
    return assemble(objects, trailer_extra=trailer_extra)


def valid_pdf(padding: int = 0) -> bytes:
    return pdf(padding=padding)


# --------------------------------------------------------------------------- #
# Content the application does not accept: one dictionary added to a normal PDF
# --------------------------------------------------------------------------- #
def pdf_with_javascript() -> bytes:
    return pdf(catalog_extra=b"/OpenAction << /S /JavaScript /JS (app.alert\\(1\\);) >>")


def pdf_with_hex_escaped_javascript() -> bytes:
    """/J#61vaScript is the name /JavaScript. A search of the bytes for "/JavaScript" does not find it."""
    return pdf(catalog_extra=b"/OpenAction << /S /J#61vaScript >>")


def pdf_with_javascript_in_a_link() -> bytes:
    return pdf(page_extra=b"/Annots [ << /Type /Annot /Subtype /Link /Rect [0 0 10 10] /A << /S /JavaScript /JS (1) >> >> ]")


def pdf_with_javascript_name_tree() -> bytes:
    return pdf(catalog_extra=b"/Names << /JavaScript << /Names [(init) 6 0 R] >> >>", extra_objects={6: b"<< /S /JavaScript /JS (1) >>"})


def pdf_with_launch_action() -> bytes:
    return pdf(catalog_extra=b"/OpenAction << /S /Launch /F (calc.exe) >>")


_FILE_SPEC = {
    6: b"<< /Type /Filespec /F (invoice-data.xml) /UF (invoice-data.xml) /EF << /F 7 0 R >> >>",
    7: stream(b"/Type /EmbeddedFile /Subtype /text#2Fxml", b"<data/>"),
}


def pdf_with_embedded_file() -> bytes:
    return pdf(catalog_extra=b"/Names << /EmbeddedFiles << /Names [(invoice-data.xml) 6 0 R] >> >>", extra_objects=dict(_FILE_SPEC))


def pdf_with_file_attachment_annotation() -> bytes:
    return pdf(
        page_extra=b"/Annots [ << /Type /Annot /Subtype /FileAttachment /Rect [0 0 10 10] /FS 6 0 R /Name /Paperclip >> ]",
        extra_objects=dict(_FILE_SPEC),
    )


def pdf_with_richmedia() -> bytes:
    return pdf(page_extra=b"/Annots [ << /Type /Annot /Subtype /RichMedia /Rect [0 0 10 10] /RichMediaContent << /Assets << >> >> >> ]")


def pdf_with_xfa() -> bytes:
    return pdf(catalog_extra=b"/AcroForm << /Fields [] /XFA [(template) 6 0 R] >>", extra_objects={6: stream(b"", b"<xdp/>")})


def with_attachment_added_by_an_update(base: bytes, name: bytes = b"Content Credentials") -> bytes:
    """Append an incremental update that adds an embedded file, the way a signing tool adds a provenance manifest.

    The original revision stays exactly as it was; only a reader that follows the update sees the attachment.
    """
    previous = int(re.findall(rb"startxref\s+(\d+)", base)[-1])
    size = 8
    out = bytearray(base)
    catalog_at = len(out)
    out += b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R /Names << /EmbeddedFiles << /Names [(" + name + b") 6 0 R] >> >> >>\nendobj\n"
    spec_at = len(out)
    out += b"6 0 obj\n<< /Type /Filespec /F (" + name + b") /EF << /F 7 0 R >> >>\nendobj\n"
    data_at = len(out)
    out += b"7 0 obj\n" + stream(b"/Type /EmbeddedFile /Subtype /application#2Fc2pa", b"manifest-bytes") + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n0 1\n0000000000 65535 f \n1 1\n%010d 00000 n \n6 2\n%010d 00000 n \n%010d 00000 n \n" % (catalog_at, spec_at, data_at)
    out += b"trailer\n<< /Size %d /Root 1 0 R /Prev %d >>\nstartxref\n%d\n%%%%EOF\n" % (size, previous, xref_at)
    return bytes(out)


# --------------------------------------------------------------------------- #
# Compressed object streams (PDF 1.5): the dictionaries are not visible in the bytes
# --------------------------------------------------------------------------- #
def pdf_with_object_stream(catalog_extra: bytes = b"") -> bytes:
    inner = [
        b"<< /Type /Catalog /Pages 2 0 R " + catalog_extra + b" >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>",
    ]
    header = b""
    body = b""
    for number, obj in enumerate(inner, start=1):
        header += b"%d %d " % (number, len(body))
        body += obj + b"\n"
    payload = zlib.compress(header + body)
    out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
    objstm_at = len(out)
    out += b"4 0 obj\n<< /Type /ObjStm /N 3 /First %d /Filter /FlateDecode /Length %d >>\nstream\n" % (len(header), len(payload)) + payload + b"\nendstream\nendobj\n"
    xref_at = len(out)

    def entry(kind: int, a: int, b: int) -> bytes:
        return bytes([kind]) + a.to_bytes(4, "big") + b.to_bytes(2, "big")

    entries = entry(0, 0, 65535) + entry(2, 4, 0) + entry(2, 4, 1) + entry(2, 4, 2) + entry(1, objstm_at, 0) + entry(1, xref_at, 0)
    out += b"5 0 obj\n<< /Type /XRef /Size 6 /W [1 4 2] /Root 1 0 R /Length %d >>\nstream\n" % len(entries) + entries + b"\nendstream\nendobj\n"
    out += b"startxref\n%d\n%%%%EOF\n" % xref_at
    return bytes(out)


# --------------------------------------------------------------------------- #
# Harmless PDFs that contain the words
# --------------------------------------------------------------------------- #
def pdf_with_harmless_matching_text() -> bytes:
    """Every word a raw search looks for, in places that are data and not structure."""
    words = b"/JavaScript /JS /Launch /EmbeddedFile /EmbeddedFiles /RichMedia /XFA /FileAttachment /EF"
    return pdf(
        text=b"BT /F1 12 Tf 20 100 Td (Notes: " + words + b") Tj ET",
        catalog_extra=b"/Metadata 6 0 R",
        trailer_extra=b"/Info 7 0 R",
        extra_objects={
            6: stream(b"/Type /Metadata /Subtype /XML", b"<x:xmpmeta>" + words + b"</x:xmpmeta>"),
            7: b"<< /Title (About /JavaScript and /Launch) /Subject (/EmbeddedFile /XFA) /Keywords (/RichMedia) >>",
            8: stream(b"/Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceGray /BitsPerComponent 8", b"\x00\xff" + words + b"\x01"),
        },
    )


def with_a_harmless_update(base: bytes) -> bytes:
    """Append an incremental update that only replaces the page text (what saving a PDF again does).

    Its cross-reference section starts at object 4, not 0, which pypdf warns about although it is normal.
    """
    previous = int(re.findall(rb"startxref\s+(\d+)", base)[-1])
    out = bytearray(base)
    content_at = len(out)
    out += b"4 0 obj\n" + stream(b"", b"BT /F1 12 Tf 20 100 Td (Invoice INV-001 Total 100.00 revised) Tj ET") + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n4 1\n%010d 00000 n \n" % content_at
    out += b"trailer\n<< /Size 6 /Root 1 0 R /Prev %d >>\nstartxref\n%d\n%%%%EOF\n" % (previous, xref_at)
    return bytes(out)
