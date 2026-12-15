import { launch, reporter } from '../lib/cdp.mjs'
import { error, healthBody, installMock, ok, recorded } from '../lib/mock.mjs'

import { APP } from '../lib/env.mjs'
const report = reporter('overview-states')
const live = recorded('overview.json')

const unavailable = (unit, reason) => ({ status: 'unavailable', value: null, unit, reason })
let answer = () => ok(live)

const browser = await launch({ width: 1366, height: 900 })
await installMock(browser, [
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p === '/api/dashboard/overview', respond: () => answer() },
])

const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.trim() : null)
    return {
      metrics: [...document.querySelectorAll('.metric')].map((m) => ({ label: text(m.querySelector('.metric-label')), value: text(m.querySelector('.metric-value')), caption: text(m.querySelector('.metric-caption')), off: m.classList.contains('metric-unavailable'), skeleton: !!m.querySelector('.skeleton') })),
      skeletons: document.querySelectorAll('.skeleton').length,
      loadingBlocks: [...document.querySelectorAll('.state-loading')].map((e) => text(e)),
      errorTitle: text(document.querySelector('.state-error h2')),
      errorCode: text(document.querySelector('.state-error .detail.muted')),
      emptyTitles: [...document.querySelectorAll('.state:not(.state-error) h2')].map((e) => text(e)),
      bars: document.querySelectorAll('.recharts-bar-rectangle').length,
      rows: document.querySelectorAll('table.table tbody tr').length,
      banners: [...document.querySelectorAll('.banner')].map((b) => text(b)),
      body: document.body.innerText,
    }
  })()`)

try {
  // ---------------------------------------------------------------- loading state
  answer = () => ok(live, 2500)
  await browser.goto(`${APP}/overview`)
  await browser.waitFor(`document.querySelectorAll('.metric').length === 4`, { label: 'cards' })
  let ui = await read()
  report.check('while loading, the four cards show placeholders, not zeros', ui.metrics.length === 4 && ui.metrics.every((m) => m.skeleton && m.value === null), JSON.stringify(ui.metrics.map((m) => m.value)))
  report.check('while loading, the chart and the table say what they are waiting for', ui.loadingBlocks.some((t) => /categories/i.test(t)) && ui.loadingBlocks.some((t) => /documents/i.test(t)), JSON.stringify(ui.loadingBlocks))
  await browser.screenshot('overview_loading')
  await browser.waitFor(`document.querySelectorAll('.skeleton').length === 0 && document.querySelectorAll('.metric-value').length === 4`, { timeout: 8000, label: 'loaded' })
  report.check('the placeholders are replaced when the data arrives', true)

  // ---------------------------------------------------------------- unavailable metrics
  answer = () =>
    ok({
      ...live,
      supplier_count: unavailable('suppliers', 'A supplier name could not be read from every invoice.'),
      outstanding_amount: unavailable('USD', 'Two invoices share the number INV-001, so the total cannot be trusted.'),
      notes: ['Some invoice figures could not be read, so they are not shown.'],
    })
  await browser.goto(`${APP}/overview`)
  await browser.waitFor(`document.querySelectorAll('.metric-value').length === 4`)
  ui = await read()
  const by = Object.fromEntries(ui.metrics.map((m) => [m.label, m]))
  report.check('an unavailable metric says "Unavailable" and why, never a number', by['Suppliers'].value === 'Unavailable' && /could not be read from every invoice/.test(by['Suppliers'].caption ?? '') && by['Suppliers'].off, JSON.stringify(by['Suppliers']))
  report.check('an unavailable amount is not shown as $0.00 or 0', by['Outstanding amount'].value === 'Unavailable' && !/\$|0\.00/.test(by['Outstanding amount'].value) && /share the number INV-001/.test(by['Outstanding amount'].caption ?? ''), JSON.stringify(by['Outstanding amount']))
  report.check('the other cards still show their real values', by['Total documents'].value === '12' && by['Invoices'].value === '3' && !by['Total documents'].off)
  report.check('the backend note is shown', ui.banners.some((b) => /could not be read/.test(b)), JSON.stringify(ui.banners))
  await browser.screenshot('overview_unavailable')

  // ---------------------------------------------------------------- a genuine zero is shown as zero
  answer = () => ok({ ...live, invoice_count: { status: 'available', value: 0, unit: 'invoices', reason: null }, outstanding_amount: { status: 'available', value: 0, unit: 'USD', reason: null } })
  await browser.goto(`${APP}/overview`)
  await browser.waitFor(`document.querySelectorAll('.metric-value').length === 4`)
  ui = await read()
  const zero = Object.fromEntries(ui.metrics.map((m) => [m.label, m]))
  report.check('a real zero is shown as 0 and $0.00 (it is data, not a missing value)', zero['Invoices'].value === '0' && zero['Outstanding amount'].value === '$0.00' && !zero['Invoices'].off, JSON.stringify([zero['Invoices'].value, zero['Outstanding amount'].value]))

  // ---------------------------------------------------------------- another currency
  answer = () => ok({ ...live, outstanding_amount: { status: 'available', value: 1234.5, unit: 'EUR', reason: null } })
  await browser.goto(`${APP}/overview`)
  await browser.waitFor(`document.querySelectorAll('.metric-value').length === 4`)
  ui = await read()
  report.check('the amount follows the currency the backend names', /€\s?1,234\.50/.test(ui.metrics.find((m) => m.label === 'Outstanding amount').value), ui.metrics.find((m) => m.label === 'Outstanding amount').value)

  // ---------------------------------------------------------------- empty data
  answer = () => ok({ ...live, categories: [], recent_documents: [], total_documents: { status: 'available', value: 0, unit: 'documents', reason: null } })
  await browser.goto(`${APP}/overview`)
  await browser.waitFor(`document.querySelectorAll('.metric-value').length === 4`)
  ui = await read()
  report.check('with no documents the chart and the table show clear empty states', ui.emptyTitles.includes('No categories') && ui.emptyTitles.includes('No documents yet') && ui.bars === 0 && ui.rows === 0, JSON.stringify(ui.emptyTitles))

  // ---------------------------------------------------------------- error and retry
  answer = () => error(503, 'aws_credentials_unavailable', "AWS credentials are invalid or have expired. Run 'aws login' (or 'aws sso login') and retry.")
  await browser.goto(`${APP}/overview`)
  await browser.waitFor(`!!document.querySelector('.state-error')`)
  ui = await read()
  report.check('an AWS credentials failure is explained with its code, and no metric cards are shown', ui.errorTitle === 'AWS credentials are not available' && /aws_credentials_unavailable \(HTTP 503\)/.test(ui.errorCode ?? '') && ui.metrics.length === 0, `${ui.errorTitle} / ${ui.errorCode}`)
  answer = () => error(403, 'aws_access_denied', 'AWS denied the request.', { operation: 'ListObjectsV2', missing_permission: 's3:ListBucket' })
  await browser.click('.state-error .btn')
  await browser.waitFor(`document.querySelector('.state-error h2')?.textContent === 'AWS denied the request'`, { label: 'denied' })
  ui = await read()
  report.check('an access-denied failure names the missing permission', /s3:ListBucket/.test(ui.body), '')
  answer = () => ok(live)
  await browser.click('.state-error .btn')
  await browser.waitFor(`document.querySelectorAll('.metric-value').length === 4 && !document.querySelector('.state-error')`, { label: 'recovered' })
  ui = await read()
  report.check('Try again recovers and shows the data', ui.metrics.find((m) => m.label === 'Total documents').value === '12')
  answer = () => ({ networkError: true })
  await browser.click('.page-actions .btn')
  await browser.waitFor(`document.querySelector('.state-error h2')?.textContent === 'Cannot reach the backend'`, { label: 'network' })
  report.check('a refresh that cannot reach the backend is named as such', true)

  report.check('no console warnings', browser.events.console.filter((c) => c.type === 'warning').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'warning')).slice(0, 300))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 300))
} catch (e) {
  report.check('script ran to the end', false, e.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
