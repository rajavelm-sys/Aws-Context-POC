# Finance Document Intelligence (POC)

A proof of concept that reads finance documents (PDF), answers questions about them with citations,
and shows the entities and relationships AWS Context extracted from them.

It **reuses existing AWS resources**. It reads from them, and its only writes are uploading a **new** document to the existing S3 folder and starting a Knowledge Base ingestion job for it (never overwriting, changing or deleting anything that exists).
Everything on screen comes from AWS. No invoice, figure or graph relationship is hard-coded.

| Layer    | Technology |
|----------|------------|
| Backend  | Python 3.11, FastAPI, Boto3, Pydantic, Uvicorn, python-dotenv, pypdf (checks the structure of uploaded PDFs) |
| Frontend | React 19, Vite, JavaScript, React Router, Axios, Recharts, React Flow (`@xyflow/react`), Lucide |
| AWS      | S3, Bedrock Knowledge Base (retrieval + generation), AWS Context, IAM |

## Status

All six milestones are done. Each one was verified before the next started.

| Milestone | State |
|-----------|-------|
| 1. Project setup | Done and verified |
| 2. AWS verification (live, read-only) | Done and verified. Results in `docs/03_AWS_Configuration.md` |
| 3. Backend AWS integration | Done and verified. All endpoints return real AWS data (`docs/04_API_Documentation.md`) |
| 4. Frontend screens | Done and verified, including against live AWS |
| 5. Integration and testing | Done and verified (`npm run e2e`) |
| 6. Final documentation | Done. The documentation is checked by `npm run docs` |

What was verified, all executed and read:

| Check | Result |
|-------|--------|
| Backend unit tests | 956 passed (no AWS), of which 132 are the security regression tests and 25 the operations tests (liveness, request ids, access log, single-flight graph build) |
| Live backend tests | 13 passed (read-only; they also check that no AWS resource changed) |
| Frontend unit tests | 173 passed. Lint, build and `npm audit` are clean |
| End-to-end checks in a real browser, signed in to AWS | 472 checks, 0 failed: static scan 10, documentation 7, the screens on recorded answers 394 (including 72 for the upload workflow and the invoice fields), API contract 32, live AWS 29 |
| Breaking the code on purpose | 23 breaks of the logic and 9 of the real application, all caught |
| Credential scan | 0 findings |

Read **Limitations** below before you rely on this: the live checks are one day's work with one assistant question per
run, and one health-check answer is still unexplained.

## Prerequisites

- Windows 11 and PowerShell
- Python 3.11 (`py -3.11 --version`)
- Node.js 20.19+ or 22.12+ (Vite 8 requirement) and npm
- AWS CLI v2 with working credentials (`aws login` or `aws sso login`). Check with `aws sts get-caller-identity`

No Docker, WSL, EC2 or extra databases are used.

All commands below are run from the project root, `D:\AWS Context\finance-document-intelligence`.

## 1. Setup (once)

Backend:

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

The last line copies the example only when `.env` does not exist yet, so it never overwrites your edits.

If activation is blocked by the execution policy, run this once and retry:

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

`.env` holds only resource identifiers (bucket, Knowledge Base ID ...). **AWS credentials never go in
`.env`.** Boto3 reads them from your AWS CLI configuration (`aws login`, `aws sso login`, `aws configure`
or the `AWS_PROFILE` variable). `.env` is git-ignored.

Frontend:

```powershell
cd frontend
npm install
```

## 2. Run

Sign in to AWS first. The credentials are temporary: when they expire, sign in again and **restart the backend**,
which reads them once at startup.

```powershell
aws sso login
aws sts get-caller-identity
```

Window 1, the backend:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python run_local.py --reload
```

- `run_local.py` always listens on `127.0.0.1` (this machine only) and does not trust `X-Forwarded-*` headers. Starting with `uvicorn app.main:app` still works, but the application refuses every request that is not from a loopback address either way (see "Local security" below).
- API: http://127.0.0.1:8000
- Swagger UI: http://127.0.0.1:8000/docs
- Health: http://127.0.0.1:8000/api/health (should say `"status": "ok"`)

Window 2, the frontend:

```powershell
cd frontend
npm run dev
```

Open **http://localhost:5173**. The port is fixed: if it is already in use, Vite stops instead of moving to another
port, because the backend only allows that origin (CORS).

To point the frontend at a different backend URL, copy `frontend\.env.example` to `frontend\.env`
and change `VITE_API_BASE_URL`.

## 3. The four screens

| Screen | What it shows |
|--------|---------------|
| Overview | Total documents, invoices, suppliers and the outstanding amount, all read from AWS. A figure that cannot be calculated reliably shows **Unavailable** and the reason, never a zero. Also a documents-by-category chart, the five most recent documents and shortcuts to the other screens |
| Documents | Every PDF in the bucket, with search and a category filter, a details panel and an inline PDF preview. The preview uses a short-lived link (5 minutes). When it expires the screen says so and **Get a fresh link** requests a new one. **Upload document** stores a new PDF in an existing folder and starts its ingestion; the details panel follows the Knowledge Base and Agent Context steps and, for an invoice, shows the extracted invoice fields **Delete** (disabled unless the operator sets `DOCUMENT_DELETION_ENABLED=true`) permanently removes one document: you type its file name, then the S3 object is deleted, the Knowledge Base is synced and the AWS Context graph is checked. Each step is shown; "Pending reconciliation" means the graph node is still there. See `docs/03_AWS_Configuration.md`, "Document deletion" |
| AI Assistant | A chat with two answers per question. **Send to Both** (or Enter; Shift+Enter adds a line) sends the same question to the AWS Knowledge Base and to AWS Context at the same time. Your question is a bubble on the right; both answers sit below it in two equal panels (blue for the Knowledge Base, teal for AWS Context; stacked on a narrow screen). Each panel shows its status and response time, the answer, and collapsed sections for the source documents, citations, retrieved context, the graph (AWS Context) and the retrieval trace. One system failing does not hide the other. Conversations are saved in a local SQLite file, so they survive a reload, and can be reopened from the list or started fresh with **New conversation** (top right). Each system gets the earlier questions (last 10 turns) with its own earlier answers only. A slim strip shows the number of questions and, per system, the successful and failed calls and the average response time. There is no rating, scoring or winner. The old `/compare` address redirects here |
| Knowledge Graph | Everything AWS Context holds, drawn from the live data: the extracted entities, the documents, the ontology classes and properties, and their relationships. Zoom, pan and fit view. Selecting an entity shows its properties and relationships and fades the entities it is not connected to; selecting a relationship shows its type, both ends and properties. A warning appears when the graph may be incomplete |

The sidebar shows whether the backend and AWS answer (click the refresh icon to check again). If the AWS credentials have
expired, each screen says so and how to fix it. On a phone the menu is icons only.

## 4. Tests and checks

Backend (virtual environment active, from `backend`):

```powershell
python -m pytest                 # 956 unit tests, no AWS calls (takes 4 to 5 minutes)
python -m pytest -m integration  # 13 live tests against the real AWS resources, read-only (about 1.5 minutes)
python scripts\verify_aws.py     # offline SDK and configuration check, no AWS calls
python scripts\verify_aws.py --online   # live, read-only check of S3, Knowledge Base, Agent Context (14 calls)
```

The integration tests use your real `backend\.env` and AWS credentials, call Bedrock a few times (a few cents), and
skip themselves if either is missing. A final check fails the run if the `updatedAt` stamp of the knowledge base, data
source, agent context, connection or ontology changed while they ran. Backend unit tests cannot reach AWS: the test
setup removes every credential source, so an accidental AWS call fails with "no credentials".

Frontend (from `frontend`):

```powershell
npm test         # 173 unit tests (Node's built-in test runner, about 1 second, no browser, no AWS)
npm run lint
npm run build
```

End-to-end checks in a real browser (headless Microsoft Edge). Start the frontend (`npm run dev`) first, and the backend for
everything except `recorded`, `scan` and `docs`:

```powershell
npm run e2e            # everything that can run now, with a summary (472 checks when signed in)
npm run e2e:recorded   # the four screens on recorded API answers (no AWS)
npm run e2e:live       # the four screens against live AWS (read-only; needs "aws sso login")
npm run e2e:backend    # the screens against the real backend while AWS is signed OUT (skips itself when signed in)
npm run contract       # the frontend's API calls against the running backend's published API
npm run scan           # hard-coded data, risky code patterns, approved libraries, credentials
npm run docs           # links, file paths and PowerShell blocks in this documentation
```

A check that cannot run in the current situation is reported as skipped, never as passed. See `frontend\e2e\README.md`.

## Upload a document (demonstration)

Uploading writes to AWS: the PDF is stored in S3 (`s3:PutObject`) and a Knowledge Base ingestion job is started
(`bedrock:StartIngestionJob`). These are the only two writes the application can make. Ingestion is billed by AWS.

1. Start the backend and the frontend (see above) and sign in to AWS (`aws login`).
2. Open http://localhost:5173/documents and press **Upload document**.
3. Drag a PDF onto the drop area, or press **Choose a PDF**. The panel checks the file before anything is sent (a `.pdf`
   that starts like a PDF, not empty, within the size limit the backend reports) and shows its name and size.
4. Choose the category: Invoice, Supplier Contract, Payment Report or Payment Policy. The list comes from the backend and is complete even when no document is stored yet.
5. Press **Upload and ingest**. A progress bar shows the upload; then the backend checks the PDF (no scripts, no
   embedded files, a complete file, not a duplicate) and S3 confirms it. The ingestion is then started automatically.
6. The new document is selected in the list. Its details panel shows **Knowledge Base ingestion** and **Agent Context**
   separately and follows them by itself (the backend says when to ask again). The first ingestion of the dataset took
   about 3.5 minutes; AWS Context needs a little longer after the document is indexed.
7. When Agent Context shows **Completed**, the document list has been read again and the next visit to the Knowledge
   Graph reads AWS again. **View PDF** opens the uploaded file. For an invoice, **Invoice details** shows the fields the
   backend extracted; a field it could not read says "Not available".
8. Ask about it in the **AI Assistant** (for example "What is the outstanding amount of invoice <number>?").

A file whose name or content is already stored is refused with a clear message (and a link to the stored document). If
another ingestion job is running, the file is still stored and the panel offers **Start ingestion** again.
## Project layout

```
finance-document-intelligence/
├── backend/
│   ├── app/
│   │   ├── main.py            FastAPI app, CORS, error handling
│   │   ├── config.py          environment configuration (python-dotenv + Pydantic)
│   │   ├── dependencies.py    FastAPI dependency providers
│   │   ├── api/               one router per feature (health, dashboard, documents, invoices, assistant, graph)
│   │   ├── aws/               boto3 clients, the read-only guard, thin AWS service wrappers
│   │   ├── services/          business logic
│   │   ├── schemas/           Pydantic request/response models
│   │   └── utils/             validators, exceptions, cache
│   ├── scripts/verify_aws.py  SDK / AWS verification
│   ├── tests/                 unit tests (mocked) and tests/integration (live, read-only)
│   ├── requirements.txt
│   └── .env.example
├── frontend/                  React + Vite application
│   ├── src/
│   │   ├── api/               Axios client, one function per endpoint, error handling
│   │   ├── hooks/             data loading (useApi), page title
│   │   ├── chat/              the conversation, kept above the router
│   │   ├── components/        layout, ui, documents, assistant, graph, markdown
│   │   ├── lib/               logic without React: markdown, graph, format, documents, url
│   │   └── pages/             Overview, Documents, Assistant, Graph (loaded on demand)
│   ├── tests/                 unit tests for src/lib and src/api/errors.js
│   └── e2e/                   end-to-end checks: runner, specs, recorded fixtures, contract, scan and docs checks
├── docs/                      01 to 05 documentation
├── README.md
└── .gitignore
```

## Existing AWS resources (reused, never created or modified)

| Resource | Value |
|----------|-------|
| Region | `us-east-1` |
| S3 bucket / prefix | `finance-document-agent-poc-106611079163` / `finance-document-agent-poc/` |
| Bedrock Knowledge Base / Data Source | `SW7YW3JPGC` / `JUP9M9R26N` |
| AWS Context Agent Context | `ac-d318c6d551fd4834a2fc66c68cea1c24` |
| AWS Context connection | `finance-document-connection` |
| Ontology | `Finance-Document-Ontology` v1.0.0 (11 node types, 27 edge types) |

## Data and security rules

- No invoice records, metrics or graph relationships are hard-coded or invented. A value that cannot be
  extracted is `null` or reported as unavailable. `npm run scan` checks that no real AWS data is in the frontend code.
- Every AWS client is wrapped by a guard that rejects any operation that is not on a short read-only allowlist (plus two approved writes: uploading a new document to S3 and starting a Knowledge Base ingestion job), before the
  request is built (`docs/02_System_Architecture.md`). The role in use is an administrator, so IAM alone would not stop a write.
- **Local security (Milestone 16).** The application is for one person on this machine. Every request must come from a loopback address, carry a local `Host` header (`localhost`, `127.0.0.1` or `[::1]`) and, when a browser sends an `Origin`, one of the configured frontend origins (`Origin: null` is refused). Forwarding headers are never trusted. The assistant, upload and ingestion endpoints have in-memory rate limits (settings `ASSISTANT_RATE_LIMIT_PER_MINUTE`, `UPLOAD_RATE_LIMIT_PER_MINUTE`, `INGEST_RATE_LIMIT_PER_MINUTE`) and at most `UPLOAD_MAX_CONCURRENT` uploads are received at once. These limits are held in this one process: they are meant for the single-process local demo only and are not shared or persistent. There is **no user authentication**: do not expose the backend beyond this machine. Details in `docs/05_Implementation_Guide.md`.
- S3 access is limited to the configured bucket and prefix. The bucket comes from configuration, never from a
  request, and every document key is validated before use.
- PDF previews use short-lived (default 5 minutes) SigV4 presigned URLs. Documents are never made public. The link is
  treated like a password: kept in memory only, never logged or stored.
- Text from the assistant is never inserted as HTML. Credentials are never in code, `.env`, logs, responses or the browser.
- The backend never returns credentials. CORS allows only `http://localhost:5173` and `http://127.0.0.1:5173`.

## Limitations

The full list, with reasons, is in `docs/05_Implementation_Guide.md` (section 6). The ones that matter most:

- **Live verification is one day's work.** The screens were compared with live AWS in several runs on the same day, each
  with one real assistant question. The AWS credentials are temporary.
- **One health-check answer is unexplained.** Once, with valid credentials, `/api/health` said `degraded` while four requests
  ran at the same moment. It never repeated. The sidebar's refresh icon re-checks it.
- **The assistant is a language model.** Its answers are not guaranteed correct. An answer with no citation carries a
  warning. The app never calculates "overdue": it shows the document's own status text.
- **The data is small and synthetic.** 18 PDFs (4 contracts, 6 invoices, 4 payment policies, 4 payment reports; the original 12, the test invoice `INV-TEST-2026-004` added on 13 December 2026, and, uploaded through the upload screen on 14 December 2026, the demo invoice `INV-DEMO-2026-105` and four linked documents: the invoice `INV-GRAPH-201`, a contract, a policy and a payment report) and 6 suppliers (counted by supplier ID). Invoice figures come from the Knowledge Base's last ingestion.
  Invoices are found by the S3 folder name `invoices`. The graph shows what AWS Context holds (162 entities and 232 relationships when last read on 14 December 2026: 21 extracted entities and 18 document nodes, 110 ontology class and property nodes, 5 datatype nodes, 6 canonical supplier nodes added by entity resolution, an API node and a retrieval instruction; no Supplier to Contract to Invoice links).
- **The invoice parser reads a `Field | Value` table first and, for what is missing, explicitly labelled running text and, last, the printed lines of the PDF itself** (strict rules, nothing guessed; see `docs/04_API_Documentation.md`). An uploaded invoice whose layout it cannot read is reported as unreadable and makes the invoice cards on the Overview "unavailable", not wrong. The status of `INV-TEST-2026-004` is not read because nothing marks where it ends.
- **The graph text is too small to read at fit view** (162 entities). Zoom in, or choose an entity from the list. Relationship labels appear once you zoom in, or for the entity you select.
- **Tested in Microsoft Edge on Windows only**, at three screen sizes, without a screen reader. The code has not been tested
  with a restricted IAM role.
- **The Markdown renderer is hand-written.** It covers the common syntax. A library would cover more but needs your approval.

## Future improvements

| Improvement | Why |
|-------------|-----|
| Reproduce and settle the unexplained health answer | Fire the four first-load requests at a fresh backend and record which health check fails |
| Test with a restricted IAM role | Prove the documented minimum policy is enough (needs an IAM change, so it needs your approval) |
| A larger assistant question set with expected answers | Measure answer quality instead of one question per run |
| Approve `react-markdown` with `remark-gfm` (raw HTML disabled) | Wider Markdown coverage than the hand-written renderer |
| A focus mode in the graph (one entity and its neighbours) and remembered positions | Easier reading on small screens |
| Search inside the PDFs | Documents search is by name and category only |
| Find invoices by their content, not by the folder name | Stop depending on the `invoices` folder |
| Show when the Knowledge Base last synced | Make stale invoice data visible |
| Run the unit tests, recorded end-to-end checks and `npm run docs` on every change | There is no automated pipeline yet |
| More browsers, screen sizes and an accessibility audit | Coverage today is Edge on Windows |

The full table, with notes on what needs approval, is in `docs/05_Implementation_Guide.md` (section 7).

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| Screens say "AWS credentials are not available", or the API returns `503 aws_credentials_unavailable` | `aws sso login`, then **restart the backend**, then reload the page |
| Frontend says "Cannot reach the backend" | Start the backend (section 2) |
| Vite says port 5173 is in use | Another dev server holds it. Close it. The port is fixed because of CORS |
| The backend cannot start: port 8000 is in use | A previous backend is still running, sometimes as a leftover `python.exe` after the editor's process tool stopped it. Stop it, then start again |
| Sidebar says "AWS partly unavailable" | Open **Details** in the sidebar to see which check failed, or click the refresh icon |
| The PDF preview is blank | The link lasts 5 minutes and stops working when the credentials expire. Press **Get a fresh link** |
| The Knowledge Graph takes a long time the first time | About 25 seconds. It is cached for 2 minutes. **Reload from AWS** forces a fresh read |
| `npm run e2e` says the frontend or backend is not running | Start it (section 2) and run again |

More in `docs/05_Implementation_Guide.md` (section 5).

## Documentation

- [01 Project overview](docs/01_Project_Overview.md): the problem, objectives, scope, data principles and milestones
- [02 System architecture](docs/02_System_Architecture.md): layers, request flow per screen, security controls, how it is tested
- [03 AWS configuration](docs/03_AWS_Configuration.md): the reused resources, permissions, and what was found in AWS
- [04 API documentation](docs/04_API_Documentation.md): every endpoint, with real example responses
- [05 Implementation guide](docs/05_Implementation_Guide.md): setup details, tests, troubleshooting, limitations, future improvements
- [End-to-end checks](frontend/e2e/README.md): how the browser, contract, scan and docs checks work
