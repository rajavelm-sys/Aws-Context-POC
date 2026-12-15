"""Invoice models.

Every business field is optional. A field that could not be extracted from the
documents is ``null`` and its name is listed in ``missing_fields``. Values are
never inferred or invented.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.document import SourceReference

RetrievalStatus = Literal["complete", "partial", "unavailable"]


class Invoice(BaseModel):
    invoice_number: str | None = None
    supplier: str | None = None
    supplier_id: str | None = None
    invoice_date: str | None = Field(default=None, description="As written in the document.")
    due_date: str | None = Field(default=None, description="As written in the document.")
    purchase_order_number: str | None = None
    payment_terms: str | None = None
    amount: float | None = Field(default=None, description="Invoice total ('Total due') as written.")
    currency: str | None = None
    amount_paid: float | None = None
    payment_status: str | None = Field(default=None, description="The status text written in the document.")
    outstanding_amount: float | None = None
    sources: list[SourceReference] = Field(
        default_factory=list, description="Documents the values were extracted from."
    )
    missing_fields: list[str] = Field(
        default_factory=list,
        description="Fields (invoice_number, supplier, invoice_date, due_date, purchase_order_number, "
        "amount, currency, payment_status, outstanding_amount) that could not be extracted.",
    )
    warnings: list[str] = Field(
        default_factory=list, description="Consistency problems found in the extracted values."
    )


class InvoiceList(BaseModel):
    invoices: list[Invoice]
    total: int
    retrieval_status: RetrievalStatus = Field(
        description="complete: every invoice document was read in full. partial: something is missing, "
        "failed or inconsistent. unavailable: no invoice could be extracted."
    )
    notes: list[str] = Field(default_factory=list, description="Caveats about completeness or duplicates.")
