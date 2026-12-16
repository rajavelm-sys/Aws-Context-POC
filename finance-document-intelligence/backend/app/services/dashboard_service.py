"""Dashboard aggregation.

Combines the S3 document listing with the invoices read from the knowledge base. Every metric is
either ``available`` with a value, or ``unavailable`` with a reason. Nothing is estimated and
nothing defaults to zero.

If the S3 listing itself fails, the endpoint fails with the translated AWS error (so the UI shows
the real problem) instead of returning a page of "unavailable" metrics.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timezone

from app.schemas.dashboard import CategoryCount, DashboardOverview, Metric
from app.services.categories import label_for
from app.services.document_service import DocumentService
from app.services.invoice_service import INVOICE_CATEGORY, InvoiceService, InvoiceSnapshot
from app.utils.exceptions import AppError

logger = logging.getLogger("finance_intelligence.dashboard")

RECENT_DOCUMENT_COUNT = 5


def unavailable(reason: str, unit: str | None = None) -> Metric:
    return Metric(status="unavailable", value=None, unit=unit, reason=reason)


class DashboardService:
    def __init__(self, documents: DocumentService, invoices: InvoiceService) -> None:
        self._documents = documents
        self._invoices = invoices

    def overview(self) -> DashboardOverview:
        listing = self._documents.list_documents()  # raises when S3 cannot be read
        documents = listing.documents
        notes: list[str] = []

        counts = Counter(d.category for d in documents)
        categories = [CategoryCount(category=name, count=counts[name], label=label_for(name)) for name in sorted(counts)]
        recent = sorted(documents, key=lambda d: d.last_modified or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

        if listing.truncated:
            total = unavailable("The document listing hit its size limit, so the count would be too low.")
        else:
            total = Metric(status="available", value=len(documents), unit="documents")

        snapshot: InvoiceSnapshot | None = None
        invoice_problem: str | None = None
        if not any(d.category == INVOICE_CATEGORY for d in documents):
            invoice_problem = f"There are no documents in the '{INVOICE_CATEGORY}' folder."
        else:
            try:
                snapshot = self._invoices.snapshot(listing)  # reuse the listing: one S3 call per overview
            except AppError as exc:
                logger.warning("Invoice data unavailable for the dashboard: %s", exc.message)
                invoice_problem = f"Invoice documents could not be read ({exc.message})"

        if snapshot is None:
            reason = invoice_problem or "Invoice documents could not be read."
            invoice_count = supplier_count = unavailable(reason)
            outstanding = unavailable(reason)
        else:
            invoice_count = self._invoice_count(snapshot)
            supplier_count = self._supplier_count(snapshot)
            total_outstanding, currency, why = snapshot.outstanding_total()
            outstanding = (
                Metric(status="available", value=total_outstanding, unit=currency)
                if total_outstanding is not None
                else unavailable(f"Not calculated: {why}.")
            )
            notes.extend(snapshot.notes)
            notes.append(
                "Invoice figures come from the knowledge base's last ingestion of each PDF; "
                "re-sync the data source after changing a document."
            )

        return DashboardOverview(
            generated_at=datetime.now(timezone.utc),
            total_documents=total,
            categories=categories,
            invoice_count=invoice_count,
            supplier_count=supplier_count,
            outstanding_amount=outstanding,
            recent_documents=recent[:RECENT_DOCUMENT_COUNT],
            notes=notes,
        )

    # ------------------------------------------------------------------ #
    @staticmethod
    def _invoice_count(snapshot: InvoiceSnapshot) -> Metric:
        if snapshot.failures or not snapshot.invoices:
            read = len(snapshot.invoices)
            return unavailable(f"Only {read} of {snapshot.documents_total} invoice documents could be read as invoices.")
        return Metric(status="available", value=len(snapshot.invoices), unit="invoices")

    @staticmethod
    def _supplier_count(snapshot: InvoiceSnapshot) -> Metric:
        if snapshot.failures or not snapshot.invoices:
            return unavailable("Not every invoice document could be read.")
        missing = [i for i in snapshot.invoices if not i.supplier_id]
        if missing:
            return unavailable(f"{len(missing)} invoice(s) have no supplier ID, so suppliers cannot be counted reliably.")
        return Metric(status="available", value=len({i.supplier_id for i in snapshot.invoices}), unit="suppliers")
