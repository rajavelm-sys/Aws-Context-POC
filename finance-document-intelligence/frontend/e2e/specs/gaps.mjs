// Covers the states an independent review found without a browser check, plus the two fixes made after it.
import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { healthBody, ingestionStatusFor, installMock, isIngestionStatusPath, ok, recorded } from '../lib/mock.mjs'

import { APP } from '../lib/env.mjs'
const report = reporter('gaps')
const documents = recorded('documents.json')
const graph = recorded('graph.json')
const first = documents.documents[0]

let health = () => ok(healthBody('ok'), 0)
let docs = () => ok(documents)
let preview = (p) => ok({ document_id: decodeURIComponent(p.split('/')[3]), url: 'http://localhost:5173/favicon.svg', expires_in_seconds: 300, expires_at: new Date().toISOString() })
let graphAnswer = () => ok(graph)

const browser = await launch({ width: 1366, height: 900 })
const mock = await installMock(browser, [
  { match: isIngestionStatusPath, respond: (p) => ingestionStatusFor(p) },
  { match: (p) => p.startsWith('/api/health'), respond: () => health() },
  { match: (p) => p === '/api/documents', respond: () => docs() },
  { match: (p) => /^\/api\/documents\/[^/]+\/preview$/.test(p), respond: (p) => preview(p) },
  { match: (p) => p.startsWith('/api/graph'), respond: () => graphAnswer() },
  { match: (p) => p === '/api/dashboard/overview', respond: () => ok(recorded('overview.json')) },
])
const text = (sel) => browser.eval(`document.querySelector(${JSON.stringify(sel)})?.textContent.trim() ?? null`)

try {
  // ------------------------------------------------------------ sidebar status states
  health = () => ok(healthBody('ok'), 2500)
  await browser.goto(`${APP}/overview`)
  await browser.waitFor(`!!document.querySelector('.status-label')`)
  report.check('while the AWS check runs, the sidebar says "Checking AWS..."', (await text('.status-label')) === 'Checking AWS...', await text('.status-label'))
  await browser.waitFor(`document.querySelector('.status-label')?.textContent === 'AWS connected'`, { timeout: 8000 })
  report.check('when every check passes the sidebar says "AWS connected" with a green dot', (await browser.eval(`document.querySelector('.status-dot').classList.contains('status-ok')`)))
  health = () => ({ networkError: true })
  await browser.click('.status-refresh')
  await browser.waitFor(`document.querySelector('.status-label')?.textContent === 'Backend not reachable'`, { timeout: 8000 })
  report.check('when the backend cannot be reached the sidebar says so, in red, with the reason', (await browser.eval(`document.querySelector('.status-dot').classList.contains('status-error')`)) && /Cannot reach the backend/.test((await text('.status-detail')) ?? ''), await text('.status-detail'))
  health = () => ok(healthBody('ok'))
  await browser.click('.status-refresh')
  await browser.waitFor(`document.querySelector('.status-label')?.textContent === 'AWS connected'`, { timeout: 8000 })
  report.check('the sidebar recovers when the check is repeated', true)
  health = () => ok(healthBody('degraded'))
  await browser.click('.status-refresh')
  await browser.waitFor(`document.querySelector('.status-label')?.textContent === 'AWS partly unavailable'`, { timeout: 8000 })
  report.check('when a check fails the sidebar says "AWS partly unavailable" with an amber dot', await browser.eval(`document.querySelector('.status-dot').classList.contains('status-warn')`))
  const failedChecks = await browser.eval(`(() => { document.querySelector('.status-details summary').click(); return document.querySelectorAll('.status-details dd.is-bad').length })()`)
  report.check('the sidebar details mark each of the four failing checks', failedChecks === 4, String(failedChecks))
  health = () => ok(healthBody('ok'))

  // ------------------------------------------------------------ documents: loading, empty, truncated
  docs = () => ok(documents, 2500)
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelector('.state-loading')?.textContent.includes('Loading documents')`, { timeout: 4000, label: 'documents loading' })
  report.check('while the document list loads, the screen says "Loading documents..."', /Loading documents/.test((await text('.state-loading')) ?? ''), await text('.state-loading'))
  await browser.waitFor(`document.querySelectorAll('table.table tbody tr').length === 12`, { timeout: 8000 })

  docs = () => ok({ documents: [], total: 0, prefix: 'finance-document-agent-poc/', truncated: false })
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelector('.state h2')?.textContent === 'No documents found'`, { label: 'empty documents' })
  report.check('with no documents the screen shows an empty state and no table', (await browser.eval(`document.querySelectorAll('table.table').length`)) === 0 && /0 of 0 shown/.test((await text('.result-count')) ?? ''))
  await browser.screenshot('gaps_no_documents')

  docs = () => ok({ ...documents, truncated: true })
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('table.table tbody tr').length === 12`)
  report.check('a truncated listing shows a warning that the list is not complete', /The list is not complete/.test((await text('.banner-warning')) ?? ''), await text('.banner-warning'))
  docs = () => ok(documents)

  // ------------------------------------------------------------ preview: loading, bad link
  preview = () => ok({ document_id: 'x', url: 'http://localhost:5173/favicon.svg', expires_in_seconds: 300, expires_at: new Date().toISOString() }, 2000)
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(first.document_id)}&view=pdf`)
  await browser.waitFor(`!!document.querySelector('.details .details-body > .state-loading')`, { timeout: 4000, label: 'preview loading' })
  report.check('while the preview link is requested, the panel says "Preparing the preview..."', /Preparing the preview/.test((await text('.details .details-body > .state-loading')) ?? ''), await text('.details .details-body > .state-loading'))
  await browser.waitFor(`!!document.querySelector('.pdf-frame')`, { timeout: 8000 })

  for (const bad of ['javascript:window.__pwned=1', 'data:text/html,<script>window.__pwned=2</script>', 'file:///C:/Windows/win.ini', 'not a url']) {
    preview = () => ok({ document_id: 'x', url: bad, expires_in_seconds: 300, expires_at: new Date().toISOString() })
    await browser.goto(`${APP}/documents?doc=${encodeURIComponent(first.document_id)}&view=pdf`)
    await browser.waitFor(`!!document.querySelector('.details .state-error') || !!document.querySelector('.pdf-frame')`, { timeout: 8000 })
    const shown = await browser.eval(`({ frame: !!document.querySelector('.pdf-frame'), link: !!document.querySelector('.preview-actions a'), error: document.querySelector('.details .state-error h2')?.textContent ?? null, pwned: window.__pwned ?? null })`)
    report.check(`a preview link that is not a web address is refused: ${bad.slice(0, 28)}`, !shown.frame && !shown.link && shown.error === 'The preview could not be loaded' && shown.pwned === null, JSON.stringify(shown))
  }
  await browser.screenshot('gaps_bad_preview_link')
  preview = () => ok({ document_id: 'x', url: 'http://localhost:5173/favicon.svg', expires_in_seconds: 300, expires_at: new Date().toISOString() })

  // ------------------------------------------------------------ graph: entity without relationships on an incomplete graph
  // Any named entity with a short name (so it is not cut on the canvas), taken from the recorded data; its lines are removed below.
  const lonely = graph.nodes.filter((n) => n.name && n.name.length <= 20).sort((x, y) => x.id.localeCompare(y.id))[0]
  const withoutEdges = { ...graph, edges: graph.edges.filter((e) => e.source !== lonely.id && e.target !== lonely.id) }
  graphAnswer = () => ok(withoutEdges)
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length === ${graph.nodes.length}`, { timeout: 20_000 })
  await sleep(600)
  await browser.eval(`document.querySelector('.react-flow__node[data-id=' + JSON.stringify(${JSON.stringify(lonely.id)}) + ']').click()`)
  await browser.waitFor(`document.querySelector('.graph-panel .panel-title')?.textContent.trim() === ${JSON.stringify(lonely.name)}`)
  report.check('on a complete graph an entity with no lines says "has no relationships"', /This entity has no relationships\./.test((await text('.graph-panel')) ?? ''), '')

  graphAnswer = () => ok({ ...withoutEdges, complete: false, notes: ['Relationships could not be read for 3 of 30 nodes.'] })
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length === ${graph.nodes.length}`, { timeout: 20_000 })
  await sleep(600)
  await browser.eval(`document.querySelector('.react-flow__node[data-id=' + JSON.stringify(${JSON.stringify(lonely.id)}) + ']').click()`)
  await browser.waitFor(`document.querySelector('.graph-panel .panel-title')?.textContent.trim() === ${JSON.stringify(lonely.name)}`)
  const panelText = (await text('.graph-panel')) ?? ''
  report.check('on an incomplete graph the same entity does NOT claim it has no relationships', !/This entity has no relationships/.test(panelText) && /graph is incomplete, so some may be missing/.test(panelText), panelText.slice(0, 200))
  await browser.screenshot('gaps_incomplete_entity')

  report.check('no console warnings', browser.events.console.filter((c) => c.type === 'warning').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'warning')).slice(0, 300))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 300))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
} catch (e) {
  report.check('script ran to the end', false, e.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
