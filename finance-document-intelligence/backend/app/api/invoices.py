"""Invoice endpoints.

Invoice data is extracted from the real documents through the Bedrock Knowledge Base. Fields that
cannot be extracted are null and listed in ``missing_fields``.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.dependencies import InvoiceServiceDep
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.invoice import Invoice, InvoiceList
from app.utils.validators import validate_invoice_number

router = APIRouter(prefix="/invoices", tags=["Invoices"])


@router.get(
    "",
    response_model=InvoiceList,
    summary="Invoices found in the Knowledge Base",
    responses=ERROR_RESPONSES,
)
def list_invoices(service: InvoiceServiceDep) -> InvoiceList:
    return service.list_invoices()


# ":path" lets an invoice number contain "/" (for example INV/2024/001).
@router.get(
    "/{invoice_number:path}",
    response_model=Invoice,
    summary="Details of one invoice",
    responses=ERROR_RESPONSES,
)
def get_invoice(invoice_number: str, service: InvoiceServiceDep) -> Invoice:
    return service.get_invoice(validate_invoice_number(invoice_number))
