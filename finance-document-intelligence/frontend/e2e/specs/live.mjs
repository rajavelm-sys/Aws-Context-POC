// Real browser, REAL backend, REAL AWS (read-only). Nothing is recorded or scripted.
// Every screen is compared with what the API returns at the same moment.
// URLs are redacted by lib/cdp.mjs: a presigned link is never printed or stored.
import { launch, reporter, sleep } from '../lib/cdp.mjs'

import { APP } from '../lib/env.mjs'
import { API } from '../lib/env.mjs'
const report = reporter('live')
const browser = await launch({ width: 1366, height: 900 })
const api = async (path) => (await fetch(API + path)).json()
const text = (sel) => browser.eval(`document.querySelector(${JSON.stringify(sel)})?.textContent.trim() ?? null`)

try {
  // One request at a time (health first), so the reference values are read without load on the backend.
  const health = await api('/api/health?refresh=true')
  const documents = await api('/api/documents')
  const overview = await api('/api/dashboard/overview')
  const graph = await api('/api/graph')
  report.check('API is healthy with live credentials', health.status === 'ok' && Object.values(health.aws.services).every((s) => s.status === 'ok'), health.status)
  if (health.status !== 'ok') throw new Error('AWS is not healthy. Sign in with "aws sso login", restart the backend, and run again.')

  // ------------------------------------------------------------ sidebar
  await browser.goto(`${APP}/overview`)
  await browser.waitFor(`document.querySelectorAll('.metric-value').length === 4`, { timeout: 30_000, label: 'overview loaded' })
  await browser.waitFor(`document.querySelector('.status-label')?.textContent === 'AWS connected'`, { timeout: 20_000, label: 'status chip' })
  report.check('sidebar says "AWS connected" with a green dot', await browser.eval(`document.querySelector('.status-dot').classList.contains('status-ok')`))

  // ------------------------------------------------------------ overview
  const cards = await browser.eval(`Object.fromEntries([...document.querySelectorAll('.metric')].map((m) => [m.querySelector('.metric-label').textContent.trim(), m.querySelector('.metric-value').textContent.trim()]))`)
  report.check('Overview total documents equals the API', cards['Total documents'] === String(overview.total_documents.value), `${cards['Total documents']} vs ${overview.total_documents.value}`)
  report.check('Overview invoices equals the API', cards['Invoices'] === String(overview.invoice_count.value), cards['Invoices'])
  report.check('Overview suppliers equals the API', cards['Suppliers'] === String(overview.supplier_count.value), cards['Suppliers'])
  const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: overview.outstanding_amount.unit }).format(overview.outstanding_amount.value)
  report.check('Overview outstanding amount equals the API', overview.outstanding_amount.status === 'available' && cards['Outstanding amount'].replace(/\s/g, '') === money.replace(/\s/g, ''), `${cards['Outstanding amount']} vs ${money}`)
  report.check('no metric is unavailable on live data', !(await browser.eval(`!!document.querySelector('.metric-unavailable')`)))
  await browser.waitFor(`document.querySelectorAll('.recharts-bar-rectangle').length > 0`, { timeout: 15_000 })
  report.check('chart draws one bar per category', (await browser.eval(`document.querySelectorAll('.recharts-bar-rectangle').length`)) === overview.categories.length)
  const recent = await browser.eval(`[...document.querySelectorAll('table.table tbody tr td:first-child')].map((td) => td.textContent.trim())`)
  report.check('Overview recent documents match the API, in order', JSON.stringify(recent) === JSON.stringify(overview.recent_documents.map((d) => d.name)), JSON.stringify(recent))
  await browser.screenshot('live_overview')

  // ------------------------------------------------------------ documents + real PDF preview
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('table.table tbody tr').length === ${documents.total}`, { timeout: 30_000, label: 'documents' })
  const names = await browser.eval(`[...document.querySelectorAll('table.table tbody tr td:first-child')].map((td) => td.textContent.trim()).sort()`)
  report.check('Documents lists exactly the PDFs the API returns', JSON.stringify(names) === JSON.stringify(documents.documents.map((d) => d.name).sort()), `${names.length} rows`)
  const invoice = documents.documents.find((d) => d.name.startsWith('INV-001'))
  await browser.eval(`[...document.querySelectorAll('table.table tbody tr')].find((r) => r.textContent.includes(${JSON.stringify(invoice.name)})).querySelector('.btn').click()`)
  await browser.waitFor(`!!document.querySelector('.pdf-frame')`, { timeout: 30_000, label: 'preview iframe' })
  await sleep(4000)
  const frame = await browser.eval(`(() => { const f = document.querySelector('.pdf-frame'); const a = document.querySelector('.preview-actions a'); const u = new URL(f.getAttribute('src')); return { host: u.hostname, https: u.protocol === 'https:', pathEnds: u.pathname.endsWith('.pdf'), link: !!a, status: document.querySelector('.preview-bar [role=status]')?.textContent.trim() } })()`)
  report.check('the iframe loads a real https S3 link to the chosen PDF', frame.https && /\.amazonaws\.com$/.test(frame.host) && frame.pathEnds, `${frame.host}`)
  report.check('the screen shows how long the link is valid', /Link valid until/.test(frame.status ?? ''), frame.status)
  const s3 = browser.events.responses.filter((r) => /\.amazonaws\.com\//.test(r.url))
  report.note('responses from S3 seen by the browser: ' + JSON.stringify(s3.map((r) => ({ status: r.status, mime: r.mime, type: r.type }))))
  report.check('S3 answered the iframe request with 200 and application/pdf', s3.some((r) => r.status === 200 && /pdf/.test(r.mime ?? '')), JSON.stringify(s3.map((r) => `${r.status} ${r.mime}`)))
  await browser.screenshot('live_preview')

  await browser.eval(`[...document.querySelectorAll('.preview-actions .btn')].find((b) => /Reload/.test(b.textContent)).click()`)
  await sleep(2500)
  const s3b = browser.events.responses.filter((r) => /\.amazonaws\.com\//.test(r.url) && r.status === 200)
  report.check('"Reload preview" fetched a fresh link and S3 served it again', s3b.length >= 2, `${s3b.length} OK responses from S3`)

  // ------------------------------------------------------------ knowledge graph on live data
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length > 0`, { timeout: 90_000, label: 'graph nodes' })
  await sleep(1200)
  const g = await browser.eval(`({ nodes: document.querySelectorAll('.react-flow__node').length, edges: document.querySelectorAll('.react-flow__edge').length, banners: [...document.querySelectorAll('.banner')].map((b) => b.textContent.trim()), legend: [...document.querySelectorAll('.legend-item')].map((l) => l.textContent.trim().replace(/\\s+/g, ' ')), desc: document.querySelector('.page-header p')?.textContent.trim() })`)
  report.check('Graph draws one box per entity the API returns', g.nodes === graph.nodes.length, `${g.nodes} vs ${graph.nodes.length}`)
  report.check('Graph draws one line per relationship the API returns', g.edges === graph.edges.length, `${g.edges} vs ${graph.edges.length}`)
  report.check('Graph on live data is complete, with no warning banner', graph.complete === true && g.banners.length === 0, JSON.stringify(g.banners))
  const countsFromApi = Object.entries(graph.nodes.reduce((acc, n) => ((acc[n.type_label || 'Unknown'] = (acc[n.type_label || 'Unknown'] || 0) + 1), acc), {})).map(([k, v]) => `${k}: ${v}`).sort()
  report.check('Graph legend counts equal the entities returned', JSON.stringify(g.legend.sort()) === JSON.stringify(countsFromApi), JSON.stringify(g.legend))
  await browser.eval(`document.querySelector('.react-flow__node').click()`)
  await sleep(500)
  report.check('selecting a live entity opens its details', (await text('.graph-panel .panel-title')) !== null)
  await browser.screenshot('live_graph')

  // ------------------------------------------------------------ assistant, one real question
  await browser.goto(`${APP}/assistant`)
  await browser.waitFor(`!!document.querySelector('.chat-welcome .chip')`)
  await browser.eval(`document.querySelector('.chat-welcome .chip').click()`)
  await browser.waitFor(`!document.querySelector('.bubble-pending') && document.querySelectorAll('.bubble-assistant').length === 1`, { timeout: 160_000, label: 'real answer' })
  const a = await browser.eval(`(() => { const b = document.querySelector('.bubble-assistant'); return { text: b.textContent, banners: [...b.querySelectorAll('.banner')].map((x) => x.textContent.trim()), sources: [...b.querySelectorAll('.source-name')].map((x) => x.textContent.trim()), links: [...b.querySelectorAll('.source a')].map((x) => x.getAttribute('href')), tables: b.querySelectorAll('.md table').length, scripts: b.querySelectorAll('script, img').length } })()`)
  report.check('the assistant answered (no error banner)', !a.banners.some((x) => /credentials|denied|reach/i.test(x)), JSON.stringify(a.banners))
  report.check('the answer cites documents, and the status is "with citations" (no warning)', a.sources.length > 0 && a.banners.length === 0, `${a.sources.length} sources`)
  const known = new Set(documents.documents.map((d) => d.name))
  report.check('every cited source is one of the real S3 documents', a.sources.every((s) => known.has(s)), JSON.stringify(a.sources))
  report.check('every source has an "Open document" link to its PDF', a.links.length === a.sources.length && a.links.every((l) => /^\/documents\?doc=.+&view=pdf$/.test(l)), JSON.stringify(a.links.length))
  report.check('the answer contains the real outstanding amounts (15,000.00 and 2,200.00)', /15,000/.test(a.text) && /2,200/.test(a.text), a.text.replace(/\s+/g, ' ').slice(0, 220))
  report.check('no script or image element came out of the answer', a.scripts === 0)
  await browser.screenshot('live_assistant')

  // ------------------------------------------------------------ hygiene
  report.check('no console warnings', browser.events.console.filter((c) => c.type === 'warning').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'warning')).slice(0, 300))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 300))
  const apiAnswers = browser.events.responses.filter((r) => r.url.startsWith(API))
  report.check('every API answer the browser received was 200', apiAnswers.length > 0 && apiAnswers.every((r) => r.status === 200), JSON.stringify(apiAnswers.filter((r) => r.status !== 200)))
  report.check('no failed requests', browser.events.failed.filter((f) => !f.canceled).length === 0, JSON.stringify(browser.events.failed).slice(0, 200))
} catch (e) {
  report.check('script ran to the end', false, e.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
