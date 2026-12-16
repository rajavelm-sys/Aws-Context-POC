// The one processing stage of a document on the Documents screen, from Uploaded to Completed or Failed.
//
// The backend is replaced by scripted answers (nothing is uploaded or changed anywhere). The answers are TEST-ONLY variations of the
// recorded live answer (fixtures/ingestion_status_completed.json): a live "extracting" or "failed" state cannot be produced safely.
// What is checked is what the reader sees: the right label for each state, that "Completed" appears only when the answer says the
// Context step is completed, that polling goes on through every unfinished stage, that the graph is read again afterwards, and that
// a failure is shown with its reason and a way to try again.
import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { healthBody, installMock, isIngestionStatusPath, ok, recorded } from '../lib/mock.mjs'
import { APP } from '../lib/env.mjs'

const report = reporter('processing-stages')
const documents = recorded('documents.json')
const overview = recorded('overview.json')
const graph = recorded('graph.json')
const live = recorded('ingestion_status_completed.json')
const doc = documents.documents.find((d) => d.category === 'invoices')

const base = (id) => ({ ...live, document_id: id, context_node_id: null, entities_extracted: null, relationships_extracted: null, error_code: null, error_message: null, reason: null, poll_after_seconds: 1 })
const answers = {
  uploaded: (id) => ({ ...base(id), status: 'UPLOADED', ingestion_status: 'UPLOADED', context_status: null, ingestion_job_id: null, ingestion_job_status: null, knowledge_base_document_status: null, message: 'This document is stored in S3 and has not been ingested yet.', poll_after_seconds: null }),
  waitingKb: (id) => ({ ...base(id), status: 'INGESTION_IN_PROGRESS', ingestion_status: 'INGESTION_IN_PROGRESS', context_status: null, ingestion_job_status: 'STARTING', knowledge_base_document_status: null, message: 'The Knowledge Base is ingesting the documents.' }),
  kbProcessing: (id) => ({ ...base(id), status: 'INGESTION_IN_PROGRESS', ingestion_status: 'INGESTION_IN_PROGRESS', context_status: null, ingestion_job_status: 'IN_PROGRESS', knowledge_base_document_status: null, message: 'The Knowledge Base is ingesting the documents.' }),
  waitingContext: (id) => ({ ...base(id), status: 'CONTEXT_PROCESSING', context_status: 'PROCESSING', reason: 'waiting_for_context', message: 'The document is indexed. Waiting for its Document node to appear in AWS Context.' }),
  extracting: (id) => ({ ...base(id), status: 'CONTEXT_EXTRACTING', context_status: 'EXTRACTING', reason: 'extracting_entities', context_node_id: 'document:x', message: 'The Document node is in AWS Context. Waiting for the entities and relationships extracted from it.' }),
  completed: (id) => ({ ...base(id), status: 'GRAPH_UPDATED', context_status: 'COMPLETED', context_node_id: 'document:x', entities_extracted: 3, relationships_extracted: 5, poll_after_seconds: null, message: 'The document is in the AWS Context graph with 3 connected entities and 5 relationships.' }),
  completedEmpty: (id) => ({ ...base(id), status: 'GRAPH_UPDATED', context_status: 'COMPLETED', context_node_id: 'document:x', entities_extracted: 0, relationships_extracted: 0, reason: 'no_entities_extracted', poll_after_seconds: null, message: 'The document is in the AWS Context graph, but AWS Context extracted no entities or relationships from it, and nothing is still being processed. The graph shows only the Document node.' }),
  failedKb: (id) => ({ ...base(id), status: 'FAILED', ingestion_status: 'FAILED', context_status: null, reason: 'ingestion_failed', error_code: 'ingestion_failed', error_message: 'The ingestion job failed.', message: 'The ingestion job failed.', poll_after_seconds: null }),
  failedContext: (id) => ({ ...base(id), status: 'FAILED', context_status: 'FAILED', reason: 'context_not_ready', error_code: 'context_not_ready', error_message: 'AWS Context has no Agent Context ac-0 in us-east-1. Compare it with the id on the AWS Context console.', message: 'AWS Context has no Agent Context ac-0 in us-east-1.', poll_after_seconds: null }),
}

let script = (id) => ok(answers.uploaded(id))
const statusCalls = []
const graphPaths = []
const idOf = (path) => decodeURIComponent(path.split('/')[3])

const browser = await launch({ width: 1366, height: 900 })
const mock = await installMock(browser, [
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p === '/api/documents', respond: () => ok(documents) },
  { match: (p) => /^\/api\/documents\/[^/]+\/preview$/.test(p), respond: (p) => ok({ document_id: idOf(p), url: 'http://localhost:5173/favicon.svg?link=1', expires_in_seconds: 300, expires_at: new Date(Date.now() + 300_000).toISOString() }) },
  { match: (p) => p === '/api/dashboard/overview', respond: () => ok(overview) },
  { match: (p) => p.startsWith('/api/graph'), respond: (p) => (graphPaths.push(p), ok(graph)) },
  { match: isIngestionStatusPath, respond: (p) => (statusCalls.push(Date.now()), script(idOf(p), statusCalls.length)) },
])

const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.trim().replace(/\\s+/g, ' ') : null)
    const stage = document.querySelector('.ingest-stage')
    return {
      stage: stage ? stage.dataset.stage : null,
      badge: text(document.querySelector('.ingest-stage > .badge')),
      tone: document.querySelector('.ingest-stage > .badge')?.className ?? '',
      detail: text(document.querySelector('.ingest-stage > .ingest-message')),
      alert: !!document.querySelector('.ingest-stage [role=alert]'),
      steps: [...document.querySelectorAll('.ingest-steps li')].map((li) => ({ label: text(li), state: li.dataset.state, current: li.getAttribute('aria-current') })),
      contextBadge: text(document.querySelector('.ingest-row[data-step=context] .badge')),
      contextMessage: text(document.querySelector('.ingest-row[data-step=context] .ingest-message')),
      checkAgain: !!document.querySelector('.ingest-row[data-step=context] .btn'),
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    }
  })()`)

const open = async () => {
  statusCalls.length = 0
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(doc.document_id)}`)
  await browser.waitFor(`!!document.querySelector('.ingest-stage')`, { label: 'stage shown' })
}
const states = (ui) => ui.steps.map((s) => s.state).join(',')

try {
  // ---------------------------------------------------------------- each stage, one answer at a time
  const cases = [
    ['uploaded', 'Uploaded', 'uploaded', 'current,pending,pending,pending,pending,pending'],
    ['waitingKb', 'Waiting for Knowledge Base sync', 'waiting_kb', 'done,current,pending,pending,pending,pending'],
    ['kbProcessing', 'Knowledge Base processing', 'kb_processing', 'done,done,current,pending,pending,pending'],
    ['waitingContext', 'Waiting for Context ingestion', 'waiting_context', 'done,done,done,current,pending,pending'],
    ['extracting', 'Extracting entities and relationships', 'extracting', 'done,done,done,done,current,pending'],
    ['completed', 'Completed', 'completed', 'done,done,done,done,done,done'],
  ]
  for (const [name, label, id, expectedStates] of cases) {
    script = (docId) => ok(answers[name](docId))
    await open()
    const ui = await read()
    report.check(`${name}: the stage says "${label}"`, ui.badge === label && ui.stage === id, `${ui.badge} / ${ui.stage}`)
    report.check(`${name}: the progress list shows ${expectedStates}`, states(ui) === expectedStates, states(ui))
    report.check(`${name}: the six stages are named in order`, ui.steps.map((s) => s.label).join(' | ') === 'Uploaded | Waiting for Knowledge Base sync | Knowledge Base processing | Waiting for Context ingestion | Extracting entities and relationships | Completed', ui.steps.map((s) => s.label).join(' | '))
    report.check(`${name}: exactly one step is marked as the current one, unless the document is completed`, ui.steps.filter((s) => s.current === 'step').length === (name === 'completed' ? 0 : 1))
    if (name === 'extracting') await browser.screenshot('stage_extracting')
    if (name === 'completed') {
      report.check('completed: the entity and relationship counts are shown', /3 connected entities and 5 relationships/.test(ui.detail) && /3 connected entities and 5 relationships/.test(ui.contextMessage), `${ui.detail} | ${ui.contextMessage}`)
      report.check('completed: the badge is green', /badge-success/.test(ui.tone), ui.tone)
      await browser.screenshot('stage_completed')
    }
  }
  report.check('the S3 upload alone is never shown as Completed', true) // enforced by the loop above: the uploaded answer shows "Uploaded"

  // ---------------------------------------------------------------- the stages move forward while the screen watches
  const sequence = ['kbProcessing', 'waitingContext', 'extracting', 'extracting', 'completed']
  script = (docId, n) => ok(answers[sequence[Math.min(n - 1, sequence.length - 1)]](docId))
  graphPaths.length = 0
  await open()
  let ui = await read()
  report.check('the screen starts at Knowledge Base processing', ui.badge === 'Knowledge Base processing', ui.badge)
  await browser.waitFor(`document.querySelector('.ingest-stage > .badge')?.textContent === 'Waiting for Context ingestion'`, { timeout: 15_000, label: 'waiting for Context' })
  await browser.waitFor(`document.querySelector('.ingest-stage > .badge')?.textContent === 'Extracting entities and relationships'`, { timeout: 15_000, label: 'extracting' })
  ui = await read()
  report.check('while extracting, the Context row is Extracting and the screen keeps asking', ui.contextBadge === 'Extracting' && statusCalls.length >= 3, `${ui.contextBadge} / ${statusCalls.length} calls`)
  await browser.waitFor(`document.querySelector('.ingest-stage > .badge')?.textContent === 'Completed'`, { timeout: 20_000, label: 'completed' })
  const callsAtCompletion = statusCalls.length
  await sleep(2500)
  report.check('polling stops once the document is completed', statusCalls.length === callsAtCompletion, `${callsAtCompletion} -> ${statusCalls.length}`)
  await browser.eval(`document.querySelector('a[href="/graph"]').click()`)
  await browser.waitFor(`document.title.startsWith('Knowledge Graph')`, { label: 'graph page' })
  await sleep(500)
  report.check('the Knowledge Graph screen then reads AWS again with refresh=true', graphPaths[0] === '/api/graph?refresh=true', JSON.stringify(graphPaths))

  // ---------------------------------------------------------------- the graph is NOT refreshed for a document that never completed
  script = (docId) => ok(answers.extracting(docId))
  graphPaths.length = 0
  await open()
  await sleep(1500)
  await browser.eval(`document.querySelector('a[href="/graph"]').click()`)
  await browser.waitFor(`document.title.startsWith('Knowledge Graph')`, { label: 'graph page 2' })
  await sleep(500)
  report.check('a document that is only extracting does not mark the graph as changed', graphPaths.length >= 1 && graphPaths[0] !== '/api/graph?refresh=true', JSON.stringify(graphPaths))

  // ---------------------------------------------------------------- a document that completed with nothing extracted
  script = (docId) => ok(answers.completedEmpty(docId))
  await open()
  ui = await read()
  report.check('nothing extracted: still Completed, but in a warning colour and with the plain explanation', ui.badge === 'Completed' && /badge-warning/.test(ui.tone) && /extracted no entities or relationships/.test(ui.detail), `${ui.badge} ${ui.tone} | ${ui.detail}`)
  await browser.screenshot('stage_completed_empty')

  // ---------------------------------------------------------------- failures
  script = (docId) => ok(answers.failedKb(docId))
  await open()
  ui = await read()
  report.check('a Knowledge Base failure is Failed, shown as an alert with its reason', ui.badge === 'Failed' && ui.alert && /ingestion job failed/.test(ui.detail), `${ui.badge} | ${ui.detail}`)
  report.check('the progress list marks the Knowledge Base stage as failed, with the earlier stages done', states(ui) === 'done,done,failed,pending,pending,pending', states(ui))
  script = (docId) => ok(answers.failedContext(docId))
  await open()
  ui = await read()
  report.check('a Context failure is Failed with the readiness message, and the Context stage is the failed one', ui.badge === 'Failed' && /no Agent Context/.test(ui.detail) && states(ui) === 'done,done,done,failed,pending,pending', `${ui.detail} | ${states(ui)}`)
  report.check('a Context failure offers "Check again"', ui.checkAgain)
  await browser.screenshot('stage_failed')
  const before = statusCalls.length
  script = (docId) => ok(answers.completed(docId))
  await browser.eval(`document.querySelector('.ingest-row[data-step=context] .btn').click()`)
  await browser.waitFor(`document.querySelector('.ingest-stage > .badge')?.textContent === 'Completed'`, { timeout: 10_000, label: 'completed after retry' })
  report.check('"Check again" asks the backend again and the stage moves to Completed', statusCalls.length > before)

  // ---------------------------------------------------------------- phone
  await browser.viewport(390, 844, true)
  script = (docId) => ok(answers.extracting(docId))
  await open()
  ui = await read()
  report.check('on a phone the stage list fits without sideways scrolling', ui.overflow <= 0, String(ui.overflow))
  await browser.screenshot('stage_390')

  report.check('no console errors from the app itself', browser.events.console.filter((c) => c.type === 'error').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'error')).slice(0, 400))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 400))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
} catch (e) {
  report.caught(e)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
