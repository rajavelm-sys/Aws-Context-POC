// The processing status of a document on the Documents screen: Knowledge Base step and AWS Context step, polling,
// errors, retry, and the refresh of the document list and the graph.
//
// The COMPLETED answer is the recorded answer of the live API (fixtures/ingestion_status_completed.json).
// The PROCESSING, FAILED, error and unexpected answers below are TEST-ONLY variations of it: a live PROCESSING or
// FAILED state cannot be produced safely without changing AWS. They exist only in this file, never in the application.
import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { error, healthBody, installMock, isIngestionStatusPath, ok, recorded } from '../lib/mock.mjs'
import { APP } from '../lib/env.mjs'

const report = reporter('ingestion-status')
const documents = recorded('documents.json')
const overview = recorded('overview.json')
const graph = recorded('graph.json')
const live = recorded('ingestion_status_completed.json')
const [docA, docB] = documents.documents.filter((d) => d.category === 'invoices')

const completed = (id) => ({ ...live, document_id: id })
const processing = (id, seconds) => ({ ...live, document_id: id, status: 'CONTEXT_PROCESSING', context_status: 'PROCESSING', reason: 'waiting_for_context', message: 'test-only backend message', context_node_id: null, poll_after_seconds: seconds })
const FAILED_TEXT = 'Test-only: AWS Context did not receive the node within the wait.'
const failedContext = (id) => ({ ...live, document_id: id, status: 'FAILED', context_status: 'FAILED', reason: 'context_not_updated', error_code: 'context_not_updated', error_message: FAILED_TEXT, message: FAILED_TEXT, context_node_id: null, poll_after_seconds: null })

// What the next status request gets. Each scenario sets `script`; every request is logged with its time.
let script = (id) => ok(completed(id))
const statusCalls = []
let documentCalls = 0
const graphPaths = []
const idOf = (path) => decodeURIComponent(path.split('/')[3])

const browser = await launch({ width: 1366, height: 900 })
const mock = await installMock(browser, [
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p === '/api/documents', respond: () => (documentCalls++, ok(documents)) },
  { match: (p) => /^\/api\/documents\/[^/]+\/preview$/.test(p), respond: (p) => ok({ document_id: idOf(p), url: 'http://localhost:5173/favicon.svg?link=1', expires_in_seconds: 300, expires_at: new Date(Date.now() + 300_000).toISOString() }) },
  { match: (p) => p === '/api/dashboard/overview', respond: () => ok(overview) },
  { match: (p) => p.startsWith('/api/graph'), respond: (p) => (graphPaths.push(p), ok(graph)) },
  {
    match: isIngestionStatusPath,
    respond: (p) => {
      const id = idOf(p)
      statusCalls.push({ id, at: Date.now() })
      return script(id, statusCalls.filter((c) => c.id === id).length)
    },
  },
])

const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.trim().replace(/\\s+/g, ' ') : null)
    const row = (step) => {
      const el = document.querySelector('.ingest-row[data-step=' + step + ']')
      return el ? { badge: text(el.querySelector('.badge')), message: text(el.querySelector('.ingest-message')), button: text(el.querySelector('.btn')), alert: !!el.querySelector('[role=alert]') } : null
    }
    return {
      path: location.pathname + location.search,
      panel: !!document.querySelector('.ingest'),
      loading: text(document.querySelector('.ingest .state-loading')),
      error: document.querySelector('.ingest .state-error') ? { title: text(document.querySelector('.ingest .state-error h2')), body: text(document.querySelector('.ingest .state-error')), button: text(document.querySelector('.ingest .state-error .btn')) } : null,
      ingestion: row('ingestion'),
      context: row('context'),
      frame: !!document.querySelector('.pdf-frame'),
      rows: document.querySelectorAll('table.table tbody tr').length,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    }
  })()`)

const open = async (doc) => {
  statusCalls.length = 0
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(doc.document_id)}`)
  await browser.waitFor(`!!document.querySelector('.details')`, { label: 'details panel' })
}
const callsFor = (id) => statusCalls.filter((c) => c.id === id)
const gaps = (list) => list.slice(1).map((c, i) => (c.at - list[i].at) / 1000)

try {
  // ---- 1. A document that is already in the graph (recorded live answer) ---------------------------------------
  script = (id) => ok(completed(id))
  documentCalls = 0
  await open(docA)
  await browser.waitFor(`!!document.querySelector('.ingest-row[data-step=context] .badge')`, { label: 'status shown' })
  let ui = await read()
  report.check('a document in the graph shows the Knowledge Base step as Indexed', ui.ingestion?.badge === 'Indexed', JSON.stringify(ui.ingestion))
  report.check('and the Agent Context step as Completed, with the required sentence', ui.context?.badge === 'Completed' && ui.context.message === 'Knowledge graph updated successfully.', JSON.stringify(ui.context))
  report.check('the two steps are separate rows', Boolean(ui.ingestion) && Boolean(ui.context) && ui.ingestion.badge !== ui.context.badge)
  report.check('no "Check again" button and no alert on a completed document', ui.context.button === null && !ui.context.alert)
  await browser.screenshot('ingestion_completed')
  await sleep(3500)
  report.check('polling does not start for a final status: one request only', callsFor(docA.document_id).length === 1, String(callsFor(docA.document_id).length))
  report.check('the document list is not reloaded when nothing changed', documentCalls === 1, String(documentCalls))
  await browser.click('.details-body > .btn-primary')
  await browser.waitFor(`!!document.querySelector('.pdf-frame')`, { label: 'preview' })
  ui = await read()
  report.check('the PDF preview still works next to the status panel', ui.frame && ui.panel)
  await browser.eval(`document.querySelector('a[href="/graph"]').click()`)
  await browser.waitFor(`document.title.startsWith('Knowledge Graph')`, { label: 'graph page' })
  await sleep(500)
  report.check('the graph is read normally (no refresh) when no status changed', graphPaths.length >= 1 && graphPaths.every((p) => p === '/api/graph'), JSON.stringify(graphPaths))

  // ---- 2. PROCESSING, then COMPLETED: the delay comes from the backend ------------------------------------------
  const delays = [2, 3] // seconds the (test) backend asks for after the first and second answer
  script = (id, n) => ok(n <= delays.length ? processing(id, delays[n - 1]) : completed(id))
  documentCalls = 0
  graphPaths.length = 0
  await open(docA)
  await browser.waitFor(`!!document.querySelector('.ingest-row[data-step=context] .badge')`, { label: 'status shown' })
  ui = await read()
  report.check('PROCESSING shows the required sentence', ui.context?.badge === 'Processing' && ui.context.message === 'Document indexed. Updating knowledge graph...', JSON.stringify(ui.context))
  report.check('while processing, the Knowledge Base step already says Indexed', ui.ingestion?.badge === 'Indexed')
  report.check('the backend message is not shown instead of the required sentence', !JSON.stringify(ui).includes('test-only backend message'))
  await browser.screenshot('ingestion_processing')
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Completed'`, { timeout: 15_000, label: 'completed' })
  const polled = callsFor(docA.document_id)
  const g = gaps(polled)
  report.check('three requests were made until COMPLETED', polled.length === 3, String(polled.length))
  report.check('the first wait is the 2 seconds the backend asked for (not a fixed interval)', g[0] >= 1.8 && g[0] < 3.2, g[0]?.toFixed(2))
  report.check('the second wait is the 3 seconds the backend asked for', g[1] >= 2.8 && g[1] < 4.2, g[1]?.toFixed(2))
  ui = await read()
  report.check('after COMPLETED the sentence is "Knowledge graph updated successfully."', ui.context.message === 'Knowledge graph updated successfully.')
  await sleep(4500)
  report.check('polling stopped after COMPLETED', callsFor(docA.document_id).length === 3, String(callsFor(docA.document_id).length))
  report.check('the document list was read again when the status changed', documentCalls >= 2, String(documentCalls))
  ui = await read()
  report.check('the list is still shown after that reload (no flash of an empty page)', ui.rows === documents.total, String(ui.rows))
  graphPaths.length = 0
  await browser.eval(`document.querySelector('a[href="/graph"]').click()`)
  await browser.waitFor(`document.title.startsWith('Knowledge Graph')`, { label: 'graph page' })
  await sleep(500)
  report.check('the Knowledge Graph screen then reads AWS again with refresh=true', graphPaths[0] === '/api/graph?refresh=true', JSON.stringify(graphPaths))

  // ---- 3. FAILED shows the backend message, stops, and can be checked again -------------------------------------
  script = (id, n) => ok(n === 1 ? processing(id, 1) : n === 2 ? failedContext(id) : completed(id))
  documentCalls = 0
  await open(docA)
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Failed'`, { timeout: 15_000, label: 'failed' })
  ui = await read()
  report.check('FAILED shows the backend error message exactly', ui.context.message === FAILED_TEXT, JSON.stringify(ui.context))
  report.check('the failure is announced as an alert', ui.context.alert === true)
  report.check('the Knowledge Base step is still Indexed (the steps are separate)', ui.ingestion.badge === 'Indexed')
  report.check('a "Check again" button is offered', ui.context.button === 'Check again')
  await browser.screenshot('ingestion_failed')
  await sleep(3500)
  report.check('polling stopped after FAILED', callsFor(docA.document_id).length === 2, String(callsFor(docA.document_id).length))
  report.check('the list was read again when the status changed', documentCalls >= 2, String(documentCalls))
  await browser.click('.ingest-row[data-step=context] .btn')
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Completed'`, { timeout: 10_000, label: 'completed after check again' })
  ui = await read()
  report.check('"Check again" asks once more and shows the new status', callsFor(docA.document_id).length === 3 && ui.context.message === 'Knowledge graph updated successfully.' && ui.context.button === null, String(callsFor(docA.document_id).length))

  // ---- 4. Network failure, then retry ----------------------------------------------------------------------------
  let down = true
  script = (id) => (down ? { networkError: true } : ok(completed(id)))
  await open(docA)
  await browser.waitFor(`!!document.querySelector('.ingest .state-error')`, { label: 'error shown' })
  ui = await read()
  report.check('a network failure is explained in the panel', /Cannot reach the backend/.test(ui.error?.body ?? '') && ui.error.title === 'The processing status could not be read', JSON.stringify(ui.error)?.slice(0, 200))
  report.check('the error offers "Try again"', ui.error.button === 'Try again')
  report.check('no status rows are shown next to the error', ui.ingestion === null && ui.context === null)
  await browser.screenshot('ingestion_network_error')
  await sleep(3500)
  report.check('there is no automatic retry loop after an error', callsFor(docA.document_id).length === 1, String(callsFor(docA.document_id).length))
  down = false
  await browser.click('.ingest .state-error .btn')
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Completed'`, { timeout: 10_000, label: 'recovered' })
  ui = await read()
  report.check('"Try again" recovers and shows the status', ui.error === null && ui.context.badge === 'Completed')

  // ---- 5. API error, and an answer that is not a status -----------------------------------------------------------
  script = () => error(503, 'aws_credentials_unavailable', 'Test-only: the AWS credentials have expired.')
  await open(docA)
  await browser.waitFor(`!!document.querySelector('.ingest .state-error')`, { label: 'api error' })
  ui = await read()
  report.check('an API error shows the backend message and code', /Test-only: the AWS credentials have expired\./.test(ui.error.body) && /aws_credentials_unavailable/.test(ui.error.body) && /503/.test(ui.error.body), ui.error.body.slice(0, 220))
  report.check('the document list and preview button still work after a status error', ui.rows === documents.total && ui.panel)
  script = () => ok({})
  await open(docA)
  await browser.waitFor(`!!document.querySelector('.ingest .state-error')`, { label: 'unexpected answer' })
  ui = await read()
  report.check('an answer without a status is reported, not guessed at', /not with a processing status/.test(ui.error.body) && ui.context === null, ui.error.body.slice(0, 200))

  // ---- 6. Changing the document cancels the polling of the first ---------------------------------------------------
  script = (id) => ok(processing(id, 1))
  await open(docA)
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Processing'`, { label: 'processing' })
  await browser.eval(`[...document.querySelectorAll('table.table tbody tr')].find((r) => r.textContent.includes(${JSON.stringify(docB.name)})).querySelector('.link-button').click()`)
  await sleep(300)
  const aAfterSwitch = callsFor(docA.document_id).length
  await sleep(3500)
  report.check('after choosing another document the first one is no longer polled', callsFor(docA.document_id).length === aAfterSwitch, `${aAfterSwitch} -> ${callsFor(docA.document_id).length}`)
  report.check('the other document is polled instead', callsFor(docB.document_id).length >= 2, String(callsFor(docB.document_id).length))
  await browser.click('.details .btn-icon')
  await sleep(300)
  const bAfterClose = callsFor(docB.document_id).length
  await sleep(3000)
  report.check('closing the panel stops the polling', callsFor(docB.document_id).length === bAfterClose, `${bAfterClose} -> ${callsFor(docB.document_id).length}`)

  // ---- 7a. Regression: status panel and PDF preview side by side must not share a React key -------------------------
  // Found in the live run of Milestone 14: both were children of the same parent with key = document id, so React
  // logged "Encountered two children with the same key" as soon as View PDF was pressed.
  script = (id) => ok(completed(id))
  const consoleBefore = browser.events.console.length
  await open(docA)
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Completed'`, { label: 'completed' })
  await browser.click('.details-body > .btn-primary')
  await browser.waitFor(`!!document.querySelector('.pdf-frame')`, { label: 'preview' })
  await sleep(1500)
  const logged = browser.events.console.slice(consoleBefore).filter((c) => c.type === 'error' || c.type === 'warning')
  const keyClash = logged.filter((c) => /same key|unique "key"|duplicate key/i.test(c.text ?? ''))
  report.check('opening View PDF next to the status panel logs no duplicate React key error or warning', keyClash.length === 0, JSON.stringify(keyClash).slice(0, 300))
  report.check('opening a document and View PDF logs no console error or warning at all', logged.length === 0, JSON.stringify(logged).slice(0, 300))
  ui = await read()
  report.check('the PDF preview and the Agent Context status panel are both visible', ui.frame === true && ui.panel === true && ui.context?.badge === 'Completed', JSON.stringify({ frame: ui.frame, panel: ui.panel, context: ui.context?.badge }))
  const visible = await browser.eval(`(() => { const box = (s) => { const r = document.querySelector(s)?.getBoundingClientRect(); return r ? r.width > 0 && r.height > 0 : false }; return { frame: box('.pdf-frame'), status: box('.ingest') } })()`)
  report.check('both are actually rendered on screen with a size', visible.frame && visible.status, JSON.stringify(visible))
  await browser.screenshot('ingestion_preview_with_status')

  // ---- 7. Layout --------------------------------------------------------------------------------------------------
  script = (id) => ok(failedContext(id))
  await open(docA)
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Failed'`, { label: 'failed' })
  await browser.viewport(390, 844, true)
  await sleep(400)
  ui = await read()
  report.check('on a phone the status panel causes no sideways scroll', ui.overflow <= 0, String(ui.overflow))
  await browser.screenshot('ingestion_failed_390')
  await browser.viewport(1366, 900, false)

  const warnings = browser.events.console.filter((c) => c.type === 'warning')
  report.check('no unexpected console warnings', warnings.length === 0, JSON.stringify(warnings).slice(0, 300))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 300))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
} catch (e) {
  report.check('script ran to the end', false, e.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
