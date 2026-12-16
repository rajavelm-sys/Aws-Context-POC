# 04. API Documentation

Base URL: `http://127.0.0.1:8000`. Interactive documentation (Swagger UI): `http://127.0.0.1:8000/docs`.
Machine-readable schema: `/openapi.json`.

> Every endpoint below is implemented and was run against the real AWS resources. The frontend uses six of them
> (health, overview, documents, preview, graph, ask); `npm run contract` checks that the frontend and this API agree.
> The examples are real responses captured from the running API (the documents are synthetic test data).
> The live checks are repeatable with `python -m pytest -m integration`.

## Conventions

- JSON in and out. Every endpoint is read-only (`GET`), except `POST /api/assistant/ask`, which sends a question
  and changes nothing, `POST /api/documents/upload`, which stores one new PDF in S3, and `POST /api/documents/{document_id}/ingest`, which starts a Knowledge Base ingestion job. Neither changes anything that exists.
- A field that cannot be extracted is `null`. It is never estimated.
- Ids: `document_id` is an opaque, URL-safe string (the base64url of the S3 key). Never build one by hand.
- Every error uses one envelope:

```json
{
  "error": {
    "code": "aws_access_denied",
    "message": "Access denied for AWS operation 'Retrieve'. Missing permission: bedrock:Retrieve.",
    "details": { "operation": "Retrieve", "aws_error_code": "AccessDeniedException", "missing_permission": "bedrock:Retrieve" }
  }
}
```

| HTTP | `code` | Meaning |
|------|--------|---------|
| 400 / 422 | `validation_error` | Invalid input. For 422, `details.problems` lists each field |
| 403 | `aws_access_denied` | The AWS identity lacks a permission. `details.operation` and `details.missing_permission`. When AWS itself names the action the message says "Missing permission"; when it does not (S3 usually answers "Access Denied" only) the message says "Permission normally required" and gives the action that operation needs |
| 404 | `not_found`, `http_404` | The document or invoice does not exist, or the route is unknown |
| 405 | `http_405` | Method not allowed |
| 409 | `conflict` | The data is ambiguous, for example an invoice number found in two documents (`details.documents`) |
| 403 | `host_not_allowed`, `origin_not_allowed`, `client_not_allowed` | The request was refused before any route ran because it is not from this machine: the `Host` header is not `localhost`, `127.0.0.1` or `[::1]`; the `Origin` header is not a configured frontend origin (including `null`); or the connected client is not a loopback address or the request carries a forwarding header (`X-Forwarded-For`, `Forwarded`, `X-Real-IP` ...). The message never repeats the refused value |
| 429 | `rate_limited` | This application's own limit was reached (assistant, upload or ingestion requests per minute). `details.retry_after_seconds` and the `Retry-After` header say when to try again |
| 429 | `upload_busy` | `UPLOAD_MAX_CONCURRENT` uploads are already being received. Nothing was read; `Retry-After` is 5 |
| 429 | `aws_throttled` | AWS throttled the request |
| 502 | `aws_service_error` | AWS returned another error, or a stream ended without a result. The message gives the AWS error code only; AWS's own wording is written to the backend log, not returned |
| 503 | `aws_credentials_unavailable` | AWS credentials are missing, invalid or expired. Run `aws login` and restart the backend |
| 504 | `aws_timeout` | An AWS call timed out |
| 500 | `internal_error` | Unexpected failure. Details are only in the backend log |

Every response carries an `X-Request-ID` header. A client may send its own (8 to 64 characters from `A-Z a-z 0-9 . _ -`); anything else is replaced by a new id. The same id appears as `request_id=...` in every backend log line of that request, and each `/api` request is logged once as `request method=... path=... status=... duration_ms=...` (no query string, headers or bodies).

Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`, and every `/api` response also `Cache-Control: no-store`. `account_id` in `/api/health` is masked to its last four digits (`********9163`); note that this project's bucket name, which `aws_configuration.s3_bucket` returns, itself contains the account number.

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/live` | Liveness: the process answers. No AWS call (use it for a quick "is the backend up") |
| GET | `/api/health` | API status, configuration, live AWS availability |
| GET | `/api/dashboard/overview` | Overview metrics |
| GET | `/api/documents` | List the PDFs in the configured S3 prefix |
| GET | `/api/documents/upload/options` | Document categories, accepted file types and size limit for an upload |
| POST | `/api/documents/upload` | Upload a new PDF to one of the categories (the body is the file) |
| POST | `/api/documents/{document_id}/ingest` | Start Knowledge Base ingestion of an uploaded document |
| GET | `/api/documents/{document_id}/ingestion-status` | Ingestion status of one document, from what AWS reports now |
| GET | `/api/documents/deletion-options` | Whether deleting documents is switched on, and the bucket and prefix it would delete from |
| POST | `/api/documents/{document_id}/deletions` | Permanently delete one document (the body is only the typed file name). `403 deletion_disabled` unless switched on |
| GET | `/api/documents/deletions/{operation_id}` | Status of one deletion: S3, Knowledge Base and AWS Context steps, errors, audit trail |
| POST | `/api/documents/deletions/{operation_id}/retry` | Retry the failed Knowledge Base or Context step (never S3) |
| GET | `/api/documents/{document_id}` | Document metadata |
| GET | `/api/documents/{document_id}/preview` | Short-lived presigned PDF URL |
| GET | `/api/invoices` | Invoices extracted from the documents |
| GET | `/api/invoices/{invoice_number}` | One invoice |
| POST | `/api/assistant/ask` | Question answering with citations |
| GET | `/api/graph` | AWS Context entities and relationships |

### GET /api/health

Query: `refresh=true` forces new AWS checks (otherwise the AWS part is cached for 30 seconds).

Four cheap read-only calls run in parallel: caller identity, a one-key S3 listing, the knowledge base status and the
agent context status. The endpoint answers `200` even when AWS has a problem. The problem is reported in the body and
`status` becomes `degraded`. It never returns credentials.

```json
{
  "status": "ok",
  "service": "finance-document-intelligence",
  "version": "0.1.0",
  "region": "us-east-1",
  "aws_configuration": {
    "status": "complete",
    "s3_bucket": "finance-document-agent-poc-106611079163",
    "s3_prefix": "finance-document-agent-poc/",
    "knowledge_base_id": "SW7YW3JPGC",
    "data_source_id": "JUP9M9R26N",
    "agent_context_id": "ac-d318c6d551fd4834a2fc66c68cea1c24",
    "context_connection": "finance-document-connection"
  },
  "aws": {
    "status": "ok",
    "account_id": "********9163",
    "services": {
      "credentials":   { "status": "ok", "detail": "credentials are valid", "latency_ms": 1717 },
      "s3":            { "status": "ok", "detail": "bucket and prefix are readable", "latency_ms": 1500 },
      "knowledge_base":{ "status": "ok", "detail": "MANAGED knowledge base, ACTIVE", "latency_ms": 1515 },
      "agent_context": { "status": "ok", "detail": "agent context ACTIVE", "latency_ms": 1515 }
    },
    "checked_at": "2026-12-11T09:02:41.778272Z",
    "cached": false
  },
  "timestamp": "2026-12-11T09:02:41.778272Z"
}
```

When a check fails: `{ "status": "error", "error_code": "aws_credentials_unavailable", "detail": "AWS credentials are invalid or have expired. Run 'aws login' ..." }`.

### GET /api/documents

Lists the PDFs under the configured prefix (folder markers and non-PDF objects are skipped). `category` is the first
folder under the prefix, or `uncategorized`. Sorted by category, then name.

```json
{
  "documents": [
    {
      "document_id": "ZmluYW5jZS1kb2N1bWVudC1hZ2VudC1wb2MvaW52b2ljZXMvSU5WLTAwMl9zdXBwbGllcl9pbnZvaWNlLnBkZg",
      "name": "INV-002_supplier_invoice.pdf",
      "s3_key": "finance-document-agent-poc/invoices/INV-002_supplier_invoice.pdf",
      "category": "invoices",
      "file_type": "pdf",
      "size_bytes": 2835,
      "last_modified": "2026-12-09T06:54:33Z"
    }
  ],
  "total": 13,
  "prefix": "finance-document-agent-poc/",
  "truncated": false
}
```

`truncated` is `true` when the prefix held more than 5000 objects. Only 18 PDFs exist today.

### GET /api/documents/upload/options and POST /api/documents/upload

`GET` returns what the upload form needs:
`{"categories": ["invoices", "contracts", ...], "category_options": [{"id": "invoices", "label": "Invoice", "has_documents": false, "predefined": true}, ...], "accepted_extensions": [".pdf"], "accepted_content_types": ["application/pdf"], "max_bytes": 10485760}`.
There is no category table: a category is the S3 folder directly under the prefix, and its `id` is the folder name and the value of
`category` in the upload request. `category_options` is the finance catalogue (`app/services/categories.py`) in display order,
followed by any other folder that already holds a PDF: `invoices` Invoice, `contracts` Supplier Contract, `payment_reports` Payment
Report, `payment_policies` Payment Policy. All four are folders that already existed, so nothing is duplicated. The list is computed on each request, never stored, so a restart cannot add
a category twice. It is complete even when the bucket holds no document: the dropdown used to be built from the folders that held a
PDF, and so was empty once every document had been deleted. Only these ids are accepted; any other value is a
`400 validation_error` that lists the allowed ids. If S3 cannot be read the answer is the standard error, not an empty list.
Documents and the overview carry the display name too (`category_label`, `label`).

`POST /api/documents/upload?category=invoices&filename=INV-004.pdf` takes the **file itself as the request body**
(`Content-Type: application/pdf`). There is no multipart form. The limit is `UPLOAD_MAX_BYTES` (default 10 MB) and is
enforced while the body is read.

```powershell
$file = "C:\path\to\INV-004.pdf"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/documents/upload?category=invoices&filename=INV-004.pdf" `
  -ContentType "application/pdf" -InFile $file
```

Before anything is written the backend checks the name (no path, no control characters, `.pdf` only; other characters
become `_`), the content (the first bytes are a PDF header, the end-of-file marker is present, and the PDF **structure** has no
JavaScript, launch action, embedded file or attachment, RichMedia or XFA form; see below), the category (it must be one of the ids above) and duplicates (the name is free, and the MD5 of the content is
not the ETag of an existing document). The upload is conditional (`If-None-Match: *`) and carries a SHA-256 that S3
verifies. The response is sent only after a `HeadObject` confirms the stored size and checksum:

```json
{ "document": { "document_id": "...", "name": "INV-004.pdf", "s3_key": "finance-document-agent-poc/invoices/INV-004.pdf",
                "category": "invoices", "file_type": "pdf", "size_bytes": 2809, "last_modified": "..." },
  "status": "UPLOADED", "sha256": "...", "message": "The document is stored in S3. It is not searchable or in the graph until it has been ingested." }
```

`UPLOADED` is the only status this endpoint reports. The document is **not** searchable and **not** in the graph yet:
that needs the ingestion step below. Refusals use the standard error envelope:
`400 validation_error` (bad name, bad or cut-off PDF, unknown folder, empty body), `409 conflict` (`details.reason` is
`name_exists` or `same_content`), `413 payload_too_large`, `415 unsupported_media_type` (not a PDF, wrong
`Content-Type`, or a PDF with active content), `403 aws_access_denied` (names `s3:PutObject`).
**How the PDF is checked.** The PDF is read with `pypdf` (`app/utils/pdf_inspector.py`) and only the dictionaries it
defines are examined: the keys and the name values, never text, strings or stream content. So an invoice that merely
*mentions* `/JavaScript` is accepted, while a script written as `/J#61vaScript`, kept in a compressed object stream, or
added by a later revision of the file (an incremental update, as signing tools do) is found. What is refused:

| Finding | What it is in the PDF |
|---|---|
| `JavaScript` | an action with `/S /JavaScript`, any `/JS` entry, a `/JavaScript` name tree |
| `Launch action` | `/S /Launch` |
| `embedded file`, `file attachment` | `/EF`, `/EmbeddedFiles`, `/Type /EmbeddedFile`, annotations of subtype `/FileAttachment` |
| `RichMedia` | `/Subtype /RichMedia`, `/RichMediaContent`, `/RichMediaSettings` |
| `XFA form` | an `/XFA` entry |

A refusal is `415` with `details.findings` (for example `{"embedded file": ["Content Credentials"]}`) and a message that
names what was found. Some tools add a **Content Credentials (C2PA)** manifest to a PDF as an embedded file: such a PDF is
refused, correctly, and has to be exported or printed again without it.

The check **fails closed**. A PDF that is encrypted, damaged, too deeply nested, has more than 50,000 objects, or makes
`pypdf` drop or warn about anything it could not read, is refused with `400 validation_error`
(`details.reason: pdf_inspection_failed`). One benign `pypdf` warning is allowed: "Xref table not zero-indexed", which
every incremental update causes. Because `pypdf` has had denial-of-service advisories for crafted files, the check runs in a
**separate process** (`python -I`, no AWS environment variables, killed after `PDF_INSPECTION_TIMEOUT_SECONDS` = 15 s), so a
hostile file cannot hang or crash the API.

This is not a malware scan: it does not look inside images or fonts, and it does not know about vulnerabilities in a PDF
viewer. It does not limit memory (see the limitations in `docs/05_Implementation_Guide.md`).

### POST /api/documents/{document_id}/ingest and GET /api/documents/{document_id}/ingestion-status

After an upload, `POST /api/documents/{document_id}/ingest` starts a Knowledge Base ingestion job for the existing data
source. It does not wait for the job. The status is then worked out from what AWS reports each time it is asked
(there is no database), so it survives a restart of the backend:

```powershell
$id = "<document_id from the upload response>"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/documents/$id/ingest"
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/documents/$id/ingestion-status"
```

```json
{ "document": { "...": "..." }, "status": "INGESTION_IN_PROGRESS", "ingestion_job_id": "ABCDEFGHIJ",
  "ingestion_job_status": "IN_PROGRESS", "knowledge_base_document_status": null,
  "started_by_this_request": true, "attached_to_running_job": false, "reason": null,
  "message": "The Knowledge Base is ingesting the documents.", "failure_reasons": [],
  "statistics": { "numberOfDocumentsScanned": 13 }, "started_at": "...", "updated_at": "...", "poll_after_seconds": 10 }
```

| `status` | Meaning |
|---|---|
| `UPLOADED` | In S3, not ingested yet (nothing to follow). `reason: ingestion_busy` when a job that started before the upload is running. |
| `INGESTION_IN_PROGRESS` | A job that can include the document is running, or it completed and the document is still being indexed (`reason: waiting_for_index`). |
| `INGESTION_COMPLETED` | **Only** when `ListKnowledgeBaseDocuments` lists this document (matched by its S3 URI) as `INDEXED`. A started or completed job is not enough. |
| `CONTEXT_PROCESSING` | `GET` only. Indexed, but no Document node for this S3 URI is in AWS Context yet (`reason: waiting_for_context`, poll after 10 s), or Context could not be checked just now (`reason: context_check_unavailable`, poll after 30 s). |
| `CONTEXT_EXTRACTING` | `GET` only. The Document node is in the graph, but no entity or relationship is connected to it yet, or a change set is still being processed (`reason: extracting_entities`, poll after 10 s; `extraction_check_unavailable` after a temporary AWS error). |
| `GRAPH_UPDATED` | `GET` only. `SearchAgentContext`, filtered by node type `AWS::BEDROCK_KNOWLEDGE_BASE::DOCUMENT`, returned a node whose `properties.bedrockDocument` equals `<knowledge base id>:<data source id>:s3://<bucket>/<key>` exactly (`context_node_id`), and `TraverseAgentContext` shows what was extracted from it: `entities_extracted` and `relationships_extracted`. Both 0 (`reason: no_entities_extracted`) means nothing was extracted and nothing is still being processed. |
| `FAILED` | `reason` is `ingestion_failed`, `ingestion_stopped`, `ingestion_timeout`, `document_not_indexed` or `document_failed`; once indexed also `context_not_ready` (the Agent Context does not exist, is not ACTIVE, is in another region or has no ACTIVE connection: `message` says which and what to do; reported at once, not after the wait), `context_not_updated` (no matching node within the wait) or `context_check_failed` (Context could not be checked for the whole wait). `failure_reasons` carries what AWS said. `POST .../ingest` again retries. |

Extra fields: `document_id`; `ingestion_status` (the Knowledge Base part: equal to `status` until the document is indexed, then
`INGESTION_COMPLETED`); `context_status` (`null` before indexing, then `PROCESSING`, `EXTRACTING`, `COMPLETED` or `FAILED`); `error_code`
and `error_message` (set only when `status` is `FAILED`, equal to `reason` and `message`); `context_node_id`.

Context check: it runs only on `GET`, after the document is `INDEXED`. The wait is `CONTEXT_VERIFICATION_TIMEOUT_SECONDS`
(default 600, 30 to 3600; AWS Context once took 13 minutes, so 1800 is safer), measured with a monotonic clock from the first time this backend saw the document indexed, so a
backend restart restarts the wait. A throttled, timed-out or 5xx answer is never read as "node missing": the status stays
`CONTEXT_PROCESSING` until the wait ends, then `FAILED` / `context_check_failed`. A `ValidationException`, access, credential
or not-found error is returned as the standard error. A node that appears after a timeout still turns the status to
`GRAPH_UPDATED`. A found node is cached for 5 minutes and a clean "not found" for 5 seconds; errors are never cached.

Behaviour of `POST`:

- **Already indexed:** nothing is started, `200`, status `INGESTION_COMPLETED`.
- **A job that started after the upload is running:** that job is followed (`attached_to_running_job: true`); no second job is started.
- **A job that started before the upload is running:** it cannot include the document and only one job can run at a time, so the answer is `409` with `details.reason: ingestion_busy`, the running `ingestion_job_id` and `retry_after_seconds`.
- **A job just completed and the document is still being indexed:** no new job (`202`, in progress).
- **Otherwise:** `StartIngestionJob`, `202`, the job id. A `ConflictException` from AWS (a job started elsewhere in the meantime) is handled the same way as the two cases above.

Polling: ask again after `poll_after_seconds` (10 s). `poll_after_seconds` is `null` when the status is final. A job running
longer than `INGESTION_TIMEOUT_SECONDS` (default 900) is reported `FAILED` / `ingestion_timeout`; the job itself is not
stopped. After a job completes the document gets `INDEXING_GRACE_SECONDS` (default 120) to appear as `INDEXED`, then it is
`FAILED` / `document_not_indexed`. `POST .../ingest` for an indexed document still answers `INGESTION_COMPLETED` (it does not check Context). Errors use the standard envelope: `400` (bad document or job id), `404` (document or job
not found), `403` (names the IAM action), `429`, `502`, `503` (expired credentials: `aws sso login`, restart the backend).
### Document deletion: `/api/documents/deletion-options`, `/api/documents/{document_id}/deletions`, `/api/documents/deletions/{operation_id}`
Off unless the backend runs with `DOCUMENT_DELETION_ENABLED=true`; see `docs/03_AWS_Configuration.md`, "Document deletion".

- `GET /api/documents/deletion-options` answers `{ "enabled": false, "s3_bucket": "...", "s3_prefix": "...", "confirmation": "..." }`.
- `POST /api/documents/{document_id}/deletions` takes `{ "confirm_name": "<the file name>" }` and nothing else (an extra field such as a bucket or a key is a `422`).
  The key comes from the document id, which must decode to a PDF inside the configured prefix; the bucket comes from the configuration.
  `400` for an invalid id or a name that does not match, `404` when the object does not exist, `403 deletion_disabled`, `409` while a deletion of that document is running.
  It answers `202` with the queued operation.
- `GET /api/documents/deletions/{operation_id}` answers the operation: `status` (`pending`, `deleting_from_s3`, `s3_deleted`, `knowledge_base_syncing`,
  `knowledge_base_updated`, `context_updating`, `completed`, `partially_completed`, `failed`), the three steps (`s3`, `knowledge_base`, `context`), `error`,
  `can_retry`, `retry_step`, `retry_count`, `started_at`, `completed_at` and `history` (the audit trail). `context.status` is `verified` when the Document node
  is gone from the graph and `pending_reconciliation` when it is still there; `context.orphan_candidates` lists entities for a person to review.
- `POST /api/documents/deletions/{operation_id}/retry` runs the failed Knowledge Base or Context step again. `409` when S3 is not recorded as deleted, when
  there is nothing to retry, or when the operation is running. It never calls S3.
### GET /api/documents/{document_id}

Returns one document's metadata in the shape above (read with `HeadObject`). `400` for a malformed id or one that decodes
outside the configured prefix, `404` when the object does not exist.

### GET /api/documents/{document_id}/preview

Checks the object exists, then returns a SigV4 presigned `GET` URL for it. The response carries `Cache-Control: no-store`.
The URL makes the browser show the PDF inline (`response-content-type=application/pdf`,
`response-content-disposition=inline`), so it works in an `<iframe>`.

```json
{
  "document_id": "ZmluYW5jZS1kb2N1bWVudC1hZ2VudC1wb2MvaW52b2ljZXMvSU5WLTAwMl9zdXBwbGllcl9pbnZvaWNlLnBkZg",
  "url": "https://finance-document-agent-poc-106611079163.s3.amazonaws.com/finance-document-agent-poc/invoices/INV-002_supplier_invoice.pdf?...X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires=300&...",
  "expires_in_seconds": 300,
  "expires_at": "2026-12-11T09:07:42.818553Z"
}
```

Treat the URL like a password. It opens exactly this one document (another document's URL, an altered signature, or the
bare object URL all return 403 from S3). It is signed with the current temporary AWS credentials, so it stops working
when they expire, even inside the 5 minutes. Request a new URL when the preview fails.

### GET /api/invoices and GET /api/invoices/{invoice_number}

Invoices are discovered from the S3 folder `invoices` and read from the knowledge base's parsed version of each PDF
(`GetDocumentContent`, EXTRACTED), by their printed labels. Nothing is calculated or guessed.

**Two layouts are read.** The knowledge base does not always return an invoice the same way:

1. **A `Field | Value` header table** (all 12 synthetic documents). Read by label, case-insensitively. This is unchanged and
   always comes first.
2. **A header and totals as running text** (a newly uploaded invoice, `INV-TEST-2026-004`: `Invoice Number INV-TEST-2026-004
   Invoice Date 13 Dec 2026 Supplier ID SUP-TEST-004 ...`). For a field that the tables and the "Current status: ... Amount
   paid: ... Outstanding balance: ..." block did **not** provide, an explicitly labelled value is read from the text. The text
   never replaces a value that a table gave, and it is not even consulted for a field that is already filled.
3. **A totals table without a header plus colon-labelled text** (the demo invoice `INV-DEMO-2026-105`: a 2-column table
   `Subtotal | USD 750.00`, `Total Invoice Amount | USD 825.00`, `Amount Paid | USD 200.00`, `Outstanding Amount | USD 625.00`;
   `Supplier: ... Supplier ID: ...` and `Payment Status: ... Bank Reference: ...` as text). `Amount Paid`, `Outstanding Amount`
   and `Outstanding Balance` rows are read like the total row; the status block still wins over them, a row that is not a
   readable amount gives a warning and is not looked for again in the text, and `Subtotal` or `Tax` is never a total.
   An amount cell that names no currency (`825.00`) takes the currency printed in its column header when the header ends
   in a bracketed three-letter code (`Amount (USD)`, as in `INV-GRAPH-201`). A currency written in the cell wins; a header
   without such a code (`Amount`, `Amount USD`, `Amount (usd)`) gives no currency, and the field stays missing.

The strict rules of the text reading, so that nothing is guessed:

| Rule | Why |
|---|---|
| Labels are fixed and matched exactly as printed, in Title Case: `Invoice Number`, `Invoice No.`, `Invoice ID`, `Supplier ID`, `Vendor ID`, `Supplier Name`, `Vendor Name`, `Purchase Order (Number)`, `PO Number`, `Invoice Date`, `Due Date`, `Payment Due Date`, `Payment Terms`, `Total Due`, `Total Amount Due`, `Total Invoice Amount`, `Amount Due`, `Invoice Total`, `Total Amount`, `Amount Paid`, `Outstanding Amount`, `Outstanding Balance`, `Payment Status` | A title such as `SUPPLIER INVOICE`, or a sentence such as "quote the invoice number", is never a label. The longest label wins (`Supplier ID` is not `Supplier`) |
| A value runs from its label to the next label or terminator (`Address:`, `Email:`, `Phone:`, `Tel:`, `Bill To`, `Bank Reference:`, `Description`, `Quantity`, `Subtotal`, `Tax`, `Notes`). A label with nothing after it has **no value** | The text is never read to its end: nothing marks where a value stops |
| The bare labels `Supplier` and `Vendor` are accepted only when a terminator ends the value, or when the bare label and the next field label are both written with a colon (`Supplier: BluePeak ... Supplier ID: ...`), and the value does not begin with a word that starts another label | `Supplier Invoice POC Test Address:` is a heading, not a supplier called "Invoice POC Test" |
| A value must have the shape of its field: an identifier (no spaces), a date (`13 Dec 2026`, `Dec 13, 2026`, `2026-12-13`, `13/12/2026`), payment terms or status (at most 60 characters), a name (at most 100), an amount such as `USD 2,450.00` | Anything else leaves the field empty. An amount that is not readable gives the usual "not a readable amount" warning |
| The same label (or two labels of one field) given more than once with **different** values leaves the field empty and adds a warning ("The invoice number is given more than once in the text with different values (...); none was used") | Nothing is chosen. The same value repeated, or the same amount written two ways (`USD 500` and `USD 500.00`), is not a conflict |
| Only text elements and the plain text are scanned. The `sectionBody` and `text` that the knowledge base repeats on a table element are not | Otherwise one value would be seen twice |

A warning blocks the outstanding total (the dashboard says why), exactly as an inconsistent amount from a table does.

**For `INV-TEST-2026-004`** this gives invoice number `INV-TEST-2026-004`, supplier `POC Demo Supplies Pvt. Ltd.`, supplier ID
`SUP-TEST-004`, purchase order `PO-TEST-004`, dates `13 Dec 2026` and `12 Jan 2027`, terms `Net 30 days`, total `USD 2,450.00`,
paid `0.00`, outstanding `2,450.00`, and payment status `Pending approval` (see "The printed lines of the PDF" below).

**The printed lines of the PDF (last fallback).** The knowledge base joins the lines of a text block, so a value at the end
of a line can have no end marker in its text: for `INV-TEST-2026-004` it reads "Payment Status Pending approval This is a
fictional invoice ...". The PDF itself prints the status on a line of its own. When an invoice still has a missing field
after the tables, the status block and the text, the backend reads the stored PDF (`s3:GetObject`, read-only), extracts its
lines with pypdf in a separate process with a time limit and no AWS variables (`app/utils/pdf_text.py`, like the upload
check), and applies the same labels and value shapes to each line, where the end of the line also ends a value. It is used
only for fields that are still empty and were not blocked by conflicting values; it never replaces a value found earlier.
On a line a bare `Supplier`/`Vendor` counts only with a colon, a label alone on its line has no value, and different values
on two lines leave the field empty with a warning. Any failure (no access, too large, not extractable) keeps the earlier
result. Complete invoices are not read again, so today only `INV-TEST-2026-004` causes one extra `GetObject` per minute
(the parse is cached for 60 s).

```json
{
  "invoices": [
    {
      "invoice_number": "INV-002",
      "supplier": "BluePeak Office Supplies Pvt. Ltd.",
      "supplier_id": "SUP-002",
      "invoice_date": "20 Nov 2026",
      "due_date": "05 Dec 2026",
      "purchase_order_number": "PO-1002",
      "payment_terms": "Net 15 days",
      "amount": 4200.0,
      "currency": "USD",
      "amount_paid": 2000.0,
      "payment_status": "Partially paid; balance overdue",
      "outstanding_amount": 2200.0,
      "sources": [
        {
          "document_id": "ZmluYW5jZS1kb2N1bWVudC1hZ2VudC1wb2MvaW52b2ljZXMvSU5WLTAwMl9zdXBwbGllcl9pbnZvaWNlLnBkZg",
          "document_name": "INV-002_supplier_invoice.pdf",
          "s3_key": "finance-document-agent-poc/invoices/INV-002_supplier_invoice.pdf",
          "s3_uri": "s3://finance-document-agent-poc-106611079163/finance-document-agent-poc/invoices/INV-002_supplier_invoice.pdf",
          "page_number": null, "excerpt": null, "score": null
        }
      ],
      "missing_fields": [],
      "warnings": []
    }
  ],
  "total": 3,
  "retrieval_status": "complete",
  "notes": []
}
```

- `missing_fields`: any of `invoice_number`, `supplier`, `invoice_date`, `due_date`, `purchase_order_number`, `amount`,
  `currency`, `payment_status`, `outstanding_amount` that the document did not contain. The value is `null`.
- `warnings`: consistency problems, for example "outstanding balance does not equal total minus amount paid" or a
  currency mismatch. The values are still reported as written.
- `payment_status` is the text printed in the document. **"Overdue" is never computed** from a date.
- `retrieval_status`: `complete` (every document read in full), `partial` (a document failed, a field is missing, a number
  is duplicated or a warning exists; see `notes`), `unavailable` (no invoice could be extracted).
- The detail endpoint matches the number ignoring case and spaces. `404` when unknown, `409` when the number appears in two
  documents, `400` when it contains characters other than letters, digits, space and `. _ - / #`.
- Data freshness: figures reflect the knowledge base's last ingestion of each PDF.

### GET /api/dashboard/overview

Each metric is `{status, value, unit, reason}`. `status` is `available` or `unavailable`; an unavailable metric has
`value: null` and a `reason`. A metric is never estimated, and never shown as 0 when it could not be calculated.

```json
{
  "generated_at": "2026-12-11T09:02:50.051424Z",
  "total_documents":    { "status": "available", "value": 13, "unit": "documents", "reason": null },
  "invoice_count":      { "status": "available", "value": 4,  "unit": "invoices",  "reason": null },
  "supplier_count":     { "status": "available", "value": 4,  "unit": "suppliers", "reason": null },
  "outstanding_amount": { "status": "available", "value": 19650.0, "unit": "USD", "reason": null },
  "categories": [
    { "category": "contracts", "count": 3 }, { "category": "invoices", "count": 4 },
    { "category": "payment_policies", "count": 3 }, { "category": "payment_reports", "count": 3 }
  ],
  "recent_documents": ["... the 5 most recently modified documents, same shape as /api/documents ..."],
  "notes": ["Invoice figures come from the knowledge base's last ingestion of each PDF; re-sync the data source after changing a document."]
}
```

The outstanding amount is the exact decimal sum of the invoices' outstanding balances, and only when **all** of these hold:
every invoice document was read, no invoice number is duplicated, every invoice has a readable balance and currency, each
invoice is internally consistent (total minus paid equals outstanding), and there is a single currency. Otherwise it is
`unavailable` and `reason` says which condition failed. `supplier_count` counts distinct supplier IDs.
If the S3 listing itself fails, the endpoint returns the AWS error instead of a page of unavailable metrics.

### POST /api/assistant/ask

Request (`question` must be 1 to 2000 characters and not blank, otherwise `422`):

```json
{ "question": "What is the outstanding balance on invoice INV-002?" }
```

The question is answered by the Bedrock Knowledge Base (`AgenticRetrieveStream` with the service-managed model). A call
takes about 5 to 13 seconds.

```json
{
  "question": "What is the outstanding balance on invoice INV-002?",
  "answer": "The outstanding balance on invoice INV-002 is **USD 2,200.00**. ...",
  "sources": [
    {
      "document_id": "ZmluYW5jZS1kb2N1bWVudC1hZ2VudC1wb2MvaW52b2ljZXMvSU5WLTAwMl9zdXBwbGllcl9pbnZvaWNlLnBkZg",
      "document_name": "INV-002_supplier_invoice.pdf",
      "s3_key": "finance-document-agent-poc/invoices/INV-002_supplier_invoice.pdf",
      "s3_uri": "s3://finance-document-agent-poc-106611079163/finance-document-agent-poc/invoices/INV-002_supplier_invoice.pdf",
      "page_number": 1,
      "excerpt": "Payment status Current status: Partially paid; balance overdue. Amount paid: USD 2,000.00. ...",
      "score": null
    }
  ],
  "citations": [
    { "answer_span": "The outstanding balance on invoice INV-002 is **USD 2,200.00**.", "span_start": 0, "span_end": 64, "references": ["... source references ..."] }
  ],
  "retrieval_status": "answered_with_citations",
  "message": null
}
```

- `answer` may contain Markdown (bold text and tables). Render it as text or with a Markdown renderer. Never insert it
  as HTML.
- `sources` lists **only documents that Bedrock cited**. Chunks that were retrieved but not cited are not shown.
- `citations[].answer_span` is `answer[span_start:span_end]` (the end is exclusive) in terms of the returned, trimmed
  `answer`: if Bedrock's answer starts with whitespace, the offsets are shifted so they still match. It can be a Markdown
  fragment such as a table row, so it is not a quotation.
- `score` is always `null`: agentic retrieval reports relevance scores only in its trace events.
- `retrieval_status`:
  - `answered_with_citations`: the answer has at least one resolved citation.
  - `answered_without_citations`: an answer exists but nothing backs it. `message` says to treat it with caution. A question
    outside the documents can end up here: the model may answer from general knowledge while saying it cannot verify it.
  - `no_relevant_information`: Bedrock produced no answer. `answer` is `null`.
- When the documents do not contain a value (for example an "initial release date"), the model says so and cites the
  nearest real fields. The backend does not rewrite the answer.
- A `source.s3_key` is only set when it validates against the configured bucket and prefix. Otherwise the source keeps its
  title but has no key or document id.

### GET /api/graph

Query: `refresh=true` forces a new read (otherwise a complete result is cached for 2 minutes). The first read takes about
13 seconds: it searches every node type, then traverses one hop from every node.

```json
{
  "agent_context_id": "ac-d318c6d551fd4834a2fc66c68cea1c24",
  "nodes": [
    {
      "id": "supplier:b1933abab5f318e3",
      "name": "Supplier ABC Technologies Pvt",
      "type": "CUSTOM::AWS_AMAZON_COM_CONTEXT_INDUCED_OI_0A40A6F2B788417F9D1B8D1256BF0E68::V::SUPPLIER",
      "type_label": "Supplier",
      "properties": { "name": "Supplier ABC Technologies Pvt", "nodeType": "CUSTOM::...::V::SUPPLIER" }
    }
  ],
  "edges": [
    {
      "id": "supplier:b1933abab5f318e3|document:SW7YW3JPGC%3A...|AWS::CONTEXT::RELATED_TO",
      "source": "supplier:b1933abab5f318e3",
      "target": "document:SW7YW3JPGC%3A...",
      "type": "AWS::CONTEXT::RELATED_TO",
      "type_label": "Related To",
      "properties": {}
    }
  ],
  "node_type_counts": {
    "API": 1, "Approval": 0, "Approval Requirement": 1, "Contract": 2, "Department": 0, "Document": 12, "Invoice": 0,
    "Invoice Line Item": 0, "Payment Policy": 2, "Payment Report": 0, "Payment Term": 0, "Purchase Order": 0, "Supplier": 12
  },
  "truncated": false,
  "complete": true,
  "notes": ["No entities were extracted for 7 of 11 ontology node types: Approval, Department, Invoice, Invoice Line Item, Payment Report, Payment Term, Purchase Order."]
}
```

- Everything is what AWS Context returned. Nodes are found by searching each node type with a `nodeType` filter: the ontology node types, the knowledge-base `Document` type, and the service-defined types that unfiltered searches reveal (ontology classes and properties, the API node, the retrieval instruction). Edges come from traversing from every node, and then from each new neighbour, until no new node appears. Nothing is added, merged or inferred.
- The current graph (read on 14 December 2026): 162 nodes (99 `Ontology Property`, 11 `Ontology Class`, 18 `Document`, 21 `Supplier` of which 15 are extracted entities and 6 are `canonical` nodes created by entity resolution, 5 datatype nodes with no `type` that are shown as `Unknown`, and 8 others: 2 `Contract`, 3 `Payment Policy`, 1 `Approval Requirement`, 1 `API`, 1 `Retrieval Instruction`), 232 edges (99 `rdfs:domain` and 99 `rdfs:range` between ontology nodes, 22 `Related To` from an entity to its source document, 12 `Same As` from a duplicate supplier to a canonical node). None of the ontology's business relationships (Supplier to Contract to Invoice) has an instance.
- `node_type_counts` lists every ontology node type that could be searched, with `0` when no entity of that type was
  extracted. A type whose search failed is left out (its count is unknown, not 0), unless some of its nodes were returned by
  the traversal, in which case the count is only a lower bound.
- `complete: false` means a read failed or a limit was hit and the graph may be missing data. `notes` says which. Such a
  graph is not cached. `truncated: true` means a search or traversal result limit was reached.
- An edge has no id in AWS Context. `id` is `source|target|type`, so two edge types between the same nodes stay separate.
- If nothing at all can be read, the AWS error is returned (for example `503` or `403`) instead of an empty graph.
- When one node type's search fails, the response says so in `notes` ("These node types could not be searched: ..."), sets
  `complete: false`, leaves that type out of `node_type_counts`, and does not claim in the "No entities were extracted for N
  of M ontology node types" note that the type is empty. In that case the note reads "... of M ontology node types that could
  be searched". (This closed the one gap left open at the end of Milestone 3.)
- Canonical supplier nodes created by entity resolution have no `name` (it is `null`), so a client needs a fallback label.
