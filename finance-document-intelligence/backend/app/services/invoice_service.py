"""Invoice extraction from the real documents.

Source of truth
---------------
Invoice documents are discovered from the S3 folder ``invoices`` (``INVOICE_CATEGORY``) and read with
``GetDocumentContent(outputFormat=EXTRACTED)``: the knowledge base's own parsed version of the whole
document. Values are read by their printed LABEL ("Invoice number", "Total due", ...) so no model
interprets the numbers. There is no invoice database and no hard-coded invoice data.

What is reported, and what is not
---------------------------------
* A field that is not in the document is ``None`` and is listed in ``missing_fields``.
* The header fields are read from ``Field | Value`` tables. Where the knowledge base returned them as running text
  instead, an explicitly labelled value is read from the text, but only for a field the tables did not provide
  (see "Fallback: labelled values in running text").
* "Overdue" is never computed. The status text written in the document is reported as written.
* Totals are only produced from complete, consistent, de-duplicated, single-currency data
  (see ``InvoiceSnapshot.outstanding_total``). Otherwise the caller gets a reason, not a number.
* The data is the knowledge base's last ingestion of each PDF. If a PDF changed in S3 after the
  last sync, the knowledge base still holds the older content.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from app.aws.bedrock_service import BedrockService
from app.aws.s3_service import S3Service
from app.config import Settings
from app.schemas.document import DocumentList, DocumentMetadata, SourceReference
from app.schemas.invoice import Invoice, InvoiceList
from app.services.document_service import DocumentService
from app.utils.cache import TTLCache
from app.utils.exceptions import AppError, Conflict, NotFound
from app.utils.pdf_text import extract_lines_isolated

logger = logging.getLogger("finance_intelligence.invoices")

# Assumption about the bucket layout (verified in Milestone 2): invoice PDFs live in this S3 folder.
INVOICE_CATEGORY = "invoices"
# A stored PDF larger than this is not read for its text lines (the line fallback is then skipped).
MAX_PDF_TEXT_BYTES = 25 * 1024 * 1024

# Fields that make up a complete invoice record (the project specification's list).
CORE_FIELDS = (
    "invoice_number", "supplier", "invoice_date", "due_date", "purchase_order_number",
    "amount", "currency", "payment_status", "outstanding_amount",
)

# Printed labels of table rows (lower-case) -> invoice field. First match wins. (Running text has its own, stricter
# label list: ``_TEXT_FIELD_LABELS``.)
_TEXT_LABELS: dict[str, str] = {
    "invoice number": "invoice_number", "invoice no": "invoice_number", "invoice no.": "invoice_number",
    "invoice id": "invoice_number",
    "supplier id": "supplier_id", "vendor id": "supplier_id",
    "supplier": "supplier", "supplier name": "supplier", "vendor": "supplier", "vendor name": "supplier",
    "purchase order": "purchase_order_number", "purchase order number": "purchase_order_number",
    "po number": "purchase_order_number", "po": "purchase_order_number",
    "invoice date": "invoice_date",
    "payment due date": "due_date", "due date": "due_date",
    "payment terms": "payment_terms",
}
_TOTAL_LABELS = ("total due", "amount due", "invoice total", "total invoice amount", "total amount", "total")
# Rows of a 2-column table that give the amount paid and the outstanding amount (exact printed labels, lower-case).
_PAID_LABELS = ("amount paid",)
_OUTSTANDING_LABELS = ("outstanding amount", "outstanding balance")

# The header of a value column that states its currency, exactly as "<name> (XYZ)" with a 3-letter upper-case code.
_HEADER_CURRENCY = re.compile(r"\(([A-Z]{3})\)\s*$")
_MONEY = re.compile(r"^\s*(?:(?P<pre>[A-Za-z]{3})\s*)?(?P<num>[\d,]+(?:\.\d+)?)\s*(?P<post>[A-Za-z]{3})?\s*$")
_STATUS_BLOCK = re.compile(
    r"Current status:\s*(?P<status>.+?)\.\s+Amount paid:\s*(?P<paid>[A-Za-z]{3}\s*[\d,]+(?:\.\d+)?)\.?\s+"
    r"Outstanding balance:\s*(?P<outstanding>[A-Za-z]{3}\s*[\d,]+(?:\.\d+)?)",
    re.IGNORECASE | re.DOTALL,
)


# --------------------------------------------------------------------------- #
# Parsing (pure functions)
# --------------------------------------------------------------------------- #
def parse_money(text: str | None) -> tuple[str | None, Decimal | None]:
    """'USD 4,200.00' -> ('USD', Decimal('4200.00')). Returns (None, None) when it is not an amount."""
    if not text:
        return None, None
    match = _MONEY.match(text)
    if not match:
        return None, None
    try:
        amount = Decimal(match.group("num").replace(",", ""))
    except InvalidOperation:
        return None, None
    currency = (match.group("pre") or match.group("post") or "").upper() or None
    return currency, amount


def _norm(label: str) -> str:
    return re.sub(r"\s+", " ", label or "").strip().casefold()


def _clean(value: Any) -> str | None:
    text = re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""
    return text or None


# --------------------------------------------------------------------------- #
# Fallback: labelled values in running text
# --------------------------------------------------------------------------- #
# The knowledge base sometimes returns a header block as running text ("Invoice Number INV-1 Invoice Date 13 Dec 2026 ...")
# and not as a "Field | Value" table. This fallback reads such text, and ONLY for a field the tables did not provide.
#
# Rules (nothing is guessed):
# * Labels are fixed and are matched exactly as printed, in Title Case, so "SUPPLIER INVOICE" (a title) or "the invoice
#   number" (a sentence) is never a label.
# * A value runs from its label to the next label or terminator. A label with nothing after it has no value: the text is
#   never read to its end, because there is no way to tell where a value stops.
# * The bare labels "Supplier" and "Vendor" are accepted only when an explicit terminator ("Address:", "Bill To"...)
#   ends the value, or when the bare label and the next field label are both written with a colon ("Supplier: <name>
#   Supplier ID: ..."), and the value does not begin with a word that starts another label ("Supplier Invoice ...").
# * Every value must have the shape of its field (an identifier, a date, an amount...). Otherwise the field stays empty.
# * A label given more than once with different values leaves the field empty, with a warning.
_TEXT_FIELD_LABELS: dict[str, str] = {
    "Invoice Number": "invoice_number", "Invoice No.": "invoice_number", "Invoice No": "invoice_number", "Invoice ID": "invoice_number",
    "Supplier ID": "supplier_id", "Vendor ID": "supplier_id",
    "Supplier Name": "supplier", "Vendor Name": "supplier",
    "Purchase Order Number": "purchase_order_number", "Purchase Order": "purchase_order_number",
    "PO Number": "purchase_order_number", "PO No.": "purchase_order_number",
    "Invoice Date": "invoice_date", "Payment Due Date": "due_date", "Due Date": "due_date",
    "Payment Terms": "payment_terms",
    "Total Amount Due": "total", "Total Invoice Amount": "total", "Total Due": "total", "Amount Due": "total", "Invoice Total": "total", "Total Amount": "total",
    "Amount Paid": "paid",
    "Outstanding Amount": "outstanding", "Outstanding Balance": "outstanding",
    "Payment Status": "status",
}
_BARE_SUPPLIER_LABELS = ("Supplier", "Vendor")
_TEXT_TERMINATORS = ("Address:", "Email:", "Phone:", "Tel:", "Bill To", "Bank Reference:", "Description", "Quantity", "Subtotal", "Tax", "Notes")
_HEADER_FIELDS = ("invoice_number", "supplier_id", "supplier", "purchase_order_number", "invoice_date", "due_date", "payment_terms")
_MONEY_FIELDS = ("total", "paid", "outstanding")
_FIELD_NAMES = {
    "invoice_number": "invoice number", "supplier_id": "supplier ID", "supplier": "supplier name",
    "purchase_order_number": "purchase order", "invoice_date": "invoice date", "due_date": "due date",
    "payment_terms": "payment terms", "total": "invoice total", "paid": "amount paid",
    "outstanding": "outstanding amount", "status": "payment status",
}
_FIRST_WORDS_OF_LABELS = {label.split()[0] for label in _TEXT_FIELD_LABELS} | {"Supplier", "Vendor"}
_MAX_TEXT_VALUE = 120

_ID_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/#]{0,63}$")
_DATE_VALUE = re.compile(
    r"^(?:\d{1,2}\s+[A-Za-z]{3,9}\.?,?\s+\d{4}|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})$"
)
_TERMS_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ,.\-/()%]{0,59}$")
_NAME_VALUE = re.compile(r"^\w[\w .,&'()/\-]{1,99}$")
_STATUS_VALUE = re.compile(r"^[A-Za-z][A-Za-z0-9 ,;.\-/()]{0,59}$")


def _alternation(words: Any) -> str:
    return "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))


_TEXT_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])(?P<token>"
    + _alternation([*_TEXT_FIELD_LABELS, *_BARE_SUPPLIER_LABELS, *_TEXT_TERMINATORS])
    + r")(?![A-Za-z0-9])"
)


def _text_value_for(field_name: str, value: str, *, bare: bool) -> str | None:
    """``value`` when it has the shape of ``field_name``, otherwise ``None``."""
    if not value or len(value) > _MAX_TEXT_VALUE:
        return None
    if field_name in ("invoice_number", "supplier_id", "purchase_order_number"):
        return value if _ID_VALUE.match(value) else None
    if field_name in ("invoice_date", "due_date"):
        return value if _DATE_VALUE.match(value) else None
    if field_name == "payment_terms":
        return value if _TERMS_VALUE.match(value) else None
    if field_name == "supplier":
        if not _NAME_VALUE.match(value) or not any(c.isalpha() for c in value):
            return None
        if bare and value.split()[0] in _FIRST_WORDS_OF_LABELS:
            return None
        return value
    if field_name == "status":
        return value if _STATUS_VALUE.match(value) else None
    return value  # money: checked by the caller with parse_money


def _read_labelled_text(texts: list[str], wanted: set[str], *, lines: bool = False) -> tuple[dict[str, str], list[str], set[str]]:
    """Labelled values from running text, for the fields in ``wanted`` only.

    With ``lines=True`` every entry of ``texts`` is ONE printed line of the PDF: the end of the line then also ends a
    value, and a bare "Supplier"/"Vendor" counts as a label only when it is written with a colon.
    Returns ``({field: value as written}, warnings, blocked)``. A field with no reliable value is absent from the result;
    ``blocked`` are the fields that were found but not used (different values, or an amount that is not readable).
    """
    found: dict[str, list[tuple[str, str]]] = {}  # field -> [(label, value)]
    unreadable_amounts: dict[str, list[tuple[str, str]]] = {}
    for raw in texts:
        text = re.sub(r"\s+", " ", raw or "").strip()
        hits = [(m.start("token"), m.end("token"), m.group("token")) for m in _TEXT_TOKEN.finditer(text)]
        for index, (_, end, token) in enumerate(hits):
            bare = token in _BARE_SUPPLIER_LABELS
            field_name = "supplier" if bare else _TEXT_FIELD_LABELS.get(token)
            if field_name is None or field_name not in wanted:
                continue
            if index + 1 < len(hits):
                next_start, next_end, next_token = hits[index + 1]
            elif lines:
                next_start, next_end, next_token = len(text), len(text), None  # the end of the printed line ends the value
            else:
                continue  # nothing marks where the value stops
            if bare and lines:
                if text[end:end + 1] != ":":
                    continue  # on a line of its own, "Supplier Copy" is a heading; "Supplier: <name>" is a label
            elif bare and next_token not in _TEXT_TERMINATORS:
                # Also accepted: "Supplier: <name> Supplier ID: ..." where both labels carry a colon, so both ends of
                # the value are marked. Without the colons a title ("Supplier Invoice ...") could be read as a name.
                colon_after_label = text[end:end + 1] == ":"
                colon_after_next = next_token in _TEXT_FIELD_LABELS and text[next_end:next_end + 1] == ":"
                if not (colon_after_label and colon_after_next):
                    continue
            value = text[end:next_start].strip().lstrip(":").strip()
            value = _text_value_for(field_name, value, bare=bare)
            if value is None:
                continue
            if field_name in _MONEY_FIELDS and parse_money(value)[1] is None:
                unreadable_amounts.setdefault(field_name, []).append((token, value))
                continue
            found.setdefault(field_name, []).append((token, value))

    values: dict[str, str] = {}
    warnings: list[str] = []
    blocked: set[str] = set()
    for field_name in sorted(wanted):
        entries = found.get(field_name, [])
        if field_name in _MONEY_FIELDS:
            distinct = {parse_money(value) for _, value in entries}
        else:
            distinct = {value.casefold() for _, value in entries}
        if len(distinct) > 1:
            blocked.add(field_name)
            shown = ", ".join(repr(v) for v in list(dict.fromkeys(value for _, value in entries))[:3])
            warnings.append(
                f"The {_FIELD_NAMES[field_name]} is given more than once in the text with different values ({shown}); none was used."
            )
        elif entries:
            values[field_name] = entries[0][1]
        elif field_name in unreadable_amounts:
            blocked.add(field_name)
            label, value = unreadable_amounts[field_name][0]
            warnings.append(f"The value of '{label}' is not a readable amount: {value!r}.")
    return values, warnings, blocked


def parse_invoice(extracted: dict[str, Any], source: SourceReference, pdf_lines: list[str] | None = None) -> Invoice:
    """Build an ``Invoice`` from the extracted-document JSON. Nothing is guessed.

    ``pdf_lines`` are the printed lines of the PDF itself (``app.utils.pdf_text``). They are used last, and only for a
    field that the tables, the status block and the knowledge base's text left empty without a conflict: the knowledge
    base joins the lines of a block, so a value at the end of a line ("Payment Status Pending approval") has no end
    marker in its text, while the PDF still has the line break.
    """
    elements = extracted.get("nonPlainTextDocumentContent") or []
    texts: list[str] = [str(el.get("text") or "") for el in elements if el.get("elementType") != "TABLE"]
    plain = extracted.get("plainTextDocumentContent")
    if isinstance(plain, str):
        texts.append(plain)

    # Label -> value from every two-column table row (first occurrence wins). When the header of the value column states
    # a currency ("Amount (USD)"), that currency is kept for the row: it applies to an amount cell that names none.
    rows: dict[str, str] = {}
    row_header_currency: dict[str, str] = {}
    for el in elements:
        if el.get("elementType") != "TABLE":
            continue
        headers = el.get("tableColumnHeaders") or []
        header_row = headers[0] if headers and isinstance(headers[0], list) else []
        header_cell = _clean(header_row[1]) if len(header_row) >= 2 else None
        header_match = _HEADER_CURRENCY.search(header_cell) if header_cell else None
        for row in el.get("tableRows") or []:
            if len(row) >= 2:
                label = _norm(str(row[0]))
                value = _clean(row[1])
                if label and value and label not in rows:
                    rows[label] = value
                    if header_match:
                        row_header_currency[label] = header_match.group(1)

    def table_money(label: str) -> tuple[str | None, Decimal | None]:
        cell_currency, cell_amount = parse_money(rows[label])
        if cell_amount is not None and cell_currency is None:
            cell_currency = row_header_currency.get(label)  # printed in the column header, not guessed
        return cell_currency, cell_amount

    values: dict[str, str | None] = {}
    for label, field_name in _TEXT_LABELS.items():
        if field_name not in values and rows.get(label):
            values[field_name] = rows[label]

    warnings: list[str] = []

    # Invoice total and currency from the line-item table.
    amount: Decimal | None = None
    currency: str | None = None
    for label in _TOTAL_LABELS:
        if label in rows:
            currency, amount = table_money(label)
            if amount is None:
                warnings.append(f"The value of '{label}' is not a readable amount: {rows[label]!r}.")
            break

    # Payment status block: "Current status: ... Amount paid: USD x. Outstanding balance: USD y."
    status: str | None = None
    paid: Decimal | None = None
    outstanding: Decimal | None = None
    paid_currency = outstanding_currency = None
    match = _STATUS_BLOCK.search(" ".join(texts))
    if match:
        status = _clean(match.group("status"))
        paid_currency, paid = parse_money(match.group("paid"))
        outstanding_currency, outstanding = parse_money(match.group("outstanding"))

    # Amount paid and outstanding amount from labelled table rows, for what the status block did not give. A row that is
    # present but not a readable amount is reported and the value is not looked for again in the text.
    table_amount_rows: set[str] = set()
    for name, labels in (("paid", _PAID_LABELS), ("outstanding", _OUTSTANDING_LABELS)):
        if (paid if name == "paid" else outstanding) is not None:
            continue
        label = next((label for label in labels if label in rows), None)
        if label is None:
            continue
        table_amount_rows.add(name)
        row_currency, row_amount = table_money(label)
        if row_amount is None:
            warnings.append(f"The value of '{label}' is not a readable amount: {rows[label]!r}.")
        elif name == "paid":
            paid_currency, paid = row_currency, row_amount
        else:
            outstanding_currency, outstanding = row_currency, row_amount
    # Fallback for what the tables and the status block did not give: labelled values in running text.
    # It never replaces a value found above, and a total that a table row gave (even an unreadable one) is not looked for again.
    wanted = {name for name in _HEADER_FIELDS if values.get(name) is None}
    if amount is None and not any(label in rows for label in _TOTAL_LABELS):
        wanted.add("total")
    if paid is None and "paid" not in table_amount_rows:
        wanted.add("paid")
    if outstanding is None and "outstanding" not in table_amount_rows:
        wanted.add("outstanding")
    if status is None:
        wanted.add("status")
    from_text, text_warnings, blocked = _read_labelled_text(texts, wanted)
    warnings.extend(text_warnings)
    still_missing = wanted - set(from_text) - blocked
    if pdf_lines and still_missing:
        from_lines, line_warnings, _ = _read_labelled_text(pdf_lines, still_missing, lines=True)
        warnings.extend(line_warnings)
        from_text.update(from_lines)  # only fields that were still missing, so nothing found above is replaced
    for name in _HEADER_FIELDS:
        if name in from_text:
            values[name] = from_text[name]
    if "total" in from_text:
        currency, amount = parse_money(from_text["total"])
    if "paid" in from_text:
        paid_currency, paid = parse_money(from_text["paid"])
    if "outstanding" in from_text:
        outstanding_currency, outstanding = parse_money(from_text["outstanding"])
    if "status" in from_text:
        status = from_text["status"]

    for name, other in (("amount paid", paid_currency), ("outstanding balance", outstanding_currency)):
        if other and currency and other != currency:
            warnings.append(f"The currency of the {name} ({other}) differs from the invoice currency ({currency}).")
    if amount is not None and paid is not None and outstanding is not None and amount - paid != outstanding:
        warnings.append(
            f"Outstanding balance ({outstanding}) does not equal total ({amount}) minus amount paid ({paid})."
        )

    invoice = Invoice(
        invoice_number=values.get("invoice_number"),
        supplier=values.get("supplier"),
        supplier_id=values.get("supplier_id"),
        invoice_date=values.get("invoice_date"),
        due_date=values.get("due_date"),
        purchase_order_number=values.get("purchase_order_number"),
        payment_terms=values.get("payment_terms"),
        amount=float(amount) if amount is not None else None,
        currency=currency,
        amount_paid=float(paid) if paid is not None else None,
        payment_status=status,
        outstanding_amount=float(outstanding) if outstanding is not None else None,
        sources=[source],
        warnings=warnings,
    )
    invoice.missing_fields = [name for name in CORE_FIELDS if getattr(invoice, name) is None]
    return invoice


# --------------------------------------------------------------------------- #
# Snapshot of every invoice document
# --------------------------------------------------------------------------- #
@dataclass
class InvoiceSnapshot:
    """Result of reading every invoice document once."""

    invoices: list[Invoice] = field(default_factory=list)
    documents_total: int = 0
    failures: dict[str, str] = field(default_factory=dict)  # document name -> reason
    notes: list[str] = field(default_factory=list)
    duplicate_numbers: dict[str, list[str]] = field(default_factory=dict)  # normalised number -> document names

    @property
    def status(self) -> str:
        if not self.invoices:
            return "complete" if self.documents_total == 0 else "unavailable"
        clean = (
            not self.failures
            and not self.duplicate_numbers
            and all(not i.missing_fields and not i.warnings for i in self.invoices)
        )
        return "complete" if clean else "partial"

    def outstanding_total(self) -> tuple[float | None, str | None, str | None]:
        """(total, currency, reason). The total is only produced from complete, consistent data."""
        if not self.invoices:
            return None, None, "no invoice could be read"
        if self.failures:
            return None, None, f"{len(self.failures)} of {self.documents_total} invoice documents could not be read"
        if self.duplicate_numbers:
            return None, None, "the same invoice number appears in more than one document"
        incomplete = [i for i in self.invoices if i.outstanding_amount is None or i.currency is None]
        if incomplete:
            return None, None, f"{len(incomplete)} invoice(s) have no readable outstanding balance or currency"
        inconsistent = [i for i in self.invoices if i.warnings]
        if inconsistent:
            return None, None, f"{len(inconsistent)} invoice(s) have inconsistent amounts"
        currencies = {i.currency for i in self.invoices}
        if len(currencies) != 1:
            return None, None, "the invoices use more than one currency"
        total = sum((Decimal(str(i.outstanding_amount)) for i in self.invoices), Decimal("0"))
        return float(total), currencies.pop(), None


def _number_key(number: str | None) -> str:
    return (number or "").strip().casefold()


class InvoiceService:
    def __init__(
        self,
        documents: DocumentService,
        bedrock: BedrockService,
        settings: Settings,
        *,
        cache: TTLCache[tuple[str, str, int], Invoice] | None = None,
        max_workers: int = 4,
        s3: S3Service | None = None,
        line_reader: Callable[[bytes], list[str] | None] = extract_lines_isolated,
    ) -> None:
        self._documents = documents
        self._bedrock = bedrock
        self._settings = settings
        # When given, an invoice that the knowledge base's text leaves incomplete is also read from the lines of its PDF
        # (read-only GetObject; the PDF is parsed in a separate process). See parse_invoice.
        self._s3 = s3
        self._line_reader = line_reader
        # Parsed invoices are reused while the S3 object (key, last-modified, size) is unchanged.
        self._cache: TTLCache[tuple[str, str, int], Invoice] = cache if cache is not None else TTLCache(60)
        self._max_workers = max_workers

    # ------------------------------------------------------------------ #
    def _read_one(self, document: DocumentMetadata) -> Invoice:
        cache_key = (document.s3_key, str(document.last_modified), document.size_bytes)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached.model_copy(deep=True)
        extracted = self._bedrock.get_extracted_document(document.s3_key)
        source = SourceReference(
            document_id=document.document_id,
            document_name=document.name,
            s3_key=document.s3_key,
            s3_uri=f"s3://{self._settings.s3_bucket_name}/{document.s3_key}",
        )
        invoice = parse_invoice(extracted, source)
        if invoice.missing_fields and self._s3 is not None:
            lines = self._pdf_lines(document.s3_key)
            if lines:
                invoice = parse_invoice(extracted, source, pdf_lines=lines)
        self._cache.set(cache_key, invoice)
        return invoice.model_copy(deep=True)

    def _pdf_lines(self, key: str) -> list[str] | None:
        """The printed lines of one stored PDF, or None. A failure here never fails the invoice: it keeps what it had."""
        try:
            data = self._s3.get_pdf_bytes(key, MAX_PDF_TEXT_BYTES) if self._s3 is not None else None
        except AppError as exc:
            logger.warning("The PDF lines of an invoice could not be read: %s", exc.code)
            return None
        if data is None:
            return None
        lines = self._line_reader(data)
        if lines is None:
            logger.warning("The PDF lines of an invoice could not be extracted")
        return lines

    def snapshot(self, listing: DocumentList | None = None) -> InvoiceSnapshot:
        """Read every invoice document. Pass an S3 listing you already have to avoid listing S3 again."""
        listing = listing if listing is not None else self._documents.list_documents()
        documents = [d for d in listing.documents if d.category == INVOICE_CATEGORY]
        snap = InvoiceSnapshot(documents_total=len(documents))
        if listing.truncated:
            snap.notes.append("The document listing hit its size limit, so some invoice documents may not be included.")
        if not documents:
            snap.notes.append(f"No PDF documents were found in the '{INVOICE_CATEGORY}' folder.")
            return snap

        errors: dict[str, AppError] = {}

        def work(document: DocumentMetadata) -> tuple[DocumentMetadata, Invoice | AppError]:
            try:
                return document, self._read_one(document)
            except AppError as exc:
                return document, exc

        with ThreadPoolExecutor(max_workers=min(self._max_workers, len(documents))) as pool:
            outcomes = list(pool.map(work, documents))

        for document, outcome in outcomes:
            if isinstance(outcome, AppError):
                errors[document.name] = outcome
                snap.failures[document.name] = outcome.message
                continue
            if outcome.invoice_number is None:
                snap.failures[document.name] = "No invoice number was found in the document."
                continue
            snap.invoices.append(outcome)

        # When every read failed for an AWS reason (credentials, permissions...), surface that error itself.
        if errors and len(errors) == len(documents):
            raise next(iter(errors.values()))

        by_number: dict[str, list[str]] = {}
        for invoice in snap.invoices:
            by_number.setdefault(_number_key(invoice.invoice_number), []).append(invoice.sources[0].document_name or "")
        snap.duplicate_numbers = {k: v for k, v in by_number.items() if len(v) > 1}

        snap.invoices.sort(key=lambda i: (_number_key(i.invoice_number)))
        for name, reason in sorted(snap.failures.items()):
            snap.notes.append(f"{name}: {reason}")
        for number, names in sorted(snap.duplicate_numbers.items()):
            snap.notes.append(f"Invoice number '{number}' appears in {len(names)} documents: {', '.join(sorted(names))}.")
        for invoice in snap.invoices:
            if invoice.missing_fields:
                snap.notes.append(f"{invoice.invoice_number}: could not extract {', '.join(invoice.missing_fields)}.")
            for warning in invoice.warnings:
                snap.notes.append(f"{invoice.invoice_number}: {warning}")
        return snap

    # ------------------------------------------------------------------ #
    def list_invoices(self) -> InvoiceList:
        snap = self.snapshot()
        return InvoiceList(
            invoices=snap.invoices, total=len(snap.invoices), retrieval_status=snap.status, notes=snap.notes
        )

    def get_invoice(self, invoice_number: str) -> Invoice:
        snap = self.snapshot()
        wanted = _number_key(invoice_number)
        matches = [i for i in snap.invoices if _number_key(i.invoice_number) == wanted]
        if len(matches) > 1:
            names = sorted(m.sources[0].document_name or "" for m in matches)
            raise Conflict(
                f"Invoice number '{invoice_number}' appears in {len(matches)} documents.",
                details={"documents": names},
            )
        if not matches:
            hint = " Some invoice documents could not be read." if snap.failures else ""
            raise NotFound(f"Invoice '{invoice_number}' was not found.{hint}", details={"unreadable_documents": sorted(snap.failures)})
        return matches[0]
