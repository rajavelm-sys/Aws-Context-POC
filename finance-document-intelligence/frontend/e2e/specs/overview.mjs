import { launch, reporter } from '../lib/cdp.mjs'
import { healthBody, installMock, ok, recorded } from '../lib/mock.mjs'

import { API, APP } from '../lib/env.mjs'
const report = reporter('overview')
const browser = await launch({ width: 1366, height: 900 })
// Answers come from the responses recorded from the live API (e2e/fixtures), so this check needs no AWS.
await installMock(browser, [
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p === '/api/dashboard/overview', respond: () => ok(recorded('overview.json')) },
])

try {
  const overview = recorded('overview.json')

  await browser.goto(`${APP}/`)
  await browser.waitFor(`document.querySelectorAll('.metric-value').length === 4`, { label: 'four metric values' })
  await browser.waitFor(`document.querySelectorAll('.recharts-bar-rectangle').length > 0`, { label: 'chart bars' })
  await browser.waitFor(`document.querySelector('.status-label') && !/Checking/.test(document.querySelector('.status-label').textContent)`, { label: 'status chip settled' })

  const read = () =>
    browser.eval(`(() => {
      const text = (el) => (el ? el.textContent.trim() : null)
      return {
        title: document.title,
        path: location.pathname,
        h1: text(document.querySelector('h1')),
        nav: [...document.querySelectorAll('.nav-link')].map((a) => ({ label: text(a), active: a.classList.contains('active'), href: a.getAttribute('href') })),
        status: text(document.querySelector('.status-label')),
        metrics: [...document.querySelectorAll('.metric')].map((m) => ({ label: text(m.querySelector('.metric-label')), value: text(m.querySelector('.metric-value')), caption: text(m.querySelector('.metric-caption')), unavailable: m.classList.contains('metric-unavailable') })),
        chartLabel: document.querySelector('.chart')?.getAttribute('aria-label') ?? null,
        bars: document.querySelectorAll('.recharts-bar-rectangle').length,
        rows: [...document.querySelectorAll('table.table tbody tr')].map((r) => [...r.children].map((td) => text(td))),
        viewButtons: document.querySelectorAll('table.table tbody .btn').length,
        quick: [...document.querySelectorAll('.quick-link')].map((a) => a.getAttribute('href')),
        notes: [...document.querySelectorAll('.banner')].map((b) => text(b)),
        overflow: document.documentElement.scrollWidth - window.innerWidth,
        skeletons: document.querySelectorAll('.skeleton').length,
        loading: document.querySelectorAll('.state-loading').length,
      }
    })()`)

  const ui = await read()
  report.check('/ redirects to /overview', ui.path === '/overview', ui.path)
  report.check('page title names the screen', ui.title === 'Overview \u00b7 Finance Document Intelligence', ui.title)
  report.check('heading is Overview', ui.h1 === 'Overview', ui.h1)
  report.check('sidebar has the four required items in order', JSON.stringify(ui.nav.map((n) => n.label)) === JSON.stringify(['Overview', 'Documents', 'AI Assistant', 'Knowledge Graph']), JSON.stringify(ui.nav.map((n) => n.label)))
  report.check('only Overview is marked active', JSON.stringify(ui.nav.map((n) => n.active)) === JSON.stringify([true, false, false, false]))
  report.check('status chip reports AWS connected', ui.status === 'AWS connected', ui.status)

  const byLabel = Object.fromEntries(ui.metrics.map((m) => [m.label, m]))
  report.check('Total documents shows 12', byLabel['Total documents']?.value === '12', byLabel['Total documents']?.value)
  report.check('Invoices shows 3', byLabel['Invoices']?.value === '3', byLabel['Invoices']?.value)
  report.check('Suppliers shows 3', byLabel['Suppliers']?.value === '3', byLabel['Suppliers']?.value)
  report.check('Outstanding amount shows $17,200.00', byLabel['Outstanding amount']?.value === '$17,200.00', byLabel['Outstanding amount']?.value)
  report.check('no metric is marked unavailable', ui.metrics.every((m) => !m.unavailable))
  report.check('UI numbers equal the API response', Number(byLabel['Total documents'].value) === overview.total_documents.value && Number(byLabel['Invoices'].value) === overview.invoice_count.value && Number(byLabel['Suppliers'].value) === overview.supplier_count.value)

  report.check('chart draws one bar per category', ui.bars === overview.categories.length, `${ui.bars} bars, ${overview.categories.length} categories`)
  report.check('chart has a text alternative naming the categories', overview.categories.every((c) => ui.chartLabel?.includes(String(c.count))) && /Invoices: 3/.test(ui.chartLabel ?? ''), ui.chartLabel)
  report.check('recent documents table shows the 5 documents from the API, in order', JSON.stringify(ui.rows.map((r) => r[0])) === JSON.stringify(overview.recent_documents.map((d) => d.name)), JSON.stringify(ui.rows.map((r) => r[0])))
  report.check('every recent row has a View PDF button', ui.viewButtons === 5, String(ui.viewButtons))
  report.check('every row shows type, category, date and size', ui.rows.every((r) => r[1] === 'PDF' && r[2] && r[3] && r[3] !== '\u2014' && /\d/.test(r[4])), JSON.stringify(ui.rows[0]))
  report.check('quick navigation links to the three other screens', JSON.stringify(ui.quick) === JSON.stringify(['/documents', '/assistant', '/graph']), JSON.stringify(ui.quick))
  report.check('backend notes are shown', overview.notes.every((n) => ui.notes.some((b) => b.includes(n.slice(0, 40)))), JSON.stringify(ui.notes).slice(0, 200))
  report.check('no loading placeholders left', ui.skeletons === 0 && ui.loading === 0)
  report.check('no horizontal overflow at 1366 px', ui.overflow <= 0, String(ui.overflow))
  await browser.screenshot('overview_1366')

  // Refresh keeps the screen intact
  await browser.click('.page-actions .btn')
  await browser.waitFor(`document.querySelector('.page-actions .btn') && !document.querySelector('.page-actions .btn').disabled`, { label: 'refresh finished' })
  const after = await read()
  report.check('Refresh leaves the same numbers on screen', JSON.stringify(after.metrics) === JSON.stringify(ui.metrics))

  // Narrow screen
  await browser.viewport(390, 844, true)
  await browser.waitFor(`document.querySelectorAll('.recharts-bar-rectangle').length > 0`)
  const narrow = await read()
  report.check('no horizontal overflow at 390 px', narrow.overflow <= 0, String(narrow.overflow))
  report.check('narrow screen keeps the navigation', narrow.nav.length === 4)
  await browser.screenshot('overview_390')
  await browser.viewport(1366, 900, false)

  // Unknown route
  await browser.goto(`${APP}/does-not-exist`)
  await browser.waitFor(`document.querySelector('h2')?.textContent.includes('Page not found')`, { label: 'not found page' })
  report.check('unknown address shows the not-found page inside the layout', await browser.eval(`!!document.querySelector('.sidebar')`))

  // Console hygiene
  const errors = browser.events.console.filter((c) => c.type === 'error')
  const warnings = browser.events.console.filter((c) => c.type === 'warning')
  report.check('no console errors', errors.length === 0, JSON.stringify(errors).slice(0, 300))
  report.check('no console warnings', warnings.length === 0, JSON.stringify(warnings).slice(0, 300))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 300))
  report.check('no failed requests (other than cancelled ones)', browser.events.failed.filter((f) => !f.canceled).length === 0, JSON.stringify(browser.events.failed).slice(0, 300))
  report.check('no error-level log entries', browser.events.logs.filter((l) => l.level === 'error').length === 0, JSON.stringify(browser.events.logs).slice(0, 300))
  const apiCalls = browser.events.responses.filter((r) => r.url.startsWith(API))
  report.note('API calls seen: ' + apiCalls.map((r) => `${r.status} ${r.url.replace(API, '')}`).join(' | '))
} catch (error) {
  report.check('script ran to the end', false, error.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
