import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { error, healthBody, ingestionStatusFor, installMock, isIngestionStatusPath, ok, recorded } from '../lib/mock.mjs'

import { APP } from '../lib/env.mjs'
const report = reporter('documents')
const documents = recorded('documents.json')
const overview = recorded('overview.json')
const first = documents.documents.find((d) => d.category === 'invoices')

// A stand-in link: points at the Vite dev server, not at AWS, so no real credential is involved.
let previewCalls = 0
let previewLifetime = 300
const previewFor = (id) => {
  previewCalls += 1
  return { document_id: id, url: `http://localhost:5173/favicon.svg?link=${previewCalls}`, expires_in_seconds: previewLifetime, expires_at: new Date(Date.now() + previewLifetime * 1000).toISOString() }
}

let documentsAnswer = () => ok(documents)
let previewAnswer = (path) => ok(previewFor(decodeURIComponent(path.split('/')[3])))

const browser = await launch({ width: 1366, height: 900 })
const mock = await installMock(browser, [
  { match: isIngestionStatusPath, respond: (p) => ingestionStatusFor(p) },
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p === '/api/documents', respond: () => documentsAnswer() },
  { match: (p) => /^\/api\/documents\/[^/]+\/preview$/.test(p), respond: (p) => previewAnswer(p) },
  { match: (p) => p === '/api/dashboard/overview', respond: () => ok(overview) },
])

const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.trim() : null)
    const frame = document.querySelector('.pdf-frame')
    return {
      path: location.pathname + location.search,
      title: document.title,
      h1: text(document.querySelector('h1')),
      description: text(document.querySelector('.page-header p')),
      rows: [...document.querySelectorAll('table.table tbody tr')].map((r) => [...r.children].map((td) => text(td))),
      selectedRows: document.querySelectorAll('tr.is-selected').length,
      options: [...document.querySelectorAll('select option')].map((o) => o.textContent.trim()),
      count: text(document.querySelector('.result-count')),
      panel: document.querySelector('.details') ? { title: text(document.querySelector('.details h2')), kv: text(document.querySelector('.details .kv')), hasViewButton: !!document.querySelector('.details-body > .btn-primary'), close: !!document.querySelector('.details .btn-icon') } : null,
      frame: frame ? { src: frame.getAttribute('src'), title: frame.getAttribute('title'), referrer: frame.getAttribute('referrerpolicy') } : null,
      previewStatus: text(document.querySelector('.preview-bar [role=status]')),
      previewButtons: [...document.querySelectorAll('.preview-actions .btn')].map((b) => text(b)),
      banners: [...document.querySelectorAll('.banner')].map((b) => text(b)),
      errorTitle: text(document.querySelector('.state-error h2')),
      empty: text(document.querySelector('.state:not(.state-error) h2')),
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    }
  })()`)

const names = (ui) => ui.rows.map((r) => r[0])

try {
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('table.table tbody tr').length === 12`, { label: '12 rows' })
  let ui = await read()

  report.check('title and heading name the screen', ui.title.startsWith('Documents') && ui.h1 === 'Documents', ui.title)
  report.check('shows every document the API returned', ui.rows.length === documents.total, String(ui.rows.length))
  report.check('header says how many PDFs and where', /12 PDFs stored under/.test(ui.description ?? '') && ui.description.includes(documents.prefix), ui.description)
  report.check('each row has name, type, category, last modified and size', ui.rows.every((r) => r[0] && r[1] === 'PDF' && r[2] && /\d{4}/.test(r[3]) && /\d/.test(r[4])), JSON.stringify(ui.rows[0]))
  report.check('every row has a View PDF button', ui.rows.every((r) => /View PDF/.test(r[5])))
  report.check('rows are grouped by category, then name', JSON.stringify(ui.rows.map((r) => r[2])) === JSON.stringify([...ui.rows.map((r) => r[2])].sort((a, b) => a.localeCompare(b))), JSON.stringify(ui.rows.map((r) => r[2])))
  report.check('category filter lists the categories found in the data with counts', JSON.stringify(ui.options) === JSON.stringify(['All categories (12)', 'Contracts (3)', 'Invoices (3)', 'Payment Policies (3)', 'Payment Reports (3)']), JSON.stringify(ui.options))
  report.check('result counter shows 12 of 12', ui.count === '12 of 12 shown', ui.count)
  report.check('no details panel before a document is chosen', ui.panel === null)
  await browser.screenshot('documents_list')

  // Search
  await browser.type('input[type=search]', 'inv-00')
  await sleep(300)
  ui = await read()
  report.check('search "inv-00" narrows to the three invoices', names(ui).length === 3 && names(ui).every((n) => /^INV-00\d/.test(n)), JSON.stringify(names(ui)))
  report.check('result counter follows the search', ui.count === '3 of 12 shown', ui.count)
  await browser.eval(`(() => { const el = document.querySelector('input[type=search]'); const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; setter.call(el, 'zzz-nothing'); el.dispatchEvent(new Event('input', { bubbles: true })) })()`)
  await sleep(300)
  ui = await read()
  report.check('a search with no match shows an empty state, not an empty table', ui.rows.length === 0 && ui.empty === 'No documents match', ui.empty)
  await browser.click('.state .btn')
  await sleep(300)
  ui = await read()
  report.check('"Clear search and filter" brings all documents back', ui.rows.length === 12 && ui.count === '12 of 12 shown')

  // Category filter
  await browser.eval(`(() => { const el = document.querySelector('select'); const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set; setter.call(el, 'invoices'); el.dispatchEvent(new Event('change', { bubbles: true })) })()`)
  await sleep(300)
  ui = await read()
  report.check('category filter "Invoices" shows only invoices', ui.rows.length === 3 && ui.rows.every((r) => r[2] === 'Invoices'), JSON.stringify(ui.rows.map((r) => r[2])))
  await browser.eval(`(() => { const el = document.querySelector('select'); const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set; setter.call(el, ''); el.dispatchEvent(new Event('change', { bubbles: true })) })()`)
  await sleep(200)

  // Details panel (no preview yet)
  await browser.eval(`[...document.querySelectorAll('table.table tbody tr')].find((r) => r.textContent.includes(${JSON.stringify(first.name)})).querySelector('.link-button').click()`)
  await browser.waitFor(`!!document.querySelector('.details')`, { label: 'details panel' })
  ui = await read()
  report.check('choosing a name opens the details panel and puts the document in the address', ui.panel?.title === first.name && ui.path === `/documents?doc=${first.document_id}`, ui.path)
  report.check('panel shows category, type, size, date and S3 key', /Invoices/.test(ui.panel.kv) && /PDF/.test(ui.panel.kv) && /KB|B/.test(ui.panel.kv) && ui.panel.kv.includes(first.s3_key), ui.panel.kv?.slice(0, 160))
  report.check('the chosen row is highlighted', ui.selectedRows === 1)
  report.check('no preview is requested until View PDF is pressed', previewCalls === 0 && ui.frame === null && ui.panel.hasViewButton)
  await browser.screenshot('documents_details')

  // View PDF
  await browser.click('.details-body > .btn-primary')
  await browser.waitFor(`!!document.querySelector('.pdf-frame')`, { label: 'iframe' })
  ui = await read()
  report.check('View PDF requests one link and shows it in an iframe', previewCalls >= 1 && ui.frame?.src.startsWith('http://localhost:5173/favicon.svg') && /PDF preview/.test(ui.frame.title), JSON.stringify(ui.frame))
  report.check('address now carries view=pdf', ui.path.includes('view=pdf'), ui.path)
  report.check('the iframe sends no referrer', ui.frame.referrer === 'no-referrer')
  report.check('link validity is shown', /Link valid until/.test(ui.previewStatus ?? ''), ui.previewStatus)
  report.check('preview offers reload and open in new tab', JSON.stringify(ui.previewButtons.map((b) => b.replace(/\s+/g, ' '))) === JSON.stringify(['Reload preview', 'Open in new tab']), JSON.stringify(ui.previewButtons))
  const before = previewCalls
  await browser.eval(`[...document.querySelectorAll('.preview-actions .btn')].find((b) => /Reload/.test(b.textContent)).click()`)
  await browser.waitFor(`document.querySelector('.pdf-frame')?.getAttribute('src').includes('link=${before + 1}') || document.querySelector('.pdf-frame')?.getAttribute('src').includes('link=${before + 2}')`, { label: 'fresh link in iframe' })
  report.check('Reload preview fetches a new link and the iframe uses it', previewCalls > before, `${before} -> ${previewCalls}`)
  await browser.screenshot('documents_preview')

  // Expiry: a link that lives 2 seconds
  previewLifetime = 2
  await browser.eval(`[...document.querySelectorAll('.preview-actions .btn')].find((b) => /Reload/.test(b.textContent)).click()`)
  await browser.waitFor(`/valid until/.test(document.querySelector('.preview-bar [role=status]')?.textContent ?? '')`, { label: 'short link shown' })
  await browser.waitFor(`/expired/.test(document.querySelector('.preview-bar [role=status]')?.textContent ?? '')`, { timeout: 8000, label: 'expiry notice' })
  ui = await read()
  report.check('when the link runs out the screen says so', /expired/.test(ui.previewStatus), ui.previewStatus)
  report.check('an expired link is not offered for opening in a new tab; "Get a fresh link" replaces it', JSON.stringify(ui.previewButtons.map((b) => b.replace(/\s+/g, ' '))) === JSON.stringify(['Get a fresh link']), JSON.stringify(ui.previewButtons))
  previewLifetime = 300
  const beforeFresh = previewCalls
  await browser.click('.preview-actions .btn-primary')
  await browser.waitFor(`/Link valid until/.test(document.querySelector('.preview-bar [role=status]')?.textContent ?? '')`, { label: 'fresh link valid' })
  ui = await read()
  report.check('"Get a fresh link" requests a new URL and the notice goes away', previewCalls > beforeFresh && /Link valid until/.test(ui.previewStatus) && ui.previewButtons.length === 2, `${beforeFresh} -> ${previewCalls}`)

  // Deep link straight to a preview (what the Overview and the Assistant use)
  const callsBeforeDeepLink = previewCalls
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(first.document_id)}&view=pdf`)
  await browser.waitFor(`!!document.querySelector('.pdf-frame')`, { label: 'deep link preview' })
  ui = await read()
  report.check('a link with ?doc=...&view=pdf opens the preview directly', ui.panel?.title === first.name && ui.frame !== null && previewCalls > callsBeforeDeepLink)

  // Close
  await browser.click('.details .btn-icon')
  await sleep(300)
  ui = await read()
  report.check('closing the panel clears the address', ui.panel === null && ui.path === '/documents', ui.path)

  // Unknown document in the address
  await browser.goto(`${APP}/documents?doc=bm90LWEtcmVhbC1kb2N1bWVudA`)
  await browser.waitFor(`document.querySelectorAll('table.table tbody tr').length === 12`, { label: 'rows' })
  await browser.waitFor(`document.querySelectorAll('.banner').length > 0`, { label: 'banner' })
  ui = await read()
  report.check('an unknown document id shows a warning, not a crash', ui.banners.some((b) => /Document not found/.test(b)) && ui.panel === null, JSON.stringify(ui.banners))

  // Preview fails: backend says 404, then credentials expired
  previewAnswer = () => error(404, 'not_found', 'The document no longer exists.')
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(first.document_id)}&view=pdf`)
  await browser.waitFor(`!!document.querySelector('.details .state-error')`, { label: 'preview error' })
  ui = await read()
  report.check('a failed preview shows the backend message inside the panel and keeps the metadata', ui.errorTitle === 'The preview could not be loaded' && ui.panel?.title === first.name, ui.errorTitle)
  previewAnswer = (path) => ok(previewFor(decodeURIComponent(path.split('/')[3])))
  await browser.click('.details .state-error .btn')
  await browser.waitFor(`!!document.querySelector('.pdf-frame')`, { label: 'recovered preview' })
  report.check('"Try again" recovers once the backend answers', true)

  // List fails with expired credentials
  documentsAnswer = () => error(503, 'aws_credentials_unavailable', "AWS credentials are invalid or have expired. Run 'aws login' (or 'aws sso login') and retry.")
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`!!document.querySelector('.state-error')`, { label: 'list error' })
  ui = await read()
  report.check('expired credentials give a clear message and a retry button', ui.errorTitle === 'AWS credentials are not available' && (await browser.eval(`!!document.querySelector('.state-error .btn')`)), ui.errorTitle)
  await browser.screenshot('documents_error')
  documentsAnswer = () => ok(documents)
  await browser.click('.state-error .btn')
  await browser.waitFor(`document.querySelectorAll('table.table tbody tr').length === 12`, { label: 'recovered list' })
  report.check('retry loads the list again', true)

  // Backend down
  documentsAnswer = () => ({ networkError: true })
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`!!document.querySelector('.state-error')`, { label: 'network error' })
  ui = await read()
  report.check('an unreachable backend is named as such', ui.errorTitle === 'Cannot reach the backend', ui.errorTitle)
  documentsAnswer = () => ok(documents)

  // Layout with the panel open on a wide screen: names must stay readable
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(first.document_id)}&view=pdf`)
  await browser.waitFor(`!!document.querySelector('.pdf-frame') && document.querySelectorAll('table.table tbody tr').length === 12`)
  await sleep(300)
  const wide = await browser.eval(`(() => {
    const buttons = [...document.querySelectorAll('table.table .link-button')]
    const tallest = Math.max(...buttons.map((b) => b.getBoundingClientRect().height))
    const lineHeight = parseFloat(getComputedStyle(buttons[0]).lineHeight) || 22
    const view = document.querySelector('table.table .col-action .btn').getBoundingClientRect()
    const wrap = document.querySelector('.table-wrap')
    return { tallestLines: Math.round(tallest / lineHeight), buttonRight: view.right, buttonVisible: view.width > 0, tableScrolls: wrap.scrollWidth > wrap.clientWidth + 1, vw: window.innerWidth, hiddenCols: ['.col-type', '.col-modified', '.col-size'].every((s) => getComputedStyle(document.querySelector(s)).display === 'none') }
  })()`)
  report.check('with the panel open, no document name wraps onto more than 3 lines', wide.tallestLines <= 3, `${wide.tallestLines} lines`)
  report.check('with the panel open, the table does not scroll sideways', !wide.tableScrolls)
  report.check('with the panel open, the View PDF button is visible and inside the window', wide.buttonVisible && wide.buttonRight <= wide.vw, `right edge ${Math.round(wide.buttonRight)} of ${wide.vw}`)
  report.check('with the panel open, columns the panel repeats are hidden', wide.hiddenCols)
  await browser.screenshot('documents_wide_panel')

  // Selecting another document keeps the preview open (compare documents one after another)
  const other = documents.documents.find((d) => d.category === 'invoices' && d.document_id !== first.document_id)
  await browser.eval(`[...document.querySelectorAll('table.table tbody tr')].find((r) => r.textContent.includes(${JSON.stringify(other.name)})).querySelector('.link-button').click()`)
  await browser.waitFor(`document.querySelector('.details h2')?.textContent === ${JSON.stringify(other.name)} && !!document.querySelector('.pdf-frame')`, { label: 'preview follows selection' })
  ui = await read()
  report.check('choosing another document while a preview is open previews that document', ui.path.includes('view=pdf') && ui.frame !== null && ui.panel.title === other.name, ui.path)

  // Narrow screen with a selection
  await browser.viewport(390, 844, true)
  await sleep(500)
  ui = await read()
  report.check('no horizontal overflow at 390 px with the panel open', ui.overflow <= 0, String(ui.overflow))
  const phone = await browser.eval(`(() => {
    const row = document.querySelector('table.table tbody tr')
    const cells = [...row.querySelectorAll('td')]
    const labels = cells.map((td) => getComputedStyle(td, '::before').content.replace(/"/g, ''))
    const button = row.querySelector('.cell-action .btn').getBoundingClientRect()
    const wrap = document.querySelector('.table-wrap')
    const nav = [...document.querySelectorAll('.nav-link')].map((a) => Math.round(a.getBoundingClientRect().right))
    const name = row.querySelector('.link-button').getBoundingClientRect()
    return { labels, buttonRight: button.right, buttonLeft: button.left, tableScrolls: wrap.scrollWidth > wrap.clientWidth + 1, nav, vw: window.innerWidth, nameLines: Math.round(name.height / (parseFloat(getComputedStyle(row.querySelector('.link-button')).lineHeight) || 22)), headerHidden: getComputedStyle(document.querySelector('table.table thead')).position === 'absolute' }
  })()`)
  report.check('on a phone each row is a card with a label per value', ['Type', 'Category', 'Last modified', 'Size'].every((l) => phone.labels.includes(l)), JSON.stringify(phone.labels))
  report.check('on a phone nothing is hidden behind a sideways scroll', !phone.tableScrolls)
  report.check('on a phone the View PDF button is fully on screen', phone.buttonLeft >= 0 && phone.buttonRight <= phone.vw, `${Math.round(phone.buttonLeft)}..${Math.round(phone.buttonRight)} of ${phone.vw}`)
  report.check('on a phone the document name wraps over at most 3 lines', phone.nameLines <= 3, `${phone.nameLines} lines`)
  report.check('on a phone all four navigation items are inside the window', phone.nav.length === 4 && phone.nav.every((right) => right <= phone.vw), JSON.stringify(phone.nav))
  report.check('on a phone the column headings are replaced by the card labels', phone.headerHidden)
  await browser.screenshot('documents_390')
  await browser.viewport(1366, 900, false)

  const errors = browser.events.console.filter((c) => c.type === 'error')
  const warnings = browser.events.console.filter((c) => c.type === 'warning')
  report.check('no unexpected console warnings', warnings.length === 0, JSON.stringify(warnings).slice(0, 300))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 300))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
  report.note(`console errors seen (expected: the injected 404, 503 and network failures): ${errors.length}`)
} catch (e) {
  report.check('script ran to the end', false, e.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
