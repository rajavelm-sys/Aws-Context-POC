# End-to-end checks

These checks drive the real application in a real browser (headless Microsoft Edge, controlled over the DevTools
protocol) and compare what is on screen with what the backend returns. They add **no dependency**: they use Node's
built-in `fetch` and `WebSocket`.

## Run them (PowerShell, from `frontend`)

Start the frontend in one window (`npm run dev`) and, for anything except `recorded` and `scan`, the backend in another
(see the project `README.md`). Then:

```powershell
npm run e2e            # everything that can run right now, with a summary
npm run e2e:recorded   # the four screens on recorded API answers. Needs only the frontend. No AWS
npm run e2e:backend    # the screens against the real backend while AWS is signed OUT (skips itself when signed in)
npm run e2e:live       # the screens against live AWS (needs AWS signed in; read-only)
npm run contract       # the frontend's API calls against the running backend's published API. No AWS
npm run scan           # hard-coded data, risky code patterns, dependencies, credentials. Needs nothing running
npm run docs           # links, file paths and PowerShell blocks in the documentation. Needs nothing running
```

`npm run e2e` looks at what is available and decides: the live check is skipped (not failed) when AWS is not signed in,
and the signed-out check is skipped when it is. Results and screenshots go to `e2e/.out` (git-ignored, safe to delete).
The exit code is 1 only when a check failed.

## What each one proves

| Command | Specs | Checks | What it proves |
|---|---|---|---|
| `scan` | `scan.mjs` | 10 | No real AWS data is hard-coded in `frontend/src` (the values to look for come from the fixtures, `backend/.env.example` and the backend ground-truth file, not from this repository's code). No browser storage, HTML injection, `eval` or stray `console` output. The only web address is the default backend address. The frontend uses exactly the approved libraries. No credential, session token or presigned link is in any project file, result or screenshot |
| `docs` | `docs.mjs` | 7 | Every relative link in every Markdown file resolves. Every file path named in the documentation exists. Every PowerShell command block parses with PowerShell's own parser. No leftover placeholder or stale status wording (a table cell that still says a milestone is pending, to-do markers, the old setup-page wording). Every file in `docs/` is linked from the README |
| `recorded` | `overview`, `overview-states`, `documents`, `deletion`, `cleanup`, `upload`, `ingestion-status`, `assistant`, `graph`, `graph-full`, `gaps` | 472 | Every screen renders and behaves correctly: figures, chart, tables, search and filter, PDF preview and link expiry, chat, safe rendering of hostile model output, graph drawing, zoom, pan, fit view, selection of entities and relationships, loading, empty, error and incomplete states, phone layout. `graph` replays a small 30-entity answer. `graph-full` replays the whole graph (146 entities, 219 relationships) and compares the boxes and lines on screen with the data by ID |
| `contract` | `contract.mjs` | 32 | Every URL, method, query parameter and response field the frontend uses exists in the backend's `/openapi.json`; the question length limit matches; errors have the standard envelope; CORS allows the frontend |
| `backend` | `real-backend.mjs` | 15 | With AWS signed out, the real backend's genuine 503 and "degraded" health are explained on every screen, with a retry |
| `live` | `live.mjs` | 29 | With AWS signed in, each screen equals what the API returns at that moment, a real PDF displays in the preview (S3 answers `200 application/pdf`), the graph matches, and one real assistant question is answered with citations to real documents |

## How the "recorded" checks work

`lib/mock.mjs` answers the browser's requests to `http://127.0.0.1:8000/api/*` itself (using the browser's request
interception), so no backend or AWS is needed. The answers come from `fixtures/*.json`, which are **real responses of
the live API**. Failures, slow answers and bad data are injected on purpose to exercise the error states. The preview
link in these checks points at the dev server, never at AWS.

## Keep the fixtures current

```powershell
npm run e2e:record     # needs the backend running and AWS signed in
```

It re-reads `/api/documents`, `/api/dashboard/overview` and `/api/graph` (all read-only), refuses to write anything
unless AWS is healthy, the graph is complete and nothing looks like a credential, and tells you which files changed.
Review the change before you commit it. If the documents in S3 change, the backend ground truth
(`backend/tests/integration/ground_truth.py`) and these fixtures both need the same update.

`fixtures/graph.json` is **not** re-recorded. It is the 30-entity answer that `specs/graph.mjs` is written for (it counts
entities by name). The recorder writes `fixtures/graph_full.json`, which `specs/graph-full.mjs` compares with the screen
by ID, so it does not depend on what the graph contains.

## Safety rules the checks follow

- URLs are redacted before anything is printed or stored (`lib/cdp.mjs`): a presigned S3 link is a credential.
- Nothing here changes AWS. The live spec only reads, and asks the assistant one question (a few cents of Bedrock use).
- A check that cannot run in the current situation is reported as `SKIPPED`, never as passed.
- Edge is found automatically in the usual install folders. Set `EDGE_PATH` to use another install.

## Files

```
e2e/
  run.mjs              the runner (suites, preflight, summary)
  scan.mjs             static safety scans
  contract.mjs         frontend calls against /openapi.json
  record-fixtures.mjs  re-record the fixtures from the live API
  lib/env.mjs          addresses, folders, finding Edge
  lib/cdp.mjs          the browser driver and the result reporter
  lib/mock.mjs         request interception and the fixture loader
  specs/*.mjs          one file per screen or situation
  fixtures/*.json      recorded live responses
  .out/                results and screenshots (git-ignored)
```
