"""Expected values for the existing POC dataset, used ONLY by the integration tests.

The original dataset is 12 synthetic PDFs: 3 contracts, 3 invoices, 3 payment policies and 3 payment reports. Their
values were read from those PDFs in S3 during Milestone 2 and re-confirmed in Milestone 3. They are the yardstick the
live pipeline is measured against. They are not used by the application, which reads
everything from AWS. If someone edits the PDFs or re-extracts the Agent Context, these tests are
supposed to fail, and this file is where the new truth is recorded.

The documents are synthetic ("SYNTHETIC POC DATA - NOT A REAL FINANCIAL RECORD" on every page).

The 13th document, added after the original 12, is the test invoice INV-TEST-2026-004 (fictional). It was uploaded on
13 December 2026 and ingested by the Knowledge Base the same day. Its values below were read from the real extraction
(one read-only GetDocumentContent call).
Its header and totals are running text. The knowledge base joins its last lines, so its payment status has no end
marker in that text ("Payment Status Pending approval This is a fictional invoice ..."). The PDF itself prints the status
on a line of its own, and the parser reads it from the PDF's lines (see app/utils/pdf_text.py), so it is complete.

The 14th document, the fictional demo invoice INV-DEMO-2026-105 (sample_finance_invoice_clean_noattachment.pdf), was
uploaded through the application's upload screen on 14 December 2026 and ingested the same day. Its values below were
read from the real extraction (read-only GetDocumentContent) and are recorded in
tests/fixtures/invoice_inv_demo_2026_105_extraction.json. Its totals are a 2-column table and its supplier and status are
colon-labelled text. Its supplier name is the same as INV-002's but its supplier ID is different, so the supplier count
(by ID) is 5. Its payment terms ("Net 30") end the text block with nothing after them, so they are not read.

Four more fictional documents were uploaded through the application on 14 December 2026: the invoice INV-GRAPH-201
(01_invoice_INV-GRAPH-201.pdf), a contract, a policy and a payment report (one per folder). The invoice's amounts are plain
numbers in a table whose column header is "Amount (USD)": the currency is read from that header. Its purchase order, status
and terms are followed by labels the parser does not know, so they come from the PDF's printed lines.
"""

DOCUMENT_COUNT = 18
CATEGORIES = {"contracts": 4, "invoices": 6, "payment_policies": 4, "payment_reports": 4}

INVOICES = {
    "INV-001": {
        "supplier": "ABC Technologies Pvt. Ltd.", "supplier_id": "SUP-001", "purchase_order_number": "PO-1001",
        "invoice_date": "10 Nov 2026", "due_date": "10 Dec 2026", "payment_terms": "Net 30 days",
        "amount": 15000.0, "currency": "USD", "amount_paid": 0.0, "outstanding_amount": 15000.0,
        "payment_status": "Pending approval for payment",
    },
    "INV-002": {
        "supplier": "BluePeak Office Supplies Pvt. Ltd.", "supplier_id": "SUP-002", "purchase_order_number": "PO-1002",
        "invoice_date": "20 Nov 2026", "due_date": "05 Dec 2026", "payment_terms": "Net 15 days",
        "amount": 4200.0, "currency": "USD", "amount_paid": 2000.0, "outstanding_amount": 2200.0,
        "payment_status": "Partially paid; balance overdue",
    },
    "INV-003": {
        "supplier": "Nova Industrial Components Pvt. Ltd.", "supplier_id": "SUP-003", "purchase_order_number": "PO-1003",
        "invoice_date": "25 Oct 2026", "due_date": "09 Dec 2026", "payment_terms": "Net 45 days",
        "amount": 9800.0, "currency": "USD", "amount_paid": 9800.0, "outstanding_amount": 0.0,
        "payment_status": "Paid in full",
    },
    "INV-TEST-2026-004": {
        "supplier": "POC Demo Supplies Pvt. Ltd.", "supplier_id": "SUP-TEST-004", "purchase_order_number": "PO-TEST-004",
        "invoice_date": "13 Dec 2026", "due_date": "12 Jan 2027", "payment_terms": "Net 30 days",
        "amount": 2450.0, "currency": "USD", "amount_paid": 0.0, "outstanding_amount": 2450.0,
        "payment_status": "Pending approval",  # read from its own printed line of the PDF
    },
    "INV-DEMO-2026-105": {
        "supplier": "BluePeak Office Supplies Pvt. Ltd.", "supplier_id": "SUP-DEMO-105", "purchase_order_number": "PO-DEMO-105",
        "invoice_date": "14 December 2026", "due_date": "13 January 2027", "payment_terms": None,  # "Net 30" ends the text block
        "amount": 825.0, "currency": "USD", "amount_paid": 200.0, "outstanding_amount": 625.0,
        "payment_status": "Partially Paid",
    },
    "INV-GRAPH-201": {
        "supplier": "BluePeak Office Supplies Pvt. Ltd.", "supplier_id": "SUP-GRAPH-201", "purchase_order_number": "PO-GRAPH-201",
        "invoice_date": "14 December 2026", "due_date": "13 January 2027", "payment_terms": "Net 30",
        "amount": 825.0, "currency": "USD", "amount_paid": 200.0, "outstanding_amount": 625.0,
        "payment_status": "Partially Paid",
    },
}
# The source PDF of each invoice. The original files are named after their invoice number; the uploaded demo invoice is not.
INVOICE_DOCUMENT_NAMES = {"INV-DEMO-2026-105": "sample_finance_invoice_clean_noattachment.pdf", "INV-GRAPH-201": "01_invoice_INV-GRAPH-201.pdf"}

# Fields the parser cannot read, by invoice. Every other invoice has none.
INVOICE_MISSING_FIELDS: dict[str, list[str]] = {}
INVOICES_RETRIEVAL_STATUS = "complete"  # every invoice has every field
INVOICE_NOTES: list[str] = []
TOTAL_OUTSTANDING = 20900.0  # 15,000.00 + 2,200.00 + 0.00 + 2,450.00 + 625.00 + 625.00
SUPPLIER_COUNT = 6  # by supplier ID: SUP-001, SUP-002, SUP-003, SUP-TEST-004, SUP-DEMO-105, SUP-GRAPH-201

# AWS Context graph, as extracted when verified. The 7 ontology types below have no entities.
ONTOLOGY_NODE_TYPES = 11
EMPTY_ONTOLOGY_TYPES = {"Approval", "Department", "Invoice", "Invoice Line Item", "Payment Report", "Payment Term", "Purchase Order"}
GRAPH_DOCUMENT_NODES = 18
