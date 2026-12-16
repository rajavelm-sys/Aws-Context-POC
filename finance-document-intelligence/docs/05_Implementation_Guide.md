# 05. Implementation Guide

Commands are for Windows 11 PowerShell. Run them from the project root,
`D:\AWS Context\finance-document-intelligence`, unless a command starts with `cd`.

## 1. Prerequisites

| Tool | Version used | Check |
|------|--------------|-------|
| Python | 3.11.9 | `py -3.11 --version` |
| Node.js | 26.13.1 (needs 20.19+ or 22.12+ for Vite 8) | `node --version` |
| npm | 11.20.0 | `npm --version` |
| AWS CLI | 2.43.6 | `aws --version` |

## 2. Backend

### Install

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

`requirements.txt` pins exact versions (verified in a clean virtual environment with `pip check`):

| Package | Version | Why |
|---------|---------|-----|
| fastapi | 0.167.0 | Web framework |
| uvicorn[standard] | 0.56.0 | ASGI server |
| pydantic | 2.14.4 | Models and configuration validation |
| python-dotenv | 1.2.4 | Loads `backend/.env` |
| boto3 / botocore | 1.44.23 | AWS SDK. This version includes the `context` service |
| pypdf | 7.3.1 | Reads the structure of an uploaded PDF (scripts, launch actions, attachments). Pure Python, no dependencies, BSD licence. It runs only in a separate process with a time limit, because pypdf has had denial-of-service advisories for crafted files |
| pytest | 9.2.0 | Tests |
| httpx2 | 2.18.1 | Test client dependency. Starlette 1.x deprecates `httpx` for `TestClient` and lists `httpx2` in its own extras |

### Configure

Edit `backend\.env` only if a resource identifier differs from `.env.example`. Do not add credentials. Sign in with the
AWS CLI instead:

```powershell
aws login            # or: aws sso login   /   aws configure
aws sts get-caller-identity
```

### Run

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python run_local.py --reload
```

- Swagger UI: http://127.0.0.1:8000/docs
- Health: http://127.0.0.1:8000/api/health

`--reload-dir app` restarts the server only when files in `backend\app` change. Settings are read once at startup, so
**restart the backend after editing `backend\.env`**.

## 3. Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Use a second PowerShell window so the backend keeps running.

The dev server is fixed to port 5173 (`strictPort`). The backend allows only that origin through CORS.

Frontend libraries (installed with `npm install`):

| Library | Version | Use |
|---------|---------|-----|
| react, react-dom | 19.3.1 | UI |
| vite, @vitejs/plugin-react | 8.4.2, 6.3.1 | Build and dev server |
| react-router-dom | 7.18.7 | Routing |
| axios | 1.22.0 | HTTP client |
| recharts (+ react-is) | 3.11.3 | Charts. `react-is` is a peer dependency |
| @xyflow/react | 13.1.0 | Knowledge graph (React Flow) |
| lucide-react | 1.89.0 | Icons |

## 4. Tests and checks

Backend (virtual environment active, from `backend`):

```powershell
python -m pytest                 # 956 unit tests, mocked, no AWS calls (4 to 5 minutes)
python -m pytest -m integration  # 13 live tests against the real AWS resources, read-only (about 1.5 minutes)
python scripts\verify_aws.py     # offline SDK and configuration check, no AWS calls
python scripts\verify_aws.py --online   # live, read-only check: identity, S3, Knowledge Base, Agent Context, graph (14 calls)
```

The live tests use your real `backend\.env` and AWS credentials, make a few Bedrock calls (a few cents), and skip
themselves when either is missing or when the signed-in account does not match the bucket. At the end they compare the
`updatedAt` stamp of the knowledge base, data source, agent context, connection and ontology with the stamps taken at the
start, and fail if any changed.

Frontend (from `frontend`):

```powershell
npm test         # 173 unit tests, Node's built-in test runner, about 1 second, no browser and no AWS
npm run lint
npm run build
```

`npm run build` prints one warning about the directive `"use no memo"` in `react-compiler-runtime`. That package comes
with React Flow, and the directive is a hint for a compiler that this project does not use. It has no effect on the build.

End-to-end checks in a real browser (headless Microsoft Edge). Start the frontend (`npm run dev`) first, and the backend for
everything except `recorded`, `scan` and `docs`:

```powershell
npm run e2e            # everything that can run now, with a summary
npm run e2e:recorded   # the four screens on recorded API answers (no AWS)
npm run e2e:live       # the four screens against live AWS (read-only; needs "aws sso login")
npm run e2e:backend    # the screens against the real backend while AWS is signed OUT (skips itself when signed in)
npm run e2e:record     # re-record the fixtures from the live API (needs AWS signed in)
npm run contract       # the frontend's API calls against the running backend's published API
npm run scan           # hard-coded data, risky code patterns, approved libraries, credentials
npm run docs           # links, file paths and PowerShell blocks in the documentation
```

`frontend\e2e\README.md` explains what each one proves.

### What the tests cover (956 backend unit tests, 13 live tests, 173 frontend unit tests, 472 end-to-end checks)

| Brief requirement | Tests |
|-------------------|-------|
| Health endpoint | `test_health.py` (all checks ok, denied service, expired credentials, inactive resources, cache, timeout, only four cheap calls, no credentials in the body) |
| S3 document listing | `test_documents.py` (PDFs only, categories, pagination, truncation, access denied) |
| Document metadata | `test_documents.py` (HeadObject, 404, malformed or out-of-prefix ids rejected before any AWS call) |
| PDF preview URL generation | `test_documents.py` (SigV4, 300 s expiry, inline, exact object, no credentials, `no-store`, key validated again inside the service) |
| Invoice retrieval | `test_invoices.py`, `test_bedrock_service.py` (parsing by label, missing fields, inconsistent amounts, duplicates, unreadable documents, caching, 404 and 409; the running-text fallback: a header and totals as text, the real test invoice from `tests/fixtures`, text never replacing a table value, conflicting repeated values, titles and sentences that are not labels, values with no end or the wrong shape) |
| Assistant question and answer | `test_assistant.py` (the request is validated against the real API model, managed model, stream closed, errors translated) |
| Source citation handling | `test_assistant.py` (only cited chunks, exclusive spans, de-duplication, out-of-range citations ignored, S3 key only when it validates) |
| AWS Context entity retrieval | `test_context_service.py` (typed values, ontology types, sparse pages, empty first page, page limit) |
| AWS Context relationship retrieval | `test_context_service.py` (edges with types, duplicate edges, parallel edge types, traversal paging) |
| Graph response formatting | `test_graph.py` (labels, zero counts for empty ontology types, a failed type is not reported as zero, no merged duplicates, stable order, truncation, partial failure, cache) |
| Dashboard | `test_dashboard.py` (every metric available or unavailable with a reason, never zero) |
| PDF upload validation | `test_pdf_validation.py` (59: valid PDFs accepted, JavaScript including hex-escaped and in compressed object streams, launch, embedded files and attachments including one added by an incremental update, RichMedia and XFA refused, harmless text accepted, incomplete and wrong-header and oversized refused, everything that cannot be inspected completely refused, the separate checking process: time limit, crashes, garbage output, no AWS variables) with real PDFs built by `tests/pdf_factory.py` |
| AWS Context status of an uploaded document | `test_context_status.py` (66: not indexed, indexed but node missing, exact match, an unrelated Document node, near-miss identifiers, a Supplier node, timeout and recovery after it, throttling and other temporary errors never read as missing, unexpected responses, permanent errors raised, caches, the targeted search with malformed items, page cap and `authorizationRequired`, the setting, the HTTP response) |
| Local security (132) | `test_local_security.py` | The loopback client check (including IPv4-mapped and non-IP peers), forwarding headers refused, the `Host` and `Origin` rules (look-alike names, `null`, duplicates, no echo of the refused value), the order of the layers with CORS (a valid preflight still works, a foreign one is refused), security headers, the sliding-window limits with a fake clock, separate budgets, refused requests not using the budget, the concurrent-upload cap and its release after success and failure, generic AWS error messages with the AWS wording only in the log, the masked account id, the log content, the settings and their bounds, the launcher, and the unchanged write allowlist (other write operations stay blocked through the application's own clients) |
| Operations (25) | `test_operations.py` | `GET /api/live` answers without creating an AWS client and is protected like every route; every response has a request id, a safe client id is kept and an unsafe one replaced, refused requests and preflights get one too, the id is in the log lines written inside the route; one access line per `/api` request with no query string, headers or secrets; the single-flight graph build: concurrent cold requests and refreshes share one build, a failed build is not shared, an incomplete graph is never cached, a cache hit does not wait for a running build |
| Read-only guard | `test_read_only_guard.py` (every write except the two approved ones (S3 upload, start of an ingestion job) blocked before it is sent, allowlist and approved writes pinned, presigned writes refused) |
| Input validation, errors, configuration, CORS, client factory, cache | `test_validators.py`, `test_exceptions.py`, `test_config.py`, `test_app_behaviour.py`, `test_aws_clients.py`, `test_cache.py` |

Live tests (`tests/integration`) check each endpoint against the real documents. The expected values are kept in
`tests/integration/ground_truth.py` and are used only by those tests, never by the application.

Frontend unit tests (`frontend/tests`, 173 tests, they need no browser):

| Area | File | What is checked |
|------|------|-----------------|
| Markdown from the assistant | `markdown.test.js` (48) | Headings, bold, italic, code, lists, tables, quotes. Raw HTML stays text. Only `http`, `https` and `mailto` links are clickable (`javascript:`, `data:` and others, including ones hidden with tabs or newlines, are refused). Images are never loaded. 17 hostile inputs (tens of thousands of unmatched `*`, `[`, backticks, deeply nested quotes and lists ...) must parse in under 1.5 s. Nesting limits hold |
| Graph logic | `graph.test.js` (44) | Labels (including entities with no name), colours stable by sorted type and distinct beyond ten types, the force layout of a large graph (no overlap, compact, deterministic, related entities close), duplicate and dangling relationships, parallel relationships on opposite sides, layout never overlaps two boxes (random graphs) and does not depend on input order, the direction choice, crossing lines, line geometry |
| Formatting | `format.test.js` (11) | Bytes, dates, currency, a metric that is unavailable is never a number, a real 0 stays 0 |
| Errors | `errors.test.js` (13) | The backend error envelope, timeouts, an unreachable backend, titles and hints for every error code, including the limits of this application (the wait comes from `retry_after_seconds`, never a fixed number) and the refusals for the address, the web site and the client |
| Document list | `documents.test.js` (9) | Search, category filter, natural sort, categories taken from the data |
| Processing status | `ingestionStatus.test.js` (17) | The two steps are shown separately; the three Agent Context sentences; the backend's error message is shown for FAILED; the next delay is `poll_after_seconds` and a bad value never loops; polling stops on COMPLETED, FAILED and a failed ingestion; "Check again" only after a failed context; a change between two answers is noticed |
| Upload | `upload.test.js` (20) | The checks before anything is sent (name, type, the `%PDF-` signature, empty, the size limit the backend reports, never an invented limit), the category list taken from the backend, the state of the panel, sending the same file again after a failed upload but not after a failed ingestion, and what each failure says (duplicate name or content, refused file, limits, a stored file whose ingestion did not start) |
| Invoice fields | `invoices.test.js` (7) | The nine fields in order, found by the source document, 0 shown as a real amount, every missing value "Not available", no invented currency, only the notes that name the invoice |
| Preview link check | `url.test.js` (4) | Only an absolute `http` or `https` address is put into the iframe or the "Open in new tab" link. `javascript:`, `data:`, `file:`, `blob:` and addresses with control characters are refused |

### End-to-end checks of the four screens (Milestones 4 and 5)

The screens are driven in a real browser (headless Microsoft Edge, controlled over the DevTools protocol, no added
dependency) by project tests in `frontend/e2e`. Run them with `npm run e2e`; `frontend/e2e/README.md` explains every
command. 394 of the checks run against responses recorded from the live API (`e2e/fixtures`), so they need no AWS:

| Screen | Checks | Examples |
|--------|--------|----------|
| Overview | 30 + 16 | Four figures equal the API response; chart has one bar per category; recent documents match; unavailable metric shows its reason and not 0; empty data; every error state and retry; 390 px wide screen has no sideways scroll |
| Documents | 50 | 12 rows; search and filter; details panel; no preview request until View PDF is pressed; the link expiring after a few seconds and **Get a fresh link** requesting a new one; deep link; failures; phone cards; names not squeezed |
| Document deletion | 36 | Delete is disabled while the backend has deletion off; the confirmation shows name, bucket and exact S3 key and a permanent-deletion warning; the file name must be typed exactly; one request even on three clicks; the request carries only the typed name; progress with the S3, Knowledge Base and Context steps; Partially completed (never Completed) while the graph node remains, with the orphan candidates listed; only the Context step can be retried; no retry after an S3 failure; a refusal is explained; phone layout |
| Processing status (Documents screen) | 45 | A document in the graph (the recorded live answer) shows Indexed and Completed and is asked about once; PROCESSING shows "Document indexed. Updating knowledge graph..." and the next request waits exactly the `poll_after_seconds` of the previous answer (2 s, then 3 s); polling stops on COMPLETED and FAILED; FAILED shows the backend's own `error_message` and offers "Check again"; a network failure and an API error are explained and "Try again" recovers, with no automatic retry loop; an answer that is not a status is reported; choosing another document or closing the panel stops the polling; the document list is read again after a change and the Knowledge Graph screen then reads with `refresh=true`; opening View PDF next to the status panel logs no duplicate React key error (a defect found in the live run of Milestone 14 and fixed). PROCESSING, FAILED and the errors are **test-only variations** of the recorded answer, because a live PROCESSING or FAILED state cannot be produced without changing AWS |
| Upload and invoice fields (Documents screen) | 72 | The button and panel; the folders are exactly those the backend lists; files refused before sending (not a PDF, a renamed non-PDF, too large, empty, two at once) with nothing sent; drag and drop and the file picker; the whole workflow: upload with progress to the existing endpoint, then ingest, the new document selected, the list read again, the Knowledge Base and Agent Context steps shown separately and polled with the delays the backend gives until Completed, polling stopped, View PDF, the graph then read with `refresh=true`; duplicate name and duplicate content (with "Open the existing document"); refusals, limits, expired credentials and a network failure; a stored file whose ingestion could not start, then **Start ingestion**; the options not readable; the nine invoice fields equal to the recorded extraction, 0 shown as 0, missing values "Not available", the backend note, no invoice section for other folders; phone width. The uploaded document, the PROCESSING answers and the failures are **test-only data**: no upload or ingestion reaches AWS |
| AI Assistant | 64 | Both panels and their names; Enter sends and Shift+Enter adds a line; one question reaches the one comparison endpoint; the question is a right-aligned bubble with two equal panels below it (blue and teal); status and time in each panel header; sources, citations, retrieved context, graph and trace collapsed by default; each panel loads and fails on its own; hostile answer text (script tag, `onerror` image, `javascript:` link) does nothing; a long answer with a wide table and a 230-character word stays inside its panel, the conversation scrolls and the question box stays put; the technical summary (questions, successful, failed, average time) without any score; no rating control or wording anywhere and no rating request; a reload and the bare address restore the conversation; New conversation; the conversation list; the old `/compare` address redirects; tablet and phone layouts with the question box fixed to the bottom of the screen |
| Knowledge Graph (30-entity answer) | 57 | One box per entity and one line per relationship with arrow and label; legend; details and connections; a node with no name; Backspace deletes nothing; zoom, wheel, pan and fit view; incomplete, empty and error states; loaded fresh at phone width every entity fits the canvas; the phone menu is four icon buttons of at least 44 px, each with a tooltip and a text name for screen readers |
| Other states | 19 | Added after an independent review found them unchecked (and, in Milestone 5, the amber "partly unavailable" sidebar state with four failed checks, which only the signed-out run covered before): the sidebar's "Checking", "connected" and "not reachable" states; loading and empty document list; truncated list warning; preview loading; a preview link that is not a web address (`javascript:`, `data:`, `file:`) is refused and nothing runs; an entity with no relationships on an incomplete graph does not claim it has none |

Two more kinds of check ran without any scripted answers:

- **15 checks against the real backend** while the AWS credentials were expired. The browser received the real `503
  aws_credentials_unavailable` from the Overview, Documents, Graph and Assistant endpoints and the real `degraded` answer
  from `/api/health`. They confirm that every screen explains the failure and offers a retry, that the sidebar lists the four
  AWS checks, that nothing in the sidebar runs past its edge, and that there are no CORS failures.
- **32 contract checks** (`GET /openapi.json` of the running backend against the eleven calls in `src/api/endpoints.js`):
  every URL and method exists, `refresh` is accepted by health and graph, the question limit is the one the input box uses
  (2000), the fields the screens read exist in the response models, the three assistant statuses match, and a bad request
  gets the standard error envelope.

**The 394 recorded checks do not touch live AWS data.** The responses were recorded from the live API earlier on the same day
(`/api/documents`, `/api/dashboard/overview`, `/api/graph`), and the assistant, preview, error and incomplete-graph cases
were injected on purpose. So they prove that the screens render and behave correctly for those responses, not that the
backend returns them at this moment. The preview link in those checks was a stand-in that points at the dev server.

**Live pass (after the AWS sign-in was renewed).** With valid credentials the following ran with no recorded or scripted
answers:

- The 13 live backend tests passed (190 s). One of them reads the whole agent context a second time with its own code and compares every entity ID and every relationship with the API response. They include the check that no AWS resource changed while they ran.
- 29 browser checks against the real backend and real AWS, each comparing a screen with what the API returned at that
  moment: the four Overview figures (12 documents, 3 invoices, 3 suppliers, USD 17,200.00) and the five recent documents;
  the 12 PDFs on the Documents screen; a **real PDF in the preview iframe** (the browser received `200 application/pdf` from
  S3, and "Reload preview" fetched a second link that S3 also served); the graph with 146 entities and 219 relationships, the legend counts and an entity's details; and **one real assistant answer** to the first suggested question, which cited
  six real documents (each with a working "Open document" link) and contained the real amounts of 15,000.00 and 2,200.00.
  There were no console warnings, no exceptions and no failed requests.
- This is one pass on one day with one assistant question. It does not show that every question gets a correct answer
  (the assistant is a language model), and it ran on 1366 x 900 in Microsoft Edge only.

### Final verification run

The suites, run on one day with AWS signed in (`npm run e2e`), after the last change to the application:

| Suite | Result |
|-------|--------|
| `scan` | 10 passed |
| `docs` (links, file paths, PowerShell syntax of every command block) | 7 passed |
| `recorded` (overview 30, overview-states 16, documents 50, assistant 64, graph 57, graph-full 41, gaps 19) | 277 passed |
| `contract` | 20 passed |
| `live` (real AWS, real PDF, one real assistant question) | 29 passed |
| `backend` (needs AWS signed **out**) | skipped by design. It passed 15 checks in the signed-out run described below |

Also on that day: 667 backend unit tests, 125 frontend unit tests, lint, build and `npm audit` (0 vulnerabilities). The 13
live backend tests passed the same day, after the last backend change.

**Signed-out run.** To test the signed-out path without touching your credentials, the backend was started with its AWS
credential files pointed at folders that do not exist. Its health was `degraded`, every AWS endpoint answered 503, and the
whole suite gave 9 passed, 0 failed, with `live` skipped by the runner because AWS was not healthy. That run happened
before the last two small changes (the phone menu and two more sidebar checks), so it was not repeated in full afterwards.

**Do the browser tests catch regressions?** The real application was broken on purpose in 9 places, and each break was run
against the spec that should notice it. On unmodified code the baseline passed (19 of 19). All nine breaks failed that
spec, each with a specific failing check: the preview-link scheme check removed, an unsafe link target made clickable,
arrow heads removed from the graph, the warning for answers without citations removed, an unavailable metric drawn as `0`,
a sidebar that always says "connected", a category filter that is ignored, the incomplete-graph warning removed, and an
expired preview link that is never noticed. All eight source files were then compared with their hashes from before and were
identical. Honest note: the first attempt at this run was invalid (a wrong path meant no spec ran, and my script counted
"no result" as "caught"). It was caught by reading the output, the script now reports such a run as INVALID, and the
numbers above come from the corrected run.

**What testing found and fixed**

| Finding | Fix |
|---------|-----|
| On a phone the active menu item read "Knowledge Grap" (cut off at the screen edge) | The phone menu is icons only (tooltip and screen-reader name kept), with tap targets of 44 px. A check pins it |
| The phone menu icons were 39 px tall | `min-height: 44px` |
| The amber "partly unavailable" sidebar state was only covered when AWS was signed out | Two checks added to the recorded suite |
| Linting the new test code found that `overview` still used a variable whose import I had removed | Fixed. `e2e` is now part of `npm run lint` |
| The runner's first full run showed that the skip rule of the signed-out check had not been applied (a PowerShell quirk dropped it) | Fixed and run again in both states |
| A cut-off graph on a phone turned out to be a side effect of the test resizing the window after load | Not an application problem. A fresh load at phone width fits every entity (now checked) |

**The health oddity, updated.** There are two separate things.

1. *Explained.* A backend that cannot see any AWS credentials reports `degraded`, with the detail "No usable AWS
   credentials were found" and 0 ms latency. That happened during Milestone 5 because my signed-out test setup leaked its
   fake credential paths into the terminal used to start the next backend. The health answer was truthful, and a clean
   start answered `ok` in 2.2 s. The same session also showed that stopping a backend through the editor's process tool can
   leave a Python child process holding port 8000. If the port stays busy, stop the leftover `python.exe` processes.
2. *Still not explained.* In Milestone 4, with valid credentials and a clean setup, `/api/health` once answered `degraded`
   while health, overview, documents and graph were requested at the same moment. It could not be repeated: later full runs
   all saw `ok`. The guess that the first graph build (about 15 s) starves the health checks past their 10 s limit is not
   confirmed. **Pressing the refresh icon in the sidebar re-checks it.** A reproduction that fires those four requests at a
   fresh backend would settle it; it has not been run.

The browser checks found real problems that the unit tests could not (a table squeezed beside the details panel, names cut
mid-letter in graph boxes, a properties list that was misaligned, a graph drawn off-centre because a numeric `padding` means
pixels in this version of React Flow, a mobile menu that pushed the answer off screen). All were fixed and re-checked.

### How the unit tests stay honest

- AWS calls are answered by botocore's `Stubber` on real clients, so every request is checked against the installed AWS
  service model. A malformed request fails a test. The assistant's event stream is faked by a helper that validates the
  request against the same model.
- All test data is obviously fictional (test names, dates in 2030). The application itself contains no data.
- `tests/conftest.py` points the AWS config files at nonexistent paths, removes credential variables, and makes both
  botocore's HTTP layer and `urllib` raise if anything tries to send a real request.
- A mutation check was run once during Milestone 3: the application was broken on purpose in six ways (a total that
  ignores unreadable invoices, every retrieved chunk reported as a source, a followed empty-page token, a skipped key
  check, merged duplicate nodes, zero shown instead of unavailable) and in each case the matching tests failed. The files
  were restored afterwards. The script is not part of the project.
- The same was done for the frontend logic in Milestone 4, and it showed that the first version of the tests was too weak:
  9 deliberate breaks of the Markdown parser (accept every link target, skip the link safety check, no size cap, swapped
  table alignment, underscores that open or close emphasis inside a word ...) and 14 of the graph logic (overlapping
  clusters, wrong border points, layout that depends on input order, dropped checks on dangling relationships ...). Seven
  breaks slipped through on the first attempt (three in the parser, four in the graph logic over two runs). Each gap got a
  test, and the final runs caught all 23. The files were restored byte for byte afterwards.

## 5. Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| `Activate.ps1 cannot be loaded because running scripts is disabled` | Run `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`, then activate again |
| Backend stops at startup with `Missing or invalid configuration: ...` | `backend\.env` is missing or a variable is blank. In `backend`, run `if (-not (Test-Path .env)) { Copy-Item .env.example .env }` and check the values |
| Frontend shows `Cannot reach the backend at http://127.0.0.1:8000` | Start the backend, or set `VITE_API_BASE_URL` in `frontend\.env` |
| An upload is refused with `unsupported_media_type` and "contains an embedded file (Content Credentials)" | The PDF carries an attachment, here a C2PA provenance manifest that a signing tool appended. Export or print the document to a new PDF without it, then upload that |
| After an upload the Overview still says "Only N of M invoice documents could be read as invoices" and `/api/invoices` notes "No invoice number was found in the document" | The knowledge base returned the invoice in a layout the parser does not read: the invoice number is not printed as `Invoice Number <value>` (or `Invoice No.`, `Invoice ID`) in Title Case, or it has spaces, or it is followed by nothing. Check the extracted text; this is reported, not guessed |
| An upload is refused with `pdf_inspection_failed` | The PDF is encrypted, damaged or too complex to be checked completely. Export it again from the program that made it |
| Vite prints `Port 5173 is already in use` | Another program holds the port. Close it. The port is fixed on purpose because of CORS |
| Vite prints `Found another Vite dev process for this project ... (PID n)` | A dev server for this project is already running (often in another terminal). Use it, or stop that process first |
| Browser console shows a CORS error | The frontend must run on `http://localhost:5173` or `http://127.0.0.1:5173`, or change `FRONTEND_ORIGIN` in `backend\.env` |
| API returns `503 aws_credentials_unavailable`, or a screen says "AWS credentials are not available" | Run `aws login` (or `aws sso login`), then **restart the backend** (it reads the credentials once at startup) and reload the page |
| The PDF preview is blank or shows an error | The link lasts 5 minutes and stops working when the AWS credentials expire. Press **Get a fresh link** (or **Reload preview**). If the credentials expired, sign in again and restart the backend |
| The Knowledge Graph screen stays on "Reading entities and relationships" | The first read takes about 25 seconds. After 90 seconds it stops with a timeout message and **Try again** |
| The sidebar says "AWS partly unavailable" | Open **Details** in the sidebar: it lists which check failed (credentials, S3, Knowledge Base or Agent Context). The same information is in `GET /api/health` |
| API returns `403 aws_access_denied` | The message names the operation and, when AWS reports it, the missing IAM action. Ask your administrator to grant it. The application never changes IAM itself |
| `/api/health` says `degraded` | Read `aws.services`: each failing check has an `error_code` and a `detail` (for example the missing IAM action) |
| Invoice figures look outdated | They come from the knowledge base's last ingestion of each PDF. Sync the data source in the Bedrock console, then call the API again (parsed invoices are cached for 60 seconds) |
| The graph is missing something, or `complete` is `false` | Read `notes`. Call `/api/graph?refresh=true`. Incomplete graphs are never cached |
| The backend cannot start: `only one usage of each socket address` (port 8000 is in use) | A previous backend is still running, sometimes as a leftover `python.exe` after the editor's process tool stopped it. Run `Get-NetTCPConnection -State Listen -LocalPort 8000`, stop that process and any `python.exe` it started, and start again |
| The backend says "No usable AWS credentials were found" although `aws sts get-caller-identity` works | The backend was started from a terminal that has `AWS_SHARED_CREDENTIALS_FILE`, `AWS_CONFIG_FILE` or similar variables set to other paths. Remove them (`Remove-Item Env:AWS_SHARED_CREDENTIALS_FILE,Env:AWS_CONFIG_FILE -ErrorAction SilentlyContinue`) and start again |
| `npm run e2e` says the frontend or the backend is not running | Start it as in section 2 and run again. The runner never starts servers itself |
| `npm run e2e` shows `SKIPPED` for `live` or for `real-backend` | By design: `live` needs AWS signed in and healthy, `real-backend` needs AWS signed out. A skip is not a failure |

## Local security (Milestone 16)

The application is a local demonstration for one person. It has **no user authentication** and is not meant to be
reachable from another machine. What it does enforce, in `app/security.py`, `app/utils/rate_limit.py` and
`app/config.py`:

| Control | What it does |
|---|---|
| Loopback only | The connected client (`scope["client"]`) must be a loopback address. A request that carries a forwarding header (`X-Forwarded-For`, `Forwarded`, `X-Real-IP` and others) is refused, because a proxy could have changed the client address. No header is ever used to decide who the client is. `run_local.py` binds `127.0.0.1` and starts uvicorn with proxy headers off. |
| Host header | Exactly one `Host`, and its name must be `localhost`, `127.0.0.1` or `[::1]` (any port). This stops DNS rebinding, where a hostile site makes the browser send requests to `127.0.0.1` under another name, which CORS does not cover. |
| Origin header | When present it must be exactly a configured frontend origin. `Origin: null` and every other origin are refused with 403 before the route runs. This stops cross-site requests that need no preflight, such as a body-less `POST .../ingest`. A request without `Origin` (curl, the test tools) is allowed once the client and `Host` checks pass. |
| CORS | Unchanged and strict: the configured origin and its localhost twin, no credentials, GET/POST/OPTIONS only. CORS is the outer layer and the access check sits inside it, so a valid preflight is answered by CORS and keeps working, and a foreign preflight is still refused (400). `FRONTEND_ORIGIN` must itself be a local address or the backend refuses to start. |
| Rate limits | In-memory sliding window of 60 seconds for the assistant (`ASSISTANT_RATE_LIMIT_PER_MINUTE`, default 10), uploads (`UPLOAD_RATE_LIMIT_PER_MINUTE`, 5) and ingestion starts (`INGEST_RATE_LIMIT_PER_MINUTE`, 5). Over the limit: HTTP 429 `rate_limited` with `Retry-After`. A request refused by the access checks does not use any budget. |
| Concurrent uploads | At most `UPLOAD_MAX_CONCURRENT` (default 2) uploads are received at once; another is refused at once with 429 `upload_busy`, before its body is read. Slots are released after success, failure and error. |
| Unchanged | The PDF checks, the size limit (`UPLOAD_MAX_BYTES`), the content-type rule, S3 `If-None-Match`, and the AWS write allowlist: only `s3:PutObject` and `bedrock-agent:StartIngestionJob`. |
| Safe errors | An AWS error that is not a permission, credential, throttling or not-found case returns its error code only. AWS's own wording, its HTTP status and request id go to the backend log (shortened, control characters removed). |
| Headers | `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` on every response, `Cache-Control: no-store` on every `/api` response. |
| Logging | The application's own messages (INFO and above) go to stderr. A refused request is logged with the reason, method and path only: no query string, headers, credentials, presigned links or document content. |
| Health | `account_id` in `/api/health` is masked to its last four digits. |

**The rate limits are in memory and belong to this one process.** They are correct for the single-process local demo.
They are not shared between workers or instances, they reset when the backend restarts (also on an auto-reload), and
they do not tell clients apart. Do not rely on them in any deployment with more than one process.

**Not covered:** user authentication and authorization (not needed for one person on one machine), TLS, protection
against another program already running as the same user, and prompt injection through the content of an uploaded PDF.
The bucket name of this project contains the 12-digit account number and `/api/health` returns the bucket name, so the
masked `account_id` does not hide the account number from someone who can read that response.
## 6. Limitations

Grouped by what they affect. Nothing here is hidden in the application: where a limit shows on screen, the screen says so.

### How far the verification goes

- **The processing status panel follows one document at a time.** It polls only the document that is open in the details panel, using the delay the backend returns, and stops when the backend gives none. There is no status column in the list, and the frontend has no upload or "start ingestion" button (those are backend endpoints only). The PROCESSING and FAILED displays were checked on test-only answers, not on a live PROCESSING or FAILED document.
- **The Context check was verified live only for a found node.** The unit tests use mocked responses built from the service model. A read-only run against live AWS (Milestone 12) confirmed the response shape, the exact `bedrockDocument` match and the pagination for the existing test document, which is `GRAPH_UPDATED`. A live PROCESSING or FAILED state, throttling and `authorizationRequired` were not reproduced. The wait starts when this backend first sees the document indexed, so a restart restarts it. The check runs on `GET .../ingestion-status` only, one search per poll at most (a found node is cached for 5 minutes, a missing one for 5 seconds).

- **Live verification is one day's work.** The four screens were compared with live AWS data in several runs on the same
  day (section 4), always with the same result and always with one real assistant question. A language model's answers are
  not guaranteed correct, so this shows the pipeline works, not that every question is answered correctly.
- **One health-check answer is unexplained.** Once, with valid credentials, when the first requests of a fresh session ran
  at the same time (health, overview, documents, graph), `/api/health` answered `degraded`. It could not be reproduced when
  called alone, after a restart, or in any later full run. Press the refresh icon in the sidebar to re-check. See
  section 4, "The health oddity, updated".
- **Coverage.** Microsoft Edge on Windows only, at 1366 x 900, 1920 x 1080 and 390 px wide. No screen-reader test. The
  end-to-end checks need the frontend (and for most suites the backend) started by hand.
- **No restricted-role test.** The live checks ran as an administrator role. The minimum policy in `03_AWS_Configuration.md`
  is derived from the AWS service reference. `bedrock:InvokeModelWithResponseStream` is unconfirmed.
- **The recorded fixtures can go stale.** If the documents in S3 change, re-record them (`npm run e2e:record`) and update
  `backend/tests/integration/ground_truth.py` to match.

### The screens

- **The graph is small at fit view on a laptop.** About 5.4 px of entity text on a 1366 x 900 window, 7.1 px at
  1536 x 864 and 8.1 px at 1920 x 1080, because 30 labelled boxes do not fit more legibly beside the details panel. Zoom in
  (the + control or the mouse wheel), or choose an entity from the panel's list: that centres the view on it at 75 % zoom at
  least. A very long file name is cut after two lines (the full name is in the tooltip and the details panel).
- **On a phone the graph is not readable until you zoom.** Opened at 390 px wide, every entity fits the canvas but the text
  is about 3 px. Pinch, use the + control, or choose an entity from the list under the canvas.
- Graph boxes can be dragged, but the positions are not saved: reloading draws the computed layout again.
- **The Markdown renderer is hand-written** (about 500 lines, no dependency). It supports headings, bold, italic, code,
  lists, tables, quotes and links. Setext headings, reference links, footnotes and task lists appear as plain text. A
  library such as `react-markdown` would cover more syntax, but it is a new dependency that needs your approval.
- The conversation lives in memory: reloading the page starts a new chat. Nothing is stored in the browser.
- The sidebar status uses `GET /api/health`, which the backend caches for 30 seconds, so it can lag a recent change.
- Search on the Documents screen filters by name and category only, not by the text inside the PDFs.

### The assistant

- It is a language model. For a question outside the documents it may answer from general knowledge. Such an answer has no
  citations, the API marks it `answered_without_citations`, and the screen shows a warning.
- For "Which invoices are overdue?" it may call an invoice overdue by comparing its due date with today's date, although the
  document itself only says, for example, "Pending approval for payment". The application never calculates overdue: the
  invoice endpoint reports the document's own status text.
- It has no conversation memory: every question is answered on its own. An answer takes 5 to 13 seconds.

### AWS data and the backend

- **The data is small and synthetic.** 18 PDFs (the original 12, the test invoice `INV-TEST-2026-004` added on 13 December 2026, and five documents uploaded through the upload screen on 14 December 2026: the demo invoice `INV-DEMO-2026-105`, the invoice `INV-GRAPH-201`, a contract, a policy and a payment report), 6 invoices, 6 suppliers.
- Invoices are found by the S3 folder name `invoices`. A PDF invoice stored in another folder is not listed as an invoice.
- Invoice data comes from the knowledge base's last ingestion, so a PDF that changed in S3 after the last sync still shows
  its old content.
- **The invoice parser reads two layouts**: a `Field | Value` table, and (for what the tables did not give) explicitly labelled
  text. The text rules are strict on purpose (see docs/04), so a differently worded or differently written label is not read: the field
  is reported in `missing_fields`, never guessed. A `Payment Status` that is the last label of a text has no end and stays empty.
  The labels are English, in Title Case, and an invoice number or purchase order must be one word. A new invoice layout is
  the most likely reason for an upload that the Overview cannot count.
- **The fixture of the real test invoice is a recorded AWS response** (one read-only `GetDocumentContent` call, 14 December 2026),
  not a reconstruction. An earlier reconstruction from the local PDF gave the identical parse result; the real response differs
  only in small text details (a plain hyphen instead of an em dash, a shorter `sectionBody`, extra unused keys). It records one
  invoice's layout on one day: another invoice, or a later change in how the knowledge base parses PDFs, can come back differently.
- The graph shows what AWS Context holds (read on 14 December 2026): 21 entities attached to their source documents, 18 document nodes, 6 `canonical` supplier nodes, one API node, one retrieval instruction, 11 ontology classes, 99 ontology properties and 5 datatype nodes, with 232 relationships (198 of them between ontology nodes). There are no Supplier to Contract to Invoice
  relationships, and seven of the 11 ontology node types have no entities. Changing that means changing the extraction in
  AWS Context, which this project does not do. The first graph read takes about 25 seconds (it was 13 to 15 seconds before the graph included the ontology nodes).
- The AWS credentials in use are temporary. When they expire the API returns `503 aws_credentials_unavailable` until you
  sign in again and restart the backend. Preview links stop working when the credentials expire.
- **Known gaps in AWS Context handling:** a search that stops at the service's own page limit does not set `truncated` (the
  current graph is far below it), and a search that returns `authorizationRequired` with no items would appear as an empty
  type. Neither applies to this Agent Context, which has no third-party sources.
- Permission errors name the IAM action when AWS reports it ("Missing permission") and otherwise show the action the
  operation normally needs ("Permission normally required"), because S3 usually answers a denial with a bare "Access Denied".
- Unit tests build real botocore clients, so the backend suite takes 1 to 2 minutes.
- **The PDF check is a structure check, not a malware scan.** It reads dictionaries with `pypdf`, so it does not look inside
  images, fonts or compressed content streams. It refuses what it cannot read completely, which can include a harmless PDF
  with a damaged structure; export it again. Objects that no page uses are still examined, so a leftover script in an unused
  object also refuses the file.
- **The checking process has a time limit but no memory limit.** It is killed after 15 seconds, and the file size is limited
  to 10 MB, but Windows offers no simple memory cap for a child process. `pypdf` has had memory-use advisories for crafted
  files; the version is pinned (7.3.1) and should be updated when advisories are published.
- **A PDF with Content Credentials (C2PA) is refused**, because the manifest is an embedded file. The error names it.

## 7. Future improvements

Ordered by how much they would help. "Needs approval" means the project rules (read-only, no new dependency, no AWS
change) forbid doing it without a decision from you.

| # | Improvement | Why | Needs approval |
|---|-------------|-----|----------------|
| 1 | Reproduce the unexplained health answer: fire health, overview, documents and graph at a fresh backend at the same moment and record which check fails and why. If the first graph build is starving the health checks, give health its own time budget | The one open question about correctness of what the sidebar reports | No |
| 2 | A larger assistant question set with expected answers, run by the live suite | Measures answer quality, not just that an answer arrives | No (costs a few cents of Bedrock use per run) |
| 3 | Test with a restricted IAM role that has only the documented minimum policy | Proves the policy in `03_AWS_Configuration.md` is enough, and settles `bedrock:InvokeModelWithResponseStream` | **Yes** (creates an IAM role) |
| 4 | Run the unit tests, the recorded end-to-end checks and `npm run docs` on every change | There is no automated pipeline: the checks run only when someone runs them | Yes (needs a hosted repository or a scheduled task) |
| 5 | Add `react-markdown` with `remark-gfm`, raw HTML disabled, in place of the hand-written renderer | Wider Markdown coverage with less code to maintain. The safety tests would stay and run against it | **Yes** (new dependency) |
| 6 | A focus mode in the graph (one entity and its neighbours), larger boxes on small screens, remembered box positions | The overview is hard to read on a laptop and on a phone | No |
| 7 | Search inside the PDFs from the Documents screen, using the Knowledge Base's retrieval | Today the search covers file names and categories only | No |
| 8 | Find invoices by their content or ontology type instead of the `invoices` folder name | Removes a hidden assumption about how the bucket is organised | No |
| 9 | Show when the Knowledge Base last synced, next to the invoice figures | Makes stale invoice data visible. (Starting a sync would be a write, so it needs approval) | Showing: no. Syncing: **yes** |
| 10 | More browsers and screen sizes, an accessibility audit, a screen-reader pass | Coverage today is Edge on Windows | No |
| 11 | Start and stop the dev servers from the end-to-end runner | Removes the manual step and the leftover-process problem | No |
| 12 | Follow-up questions (conversation memory) in the assistant | Done: the AI Assistant keeps conversations in SQLite and sends each system the earlier questions with its own answers | Yes |
| 13 | End-user sign-in, several users, and deployment | Out of scope for this POC: it runs on localhost | **Yes** (outside the stated scope) |
