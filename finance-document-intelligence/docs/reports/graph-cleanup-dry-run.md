> **Historical.** This report was made for the first Agent Context (`ac-5c811f15419b42808e8f92eae30061f0`), which was deleted on 16 December 2026. It is kept as a record only. Run `backend/scripts/export_cleanup_plan.py` for a plan of the current context.

# Graph cleanup: dry-run report

Generated 2026-12-15 18:13:06 (UTC). **Read only: nothing was written to AWS.** Machine-readable copy: `docs/reports/graph-cleanup-dry-run.json`.

| | |
|---|---|
| Plan hash | `ce0b4d9a2117e8f654cd4945a62ffa5a2b9599a2510548fd764dd5a0186a1eb1` |
| Agent context | `ac-5c811f15419b42808e8f92eae30061f0` |
| Scope | all removed documents |
| Change sets read | 57 |
| Entities to delete | **26** |
| Entities kept | 2 |
| Blockers | none |
| Graph deletion enabled | False |
| Executable now | False |

## Is a change set held for review? (read from the policy documents)

**No.** No associated ACTIVE policy holds DIRECT_MODIFICATION change sets, so a direct change set would be applied at once.

- `system-default-curation-policy` (Review-trace-and-grounding-changes, version 1): holds DIRECT_MODIFICATION = **False**. the forbid rule holds only TRACE_ANALYSIS, ONTOLOGY_GROUNDING.

Until an associated, ACTIVE policy holds `DIRECT_MODIFICATION`, `CreateChangeSet` would apply at once and could not be inspected, so the application refuses to create one.

## Preserved (never touched)

11 ontology classes, 99 ontology properties, 1 retrieval instruction, 2 other system node(s). Datatype nodes and canonical nodes are never candidates either.

## Entities that would be deleted (26)

Each one was written only by the data-source extraction, belongs to documents that are all gone from S3, and has no relationship to a kept entity.

| # | Entity id | Name | Type | Source document | Source document id (Document node) | Reason |
|---|-----------|------|------|-----------------|------------------------------------|--------|
| 1 | `approvalRequirement:d5c4d1ad1469d8fa` | Approval Policy | Approval Requirement | POL-001_invoice_validation_and_approval_policy.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fpayment_policies%2FPOL-001_invoice_validation_and_approval_policy.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: POL-001_invoice_validation_and_approval_policy.pdf. |
| 2 | `contract:4e6c07dec1123db3` | Supplier Service Agreement | Contract | CNT-002_supplier_contract.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FCNT-002_supplier_contract.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: CNT-002_supplier_contract.pdf. |
| 3 | `contract:c1de908cbadefff6` | Finance Document Service Agreement | Contract | CNT-002_supplier_contract.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FCNT-002_supplier_contract.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: CNT-002_supplier_contract.pdf. |
| 4 | `department:1e6281fcd87c46d1` | Sudha Murty | Department | Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FGrandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf. |
| 5 | `paymentPolicy:580671a60ad40ea8` | FICTIONAL TEST DOCUMENT | Payment Policy | 03_policy_FIN-POL-2026-01.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fpayment_policies%2F03_policy_FIN-POL-2026-01.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: 03_policy_FIN-POL-2026-01.pdf. |
| 6 | `paymentPolicy:9c91f69e90eb6136` | Overdue Escalation Policy | Payment Policy | POL-002_payment_due_dates_and_overdue_escalation_policy.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fpayment_policies%2FPOL-002_payment_due_dates_and_overdue_escalation_policy.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: POL-002_payment_due_dates_and_overdue_escalation_policy.pdf. |
| 7 | `paymentPolicy:ef195bbe76a1f884` | RECONCILIATION POLICY | Payment Policy | POL-003_partial_payment_and_reconciliation_policy.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fpayment_policies%2FPOL-003_partial_payment_and_reconciliation_policy.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: POL-003_partial_payment_and_reconciliation_policy.pdf. |
| 8 | `purchaseOrder:9b7e0bffb82e43dc` | Spoons of Salt | Purchase Order | Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FGrandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf. |
| 9 | `purchaseOrder:ae53901581f68cb4` | Kingdom of Fools | Purchase Order | Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FGrandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf. |
| 10 | `purchaseOrder:f347cf6817453fb9` | Island of Statues | Purchase Order | Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FGrandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf. |
| 11 | `supplier:0aa80a829424c1a7` | Penguin Books India | Supplier | Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FGrandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf. |
| 12 | `supplier:2cc292518ff70a48` | Nova Industrial Components | Supplier | PAY-003_payment_report.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fpayment_reports%2FPAY-003_payment_report.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: PAY-003_payment_report.pdf. |
| 13 | `supplier:2da5f3911020d94d` | BluePeak Office Supplies Pvt | Supplier | 01_invoice_INV-GRAPH-201.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Finvoices%2F01_invoice_INV-GRAPH-201.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: 01_invoice_INV-GRAPH-201.pdf. |
| 14 | `supplier:3ecd33af1f94bafb` | Nova Industrial Components Pvt | Supplier | CNT-003_supplier_contract.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FCNT-003_supplier_contract.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: CNT-003_supplier_contract.pdf. |
| 15 | `supplier:6c2b797e36bc16c0` | ABC Technologies Pvt | Supplier | CNT-001_supplier_contract.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FCNT-001_supplier_contract.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: CNT-001_supplier_contract.pdf. |
| 16 | `supplier:9ffe475d947e184d` | BluePeak Office Supplies Pvt | Supplier | sample_finance_invoice_clean_noattachment.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Finvoices%2Fsample_finance_invoice_clean_noattachment.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: sample_finance_invoice_clean_noattachment.pdf. |
| 17 | `supplier:a28d32c3bfef7579` | POC Demo Supplies | Supplier | INV-TEST-2026-004_supplier_invoice_clean.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Finvoices%2FINV-TEST-2026-004_supplier_invoice_clean.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: INV-TEST-2026-004_supplier_invoice_clean.pdf. |
| 18 | `supplier:a938aa8e7652ea01` | BluePeak Office Supplies Pvt | Supplier | 02_contract_BP-CONTRACT-2026-01.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2F02_contract_BP-CONTRACT-2026-01.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: 02_contract_BP-CONTRACT-2026-01.pdf. |
| 19 | `supplier:ad0b473f0300fff3` | POC Demo Supplies Pvt | Supplier | INV-TEST-2026-004_supplier_invoice_clean.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Finvoices%2FINV-TEST-2026-004_supplier_invoice_clean.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: INV-TEST-2026-004_supplier_invoice_clean.pdf. |
| 20 | `supplier:b1933abab5f318e3` | Supplier ABC Technologies Pvt | Supplier | INV-001_supplier_invoice.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Finvoices%2FINV-001_supplier_invoice.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: INV-001_supplier_invoice.pdf. |
| 21 | `supplier:b1a7ca7f42a1e733` | BluePeak Office Supplies Pvt | Supplier | 04_payment_report_REM-GRAPH-201.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fpayment_reports%2F04_payment_report_REM-GRAPH-201.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: 04_payment_report_REM-GRAPH-201.pdf. |
| 22 | `supplier:d36434582a2a834b` | BluePeak Office Supplies Pvt | Supplier | CNT-002_supplier_contract.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fcontracts%2FCNT-002_supplier_contract.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: CNT-002_supplier_contract.pdf. |
| 23 | `supplier:d5caf88861c47942` | BluePeak Office Supplies Pvt | Supplier | INV-002_supplier_invoice.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Finvoices%2FINV-002_supplier_invoice.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: INV-002_supplier_invoice.pdf. |
| 24 | `supplier:e978d87f558059ac` | ABC Technologies Pvt | Supplier | PAY-001_payment_report.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fpayment_reports%2FPAY-001_payment_report.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: PAY-001_payment_report.pdf. |
| 25 | `supplier:f0eddca5acb87cd3` | BluePeak Office Supplies | Supplier | PAY-002_payment_report.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Fpayment_reports%2FPAY-002_payment_report.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: PAY-002_payment_report.pdf. |
| 26 | `supplier:fb10a62a7e386365` | Nova Industrial Components Pvt | Supplier | INV-003_supplier_invoice.pdf (removed) | `document:SW7YW3JPGC%3AJUP9M9R26N%3As3%3A%2F%2Ffinance-document-agent-poc-106611079163%2Ffinance-document-agent-poc%2Finvoices%2FINV-003_supplier_invoice.pdf` | only_removed_documents: Every document it came from is gone from S3, and nothing else refers to it: INV-003_supplier_invoice.pdf. |

## Entities that are kept (2)

| Entity id | Name | Type | Reason |
|-----------|------|------|--------|
| `https://ontology.context.aws.dev/api:Finance-Document-Intelligence-Agent%237d8739f5:UNKNOWN` | Finance Document Intelligence Agent | Api | protected_type: A system node (API, retrieval instruction, ontology or canonical node). Never deleted. |
| `https://ontology.context.aws.dev/retrievalInstruction:default` | https://ontology.context.aws.dev/retrievalInstruction:default | Retrieval Instruction | protected_type: A system node (API, retrieval instruction, ontology or canonical node). Never deleted. |

## Documents the history knows (19)

| Document | S3 key | State | Document node still in the graph |
|----------|--------|-------|-----------------------------------|
| 02_contract_BP-CONTRACT-2026-01.pdf | `finance-document-agent-poc/contracts/02_contract_BP-CONTRACT-2026-01.pdf` | removed | False |
| CNT-001_supplier_contract.pdf | `finance-document-agent-poc/contracts/CNT-001_supplier_contract.pdf` | removed | False |
| CNT-002_supplier_contract.pdf | `finance-document-agent-poc/contracts/CNT-002_supplier_contract.pdf` | removed | False |
| CNT-003_supplier_contract.pdf | `finance-document-agent-poc/contracts/CNT-003_supplier_contract.pdf` | removed | False |
| Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf | `finance-document-agent-poc/contracts/Grandma_s_Bag_of_Stories_by_Sudha_Murthy.pdf` | removed | False |
| 01_invoice_INV-GRAPH-201.pdf | `finance-document-agent-poc/invoices/01_invoice_INV-GRAPH-201.pdf` | removed | False |
| INV-001_supplier_invoice.pdf | `finance-document-agent-poc/invoices/INV-001_supplier_invoice.pdf` | removed | False |
| INV-002_supplier_invoice.pdf | `finance-document-agent-poc/invoices/INV-002_supplier_invoice.pdf` | removed | False |
| INV-003_supplier_invoice.pdf | `finance-document-agent-poc/invoices/INV-003_supplier_invoice.pdf` | removed | False |
| INV-TEST-2026-004_supplier_invoice_clean.pdf | `finance-document-agent-poc/invoices/INV-TEST-2026-004_supplier_invoice_clean.pdf` | removed | False |
| sample_finance_invoice_clean_noattachment.pdf | `finance-document-agent-poc/invoices/sample_finance_invoice_clean_noattachment.pdf` | removed | False |
| 03_policy_FIN-POL-2026-01.pdf | `finance-document-agent-poc/payment_policies/03_policy_FIN-POL-2026-01.pdf` | removed | False |
| POL-001_invoice_validation_and_approval_policy.pdf | `finance-document-agent-poc/payment_policies/POL-001_invoice_validation_and_approval_policy.pdf` | removed | False |
| POL-002_payment_due_dates_and_overdue_escalation_policy.pdf | `finance-document-agent-poc/payment_policies/POL-002_payment_due_dates_and_overdue_escalation_policy.pdf` | removed | False |
| POL-003_partial_payment_and_reconciliation_policy.pdf | `finance-document-agent-poc/payment_policies/POL-003_partial_payment_and_reconciliation_policy.pdf` | removed | False |
| 04_payment_report_REM-GRAPH-201.pdf | `finance-document-agent-poc/payment_reports/04_payment_report_REM-GRAPH-201.pdf` | removed | False |
| PAY-001_payment_report.pdf | `finance-document-agent-poc/payment_reports/PAY-001_payment_report.pdf` | removed | False |
| PAY-002_payment_report.pdf | `finance-document-agent-poc/payment_reports/PAY-002_payment_report.pdf` | removed | False |
| PAY-003_payment_report.pdf | `finance-document-agent-poc/payment_reports/PAY-003_payment_report.pdf` | removed | False |
