# 02. System Architecture

> This describes the finished system. The backend was verified against the real AWS resources (unit tests with mocked AWS,
> plus 13 live read-only integration tests). The graph fix that leaves a failed node type out of the counts is covered by
> unit tests only: a healthy live run never has a failing search. The four screens were checked in a real browser against
> recorded responses, against the real backend with expired credentials, and against live AWS. How far that verification goes,
> and one unexplained health-check answer, are in `05_Implementation_Guide.md` (sections 4 and 6).

## Overview

```
 Browser (React, http://localhost:5173)
        |  Axios, JSON over HTTP (CORS: localhost:5173 only)
        v
 FastAPI backend (http://127.0.0.1:8000)
   api/  ->  services/  ->  aws/  ->  boto3 clients
        |
        |  AWS CLI credential chain (no keys in code or .env), region us-east-1
        v
 +-----------------+   +----------------------------+   +---------------------------+
 | Amazon S3       |   | Bedrock Knowledge Base     |   | AWS Context               |
 | PDF documents   |   | retrieval + generation     |   | Agent Context graph       |
 +-----------------+   +----------------------------+   +---------------------------+
```

The browser never calls AWS directly and holds no credentials. The only AWS-hosted content it touches is a
short-lived presigned S3 URL, which the PDF preview iframe loads.

## Backend layers (`backend/app`)

| Layer | Folder | Responsibility |
|-------|--------|----------------|
| Entry point | `main.py` | App factory, CORS, uniform error envelope, router registration |
| Configuration | `config.py` | Environment variables (python-dotenv) validated with Pydantic. Fails fast with a readable message |
| Dependencies | `dependencies.py` | FastAPI `Depends` providers. Each service is created once per process (so its cache is shared) and tests replace it with a version built on stubbed AWS clients |
| HTTP API | `api/` | One router per feature. Validates input, calls a service, returns a schema |
| Business logic | `services/` | `document`, `invoice`, `assistant`, `graph`, `dashboard`, `health`. Turn AWS data into API models. No HTTP details |
| AWS access | `aws/` | `aws_clients.py` (client factory), `read_only_guard.py`, and `s3_service`, `bedrock_service`, `context_service` (thin wrappers that return plain objects) |
| Contracts | `schemas/` | Pydantic request, response and error models |
| Utilities | `utils/` | `validators.py` (S3 key, document id, question, invoice number), `exceptions.py` (error types and AWS error translation), `cache.py` (small TTL cache) |

### AWS clients

`aws/aws_clients.py` creates one boto3 session and lazily caches these clients (service names verified against the
installed botocore 1.44.23):

| Client | boto3 service name | Use |
|--------|--------------------|-----|
| S3 | `s3` (SigV4 forced) | list PDFs, read metadata, presign preview URLs |
| Knowledge Base runtime | `bedrock-agent-runtime` | `AgenticRetrieveStream` (assistant answers with citations) and `GetDocumentContent` (parsed invoices). `Retrieve` is allowed but only used by `verify_aws.py` |
| Knowledge Base control plane | `bedrock-agent` | read-only configuration lookups |
| AWS Context | `context` | read entities and relationships with `SearchAgentContext` and `TraverseAgentContext` (protocol `smithy-rpc-v2-cbor`) |
| STS | `sts` | `GetCallerIdentity` only, to show which identity is in use |

Creating a client makes no AWS call. Only the local service model is loaded.

### Error handling

Every error response has the same shape, whether it comes from the application, an AWS failure, request
validation or the framework (404, 405):

```json
{ "error": { "code": "aws_access_denied", "message": "...", "details": { } } }
```

AWS errors are translated by `utils/exceptions.py`:

| AWS situation | HTTP | `code` |
|---------------|------|--------|
| Identity lacks a permission | 403 | `aws_access_denied` (names the operation and the IAM action when AWS reports it) |
| Missing, expired or invalid credentials | 503 | `aws_credentials_unavailable` |
| Throttling | 429 | `aws_throttled` |
| Resource not found | 404 | `not_found` |
| Timeout | 504 | `aws_timeout` |
| Any other AWS error | 502 | `aws_service_error` |
| Ambiguous data (duplicated invoice number) | 409 | `conflict` |
| Invalid request | 400 / 422 | `validation_error` |
| Unexpected failure | 500 | `internal_error` (no internals leaked, details go to the backend log) |

Error codes are compared case-insensitively, because errors raised inside a Bedrock event stream arrive as
`accessDeniedException` (lower-case first letter) while ordinary API errors use `AccessDeniedException`.

The catch-all handler is registered inside the CORS layer on purpose. Otherwise a 500 response would carry no CORS
header and the browser would report a misleading network error instead of the real status. A test covers this.

### Security controls

- Credentials come only from the AWS CLI credential chain. They are not in code, `.env` or any response.
- The S3 bucket always comes from configuration. Client-supplied document ids are base64url-encoded S3 keys that
  are decoded and checked against the configured prefix (no `..`, no backslashes, no control characters, `.pdf` only).
- Presigned preview URLs are SigV4, short-lived (default 300 s, limited to 60 to 900 s) and never public. The preview
  response is sent with `Cache-Control: no-store`.
- Keys are validated twice: when the document id is decoded (API layer) and again inside `S3Service` (defense in depth).
- The one URL the backend fetches itself (the extracted-document download that `GetDocumentContent` returns) must be
  `https` on `*.amazonaws.com`. Redirects are refused, the size is capped and there is a timeout. It is never logged.
- Assistant answers and error messages are text. The frontend must not insert them as HTML.
- CORS allows `GET`, `POST`, `OPTIONS` from the configured frontend origin only, without credentials.
- Only read operations are called, plus two approved writes (uploading a new document to S3 and starting a Knowledge Base ingestion job), enforced by the guard on every client.

## Frontend (`frontend/src`)

React 19 with Vite 8, plain JavaScript and CSS. Dark navy sidebar, light content area, responsive down to phone width
(table rows turn into cards, the sidebar becomes a top bar). Every screen is its own chunk, loaded when first opened, so the
first page does not carry React Flow or Recharts.

| Folder | Responsibility |
|--------|----------------|
| `api/` | `client.js` (Axios, one timeout per kind of request), `endpoints.js` (one function per backend endpoint; an identical GET that is already running is shared), `errors.js` (every failure becomes `{ status, code, message, details }`) |
| `hooks/` | `useApi` loads data and tracks loading and failure, keeping the previous data while a reload runs. `usePageTitle` |
| `chat/` | `useComparison` holds the screen state of the AI Assistant. The conversation itself is in the backend database (SQLite); the browser only keeps the conversation id in the address (`?c=`). Nothing is written to browser storage |
| `components/` | `layout` (sidebar, AWS status chip), `ui` (banner, error, empty and loading states, metric card, error boundary), `documents`, `assistant`, `graph`, `markdown` |
| `lib/` | Logic without React, covered by unit tests: `markdown.js`, `graph.js`, `format.js`, `documents.js` |
| `pages/` | The four screens |
| `e2e/` (next to `src`) | End-to-end checks, not part of the application: a browser driver and request mock (`lib/`), one spec per screen (`specs/`), recorded live responses (`fixtures/`), the contract and safety scans, and the runner (`run.mjs`). No added dependency. See `e2e/README.md` |

| Screen | Data source | Notes |
|--------|-------------|-------|
| Overview | `GET /api/dashboard/overview` | A metric that is `unavailable` shows "Unavailable" and its reason. A real 0 shows as 0 |
| Documents | `GET /api/documents`, `GET /api/documents/{id}/preview` | Search and category filter run in the browser. The selected document and the open preview are in the address (`?doc=...&view=pdf`), so other screens can link to a PDF |
| AI Assistant | `POST /api/comparison/ask/stream` (newline-delimited JSON, one `result` event per system as it finishes), `GET /api/comparison/conversations`, `GET /api/comparison/conversations/{id}` | The stream is read with `fetch`; each system has its own 140 s limit in the backend. One question at a time. There is no rating endpoint: nothing collects or stores ratings |
| Knowledge Graph | `GET /api/graph` | 90 s timeout (about 25 s on the first read, then cached for 2 minutes). "Reload from AWS" sends `refresh=true` |

Timeouts: 30 s by default, 90 s for the graph, 150 s for the assistant.

### Rules the frontend follows

- **Nothing the model writes becomes HTML.** Answers are Markdown from a language model, so they are untrusted. A small
  parser (`lib/markdown.js`, no dependency) turns the text into a plain data tree, and `components/markdown` draws only the
  node types it knows with React elements. Raw HTML is shown as text. Links are clickable only for `http`, `https` and
  `mailto`, open in a new tab with `noopener`, and images are never loaded (only their alt text is kept). Input over 100,000
  characters, and nesting deeper than the limits, are handled without hanging the page (tested).
- **A preview link is a credential.** It is kept in memory only, never logged or stored, loaded in an iframe that sends no
  referrer, and never reused after it expires. When the link's time is up the screen says so and offers a fresh one.
- **Honest states.** Every screen has a loading state, an error state that explains the cause (expired credentials, missing
  IAM permission, backend not running) with a way to retry, and an empty state. A figure that is not available is never
  drawn as 0.
- **No data in the code.** Categories, entity types, colours, legend and layout positions are all computed from the API
  response. The suggested assistant questions are prompts, not data.

### Knowledge Graph drawing

The graph is drawn from the response alone, as a force-directed network on a light (`#F5F5F3`) canvas, in the style of the
AWS Context console. Every entity is a filled circle in the colour of its type, with its name beside it; the circle is bigger the
more entities it is connected to. The layout (`frontend/src/lib/forceLayout.js`, no added library) is a small force simulation:
relationships pull their two entities together, every entity pushes the others away up to a limited range, and a weak pull to the
middle keeps unconnected entities on the canvas. Each circle and its name are kept apart as one box, so neither circles nor names
overlap. The start positions come from the sorted data, never from chance, so the same graph always gives the same picture, and
the simulation is settled before the first drawing.

Lines are thin and grey and run from the border of one circle to the border of the other. An arrow is drawn only for a relationship
type that has a direction: `RELATED_TO` ("general relationship") and `SAME_AS` (an equivalence) have none, so the current graph,
which has only those two types, has no arrows. Relationship names appear when a line is hovered or an entity is selected. A
relationship listed twice, or an undirected one listed in both directions, is drawn once.

The canvas can be zoomed (buttons and mouse wheel), panned by dragging the background, and fitted to the screen. An entity can be
dragged: it stays where it is dropped and the others move out of its way; "Reset layout" forgets every dragged position. Selecting an
entity outlines it in blue, keeps its neighbours and relationships in colour and fades the rest; the panel on the right shows its
name, type, ID, the ontology of the Agent Context (from `GetAgentContext`, returned as `ontologies` by `GET /api/graph`), every
property, every relationship and the connected entities. The legend (bottom left) lists each type with its number of entities and
can turn a type off. Entities AWS Context gave no name (the `canonical:` entities that entity resolution creates) get a label built
from their type and the start of their ID, shown in italics.

Colours are fixed per type name (Document purple, Organization green, Project blue, Service teal, Decision orange, and one of its own
for every other type of the ontology), so a type looks the same whatever else is in the graph. Nothing is renamed, retyped or added.

## Request flow by screen

The browser talks only to the backend. The backend talks to AWS through guarded clients: reads, and two approved writes (a new document is uploaded to S3, and an ingestion job is started). The one exception is the
PDF preview: the backend signs a short-lived link and the browser loads that link from S3 directly.

```
 Browser (React)                   Backend (FastAPI)                         AWS
 ---------------                   -----------------                         ---
 Axios ---- JSON over HTTP ---->   router -> service -> AWS wrapper ----->   boto3 clients (read-only guard)
       <--- JSON, or the error     translates AWS errors into the            S3 | Bedrock | AWS Context
            envelope (section      standard envelope
            "Error handling")
 iframe ---- presigned link (PDF preview only, expires in 5 minutes) ----->  S3
```

| The user... | The browser calls | The backend does | AWS operations | The screen shows |
|-------------|-------------------|------------------|----------------|------------------|
| Opens the app (and every 30 s of cache expiry) | `GET /api/health` | Four checks in parallel, 10 s limit, cached 30 s | `sts:GetCallerIdentity`, one `s3:ListObjectsV2`, `bedrock-agent:GetKnowledgeBase`, `context:GetAgentContext` | The sidebar status and its details |
| Opens **Overview** | `GET /api/dashboard/overview` | One S3 listing for counts, categories and recent documents. Reads each invoice and sums the outstanding amount only if the data is complete and consistent | `s3:ListObjectsV2`; for each invoice `bedrock-agent-runtime:GetDocumentContent` plus an HTTPS download of the extracted JSON | Four figures (or "Unavailable" with a reason), the chart, the recent documents |
| Opens **Documents** | `GET /api/documents` | Lists the PDFs under the prefix, derives the category and an opaque id | `s3:ListObjectsV2` | The table. Search and category filter run in the browser |
| Presses **View PDF** | `GET /api/documents/{id}/preview` | Validates the id, checks the object exists, signs a link locally (SigV4, 300 s, inline PDF) | `s3:HeadObject`. The browser then fetches the link from S3 (`GetObject`, authorised by the signature) | An iframe. When the link expires the screen says so and requests a new one |
| Asks the **AI Assistant** | `POST /api/comparison/ask/stream` | Validates the question, loads the saved conversation, sends the same question and each system's own earlier answers to the Knowledge Base (`AgenticRetrieveStream`) and to AWS Context (`AgenticRetrieveStream`, trace storage off) at the same time, and saves both results | `bedrock-agent-runtime:AgenticRetrieveStream`, `context:AgenticRetrieveStream` | Both answers with sources, citations, retrieved context, graph elements (AWS Context), response times and per-system errors |
| Opens the **Knowledge Graph** | `GET /api/graph` | Reads the ontology, searches each node type in parallel, traverses one hop from every node, formats nodes and edges | `context:GetAgentContext`, `context:GetOntology`, `context:SearchAgentContext` (per type), `context:TraverseAgentContext` (per node) | The canvas, the legend and the details panel. "Reload from AWS" adds `refresh=true` |

Caching in the backend: parsed invoices 60 s, graph 2 minutes (never when incomplete), health 30 s. Nothing is cached in the
browser beyond the open page. The conversation is kept in memory until the page is reloaded.

If an AWS call fails, the backend answers with the error envelope (for example `503 aws_credentials_unavailable` or
`403 aws_access_denied` naming the missing permission). The screen shows that message, a hint, and a retry button.

Allowed but used only by `scripts/verify_aws.py`, not by the running application: `bedrock-agent:GetDataSource`,
`bedrock-agent:ListIngestionJobs`, `bedrock-agent-runtime:Retrieve`, `context:ListConnections`, `context:ListOntologies` and
`s3:GetObject` (the application never calls it itself; the browser uses it through the presigned link).

## Backend data flows

1. **Documents.** `S3Service` lists the PDFs under the configured prefix (paginated, folder markers and non-PDFs skipped).
   `DocumentService` derives the category from the first S3 folder and the opaque id from the key. The preview call decodes
   and validates the id, confirms the object exists (`HeadObject`), and signs a `GET` URL locally (SigV4, 300 s, inline PDF).
   When the URL expires, or the AWS credentials do, the frontend requests a new one.
2. **Invoices.** `InvoiceService` takes the PDFs in the `invoices` folder and reads each through `GetDocumentContent`
   (EXTRACTED), then downloads the parsed JSON from the short-lived URL AWS returns. Values are read by their printed
   labels. Unreadable documents, missing fields and inconsistencies are reported, never papered over. Parsed invoices are
   cached for 60 seconds while the S3 object is unchanged.
3. **Dashboard.** One S3 listing gives the document count, categories and the five most recent documents, and is handed to
   `InvoiceService`, so the overview lists S3 only once. The outstanding total is produced only from complete, consistent,
   de-duplicated, single-currency invoice data. Anything else is `unavailable` with a reason.
4. **Assistant.** `AssistantService` validates the question, `BedrockService` runs `AgenticRetrieveStream` and reads the
   final `result` event. Only chunks that a citation references become sources, and each one is resolved to an S3 key that
   must validate against the bucket and prefix.
5. **Graph.** `ContextService` reads the agent context and its ontology to learn the node types, and runs two unfiltered searches to learn the node types the ontology does not list (ontology classes and properties, the API node, the retrieval instruction). `GraphService` searches each type in parallel with a `nodeType` filter, then traverses from every node in parallel to collect edges and neighbours, and keeps traversing from each new neighbour until a round finds no new node. Nothing is merged or invented. Ontology types that were searched and have no entities are listed with a count of 0. A type whose search failed is left out of the counts (its count is unknown, not 0). A graph that may be missing data (`complete: false`) is never cached.
6. **Health.** Four cheap parallel calls (identity, one S3 list, knowledge base status, agent context status) under a
   10-second limit, cached for 30 seconds.

## Decisions from the live AWS verification (Milestone 2)

Details and evidence are in [03 AWS Configuration](03_AWS_Configuration.md).

- **Assistant:** `SW7YW3JPGC` is a managed knowledge base, so `RetrieveAndGenerate` cannot be used. The assistant uses
  `bedrock-agent-runtime.AgenticRetrieveStream` with the service-managed model, and reports only the chunks that a citation
  references.
- **Invoices and totals:** read from `GetDocumentContent(EXTRACTED)` (labelled tables), not from model text and not from
  top-k retrieval.
- **Graph:** `SearchAgentContext` has no "list all" mode, so the backend searches each node type separately with a `nodeType` filter. Separate searches give every type its own result limit, so a large type cannot crowd out a small one. The types come from the ontology, from the knowledge-base `Document` type, and from two unfiltered searches that reveal the service-defined types (ontology classes and properties, API, retrieval instruction); no type name is hard-coded except `Document`. Paging runs until the token is absent. Traversal then runs from every node and from each new neighbour until nothing new appears. The graph the console shows is the same: 146 nodes and 219 edges when last read, of which 99 ontology properties and 11 ontology classes with 198 `rdfs:domain` and `rdfs:range` edges, 12 document nodes, 12 suppliers (9 extracted and 3 `canonical`), and 15 `Related To` and 6 `Same As` edges.
- **Categories:** the four S3 folders `contracts`, `invoices`, `payment_policies`, `payment_reports`.
- **Read-only, with two approved writes:** every boto3 client is wrapped by a guard that rejects any operation not on a pinned allowlist before the request
  is built (see `app/aws/read_only_guard.py`). `ExecuteSql` (Glue tables only) and the Context agentic operations are not used.
- **Permissions:** a minimum read-only IAM policy is documented. It was not observed missing anywhere because the current role is
  an administrator.

## How it is tested

Each layer is checked by the cheapest test that can prove it, and the more expensive tests prove the layers above it.

| Layer | What runs | AWS needed | Where |
|-------|-----------|------------|-------|
| Backend logic | 956 unit tests, 132 of them security regression tests (`tests/test_local_security.py`) and 25 operations tests (`tests/test_operations.py`). AWS answers come from botocore's `Stubber` on real clients, so every request is checked against the real AWS service models. The test setup removes every credential source | No | `backend/tests` |
| Backend against real AWS | 13 live tests, read-only. Expected values come from `tests/integration/ground_truth.py`. A final check fails the run if any AWS resource's `updatedAt` changed | Yes | `backend/tests/integration` |
| Frontend logic | 173 unit tests (the upload checks and the invoice fields included): the Markdown parser (including hostile input), graph layout and geometry, formatting, errors, filtering, link checking, the processing status and its polling rules | No | `frontend/tests` |
| The screens in a real browser | Headless Microsoft Edge driven over the DevTools protocol. 394 checks on real responses recorded from the live API, with failures injected on purpose | No | `frontend/e2e/specs` |
| The screens against the real backend | 15 checks while AWS is signed out (the real 503s), and 29 checks while AWS is signed in (figures, a real PDF, the live graph, one real assistant answer) | Signed out / signed in | `frontend/e2e/specs` |
| Frontend and backend agree | 32 checks of the frontend's calls and fields against the running backend's `/openapi.json` | No | `frontend/e2e/contract.mjs` |
| Safety rules | 10 static checks: no real AWS data hard-coded, no browser storage or HTML injection, approved libraries only, no credential anywhere | No | `frontend/e2e/scan.mjs` |
| The documentation | 7 checks: links, file paths, PowerShell syntax, stale wording | No | `frontend/e2e/docs.mjs` |

The browser tests were themselves tested: the real application was broken on purpose in 9 places, and each break was caught
by a specific failing check. The same was done for the Markdown parser and the graph logic (23 breaks). The details and the
results of the final run are in `05_Implementation_Guide.md` (section 4).
