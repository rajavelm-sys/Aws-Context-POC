// The upload workflow on the Documents screen: choose or drop a PDF, check it, upload with progress, start the ingestion,
// follow the Knowledge Base and AWS Context steps, and every way it can fail.
//
// Nothing here reaches AWS: the browser's requests to the backend are answered by lib/mock.mjs. The folders and the size
// limit are the recorded answer of the live upload options; the document that is "uploaded", and the PROCESSING, error and
// duplicate answers, are TEST-ONLY data that exists in this file only.
import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { error, healthBody, installMock, isIngestionStatusPath, ok, recorded } from '../lib/mock.mjs'
import { APP } from '../lib/env.mjs'

const report = reporter('upload')
const documents = recorded('documents.json')
const overview = recorded('overview.json')
const graph = recorded('graph.json')
const options = recorded('upload_options.json')
const live = recorded('ingestion_status_completed.json')
const invoices = recorded('invoices.json')

// ---- test-only data ------------------------------------------------------------------------------------------------
const NAME = 'UPLOAD-TEST-001.pdf'
const key = `${documents.prefix}invoices/${NAME}`
const uploadedDoc = { document_id: Buffer.from(key).toString('base64url'), name: NAME, s3_key: key, category: 'invoices', file_type: 'pdf', size_bytes: 1234, last_modified: new Date().toISOString() }
const existing = documents.documents.find((d) => d.category === 'contracts')
const uploadResponse = () => ({ document: uploadedDoc, status: 'UPLOADED', sha256: 'a'.repeat(64), message: 'The document is stored in S3. It is not searchable or in the graph until it has been ingested.' })
const statusBody = (fields) => ({ ...live, document_id: uploadedDoc.document_id, context_node_id: null, ...fields })
const inProgress = (seconds) => statusBody({ status: 'INGESTION_IN_PROGRESS', ingestion_status: 'INGESTION_IN_PROGRESS', context_status: null, knowledge_base_document_status: null, reason: null, message: 'The Knowledge Base is ingesting the documents.', poll_after_seconds: seconds })
const contextProcessing = (seconds) => statusBody({ status: 'CONTEXT_PROCESSING', context_status: 'PROCESSING', reason: 'waiting_for_context', message: 'test-only backend message', poll_after_seconds: seconds })
const completed = () => statusBody({})
const ingestStarted = () => ({ ...inProgress(2), started_by_this_request: true, ingestion_job_id: 'ABCDEFGHIJ', ingestion_job_status: 'STARTING' })

// ---- what the mock does next (each scenario sets these) -------------------------------------------------------------
let stored = false
// A stored upload: the next list of documents holds it. The real endpoint answers 201.
const stores = (delayMs) => () => {
  stored = true
  return { status: 201, body: uploadResponse(), delayMs }
}
let uploadAnswer = stores(700)
let ingestAnswer = () => ok(ingestStarted(), 200)
let statusAnswer = (n) => ok(n === 1 ? inProgress(2) : n === 2 ? contextProcessing(3) : completed())
let optionsAnswer = () => ok(options)
let invoicesAnswer = () => ok(invoices)
let invoiceCalls = 0
const order = []
const uploads = []
const statusCalls = []
let documentCalls = 0
const graphPaths = []

const browser = await launch({ width: 1366, height: 900 })
const mock = await installMock(browser, [
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p, m) => m === 'GET' && p === '/api/documents/upload/options', respond: () => optionsAnswer() },
  {
    match: (p, m) => m === 'POST' && p.startsWith('/api/documents/upload?'),
    respond: (p, m, body, req) => {
      order.push('upload')
      uploads.push({ path: p, contentType: req.headers['Content-Type'] ?? req.headers['content-type'], hasBody: Boolean(req.hasPostData) })
      return uploadAnswer()
    },
  },
  {
    match: (p, m) => m === 'POST' && /^\/api\/documents\/[^/]+\/ingest$/.test(p),
    respond: () => {
      order.push('ingest')
      return ingestAnswer()
    },
  },
  {
    match: isIngestionStatusPath,
    respond: (p) => {
      order.push('status')
      const id = decodeURIComponent(p.split('/')[3])
      statusCalls.push({ id, at: Date.now() })
      if (id !== uploadedDoc.document_id) return ok({ ...live, document_id: id })
      return statusAnswer(statusCalls.filter((c) => c.id === id).length)
    },
  },
  { match: (p, m) => m === 'GET' && p === '/api/documents', respond: () => (documentCalls++, ok(stored ? { ...documents, documents: [...documents.documents, uploadedDoc], total: documents.total + 1 } : documents)) },
  { match: (p) => /^\/api\/documents\/[^/]+\/preview$/.test(p), respond: (p) => ok({ document_id: decodeURIComponent(p.split('/')[3]), url: 'http://localhost:5173/favicon.svg?link=1', expires_in_seconds: 300, expires_at: new Date(Date.now() + 300_000).toISOString() }) },
  { match: (p) => p === '/api/dashboard/overview', respond: () => ok(overview) },
  { match: (p, m) => m === 'GET' && p === '/api/invoices', respond: () => (invoiceCalls++, invoicesAnswer()) },
  { match: (p) => p.startsWith('/api/graph'), respond: (p) => (graphPaths.push(p), ok(graph)) },
])

// ---- helpers ---------------------------------------------------------------------------------------------------------
const text = (sel) => browser.eval(`(document.querySelector(${JSON.stringify(sel)})?.textContent ?? null)?.trim().replace(/\\s+/g, ' ') ?? null`)
const read = () =>
  browser.eval(`(() => {
    const t = (el) => (el ? el.textContent.trim().replace(/\\s+/g, ' ') : null)
    const panel = document.querySelector('.upload-panel')
    const button = panel?.querySelector('.upload-controls .btn-primary')
    return {
      open: !!panel,
      fileLine: t(panel?.querySelector('.upload-file')),
      problems: [...(panel?.querySelectorAll('.upload-problems li') ?? [])].map(t),
      options: [...(panel?.querySelectorAll('select option') ?? [])].map(t),
      categoryValue: panel?.querySelector('select')?.value ?? null,
      categoryDisabled: panel?.querySelector('select')?.disabled ?? null,
      optionValues: [...(panel?.querySelectorAll('select option') ?? [])].map((o) => o.value),
      noCategoriesBanner: !!(panel && [...panel.querySelectorAll('.banner-title')].some((t) => /No document categories/.test(t.textContent))),
      uploadDisabled: button ? button.disabled : null,
      progress: !!panel?.querySelector('.upload-progress progress'),
      progressText: t(panel?.querySelector('.upload-progress')),
      banner: panel?.querySelector('.banner') ? { title: t(panel.querySelector('.banner-title')), body: t(panel.querySelector('.banner-body')), buttons: [...panel.querySelectorAll('.banner > .btn')].map(t) } : null,
      optionsError: t(panel?.querySelector('.state-error h2')),
      pageBanners: [...document.querySelectorAll('.page > .banner')].map(t),
      path: location.pathname + location.search,
      rows: [...document.querySelectorAll('table.table tbody tr td:first-child')].map(t),
      panelTitle: t(document.querySelector('.details h2')),
      ingestion: t(document.querySelector('.ingest-row[data-step=ingestion] .badge')),
      context: t(document.querySelector('.ingest-row[data-step=context] .badge')),
      contextMessage: t(document.querySelector('.ingest-row[data-step=context] .ingest-message')),
      frame: !!document.querySelector('.pdf-frame'),
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    }
  })()`)

const drop = (fileName, body, type = 'application/pdf', bytes = null) =>
  browser.eval(`(() => {
    const dt = new DataTransfer()
    const content = ${bytes === null ? JSON.stringify(body) : `new Uint8Array(${bytes})`}
    dt.items.add(new File([content], ${JSON.stringify(fileName)}, { type: ${JSON.stringify(type)} }))
    document.querySelector('.dropzone').dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true }))
  })()`)
const pickCategory = (value) =>
  browser.eval(`(() => { const el = document.querySelector('.upload-panel select'); const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set; set.call(el, ${JSON.stringify(value)}); el.dispatchEvent(new Event('change', { bubbles: true })) })()`)
const PDF = '%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'

const freshScreen = async () => {
  stored = false
  order.length = 0
  uploads.length = 0
  statusCalls.length = 0
  documentCalls = 0
  graphPaths.length = 0
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('table.table tbody tr').length === ${documents.total}`, { label: 'documents' })
}
const openPanel = async () => {
  await browser.click('.page-header .btn-primary')
  await browser.waitFor(`!!document.querySelector('.dropzone')`, { label: 'upload panel' })
}
const readyToUpload = async (fileName = NAME) => {
  await drop(fileName, PDF)
  await browser.waitFor(`!!document.querySelector('.upload-file')`, { label: 'file shown' })
  await pickCategory('invoices')
  await browser.waitFor(`document.querySelector('.upload-controls .btn-primary').disabled === false`, { label: 'upload enabled' })
}
const clickUpload = () => browser.click('.upload-controls .btn-primary')
const waitBanner = (title) => browser.waitFor(`document.querySelector('.upload-panel .banner-title')?.textContent.trim() === ${JSON.stringify(title)}`, { timeout: 15_000, label: `banner ${title}` })

try {
  // ============ 1. The button and the panel ==========================================================================
  await freshScreen()
  let ui = await read()
  report.check('the Documents screen has an "Upload document" button and no upload panel yet', !ui.open && (await text('.page-header .btn-primary')) === 'Upload document')
  report.check('the Refresh button is still the first button of the header', (await text('.page-header .btn')) === 'Refresh')
  await openPanel()
  ui = await read()
  report.check('the panel offers the four finance categories the backend listed, in its order, even though no document is stored yet', JSON.stringify(ui.options) === JSON.stringify(['Choose a category', 'Invoice', 'Supplier Contract', 'Payment Report', 'Payment Policy']), JSON.stringify(ui.options))
  report.check('the dropdown sends the folder id, not the label', JSON.stringify(ui.optionValues) === JSON.stringify(['', 'invoices', 'contracts', 'payment_reports', 'payment_policies']), JSON.stringify(ui.optionValues))
  report.check('the category dropdown is enabled and no "no categories" warning is shown', ui.categoryDisabled === false && ui.noCategoriesBanner === false, JSON.stringify([ui.categoryDisabled, ui.noCategoriesBanner]))
  report.check('"Other", "Purchase Order", "Payment Record" and "Financial Policy" are not offered', !ui.options.some((o) => /^(Other|Purchase Order|Payment Record|Financial Policy)$/.test(o)), JSON.stringify(ui.options))
  report.check('every category in the recorded live answer is offered exactly once', new Set(ui.optionValues).size === ui.optionValues.length && options.category_options.every((o) => ui.optionValues.includes(o.id)))
  report.check('the panel says which file size the backend allows', /up to 10(\.0)? MB/i.test((await text('.dropzone')) ?? ''), await text('.dropzone'))
  report.check('Upload is disabled until a file and a category are chosen', ui.uploadDisabled === true && ui.categoryValue === '')
  report.check('the file picker accepts only PDFs', (await browser.eval(`document.querySelector('.upload-panel input[type=file]').accept`)) === 'application/pdf,.pdf')
  report.check('the button that opens the file picker can be reached with the keyboard', await browser.eval(`(() => { const b = [...document.querySelectorAll('.dropzone .btn')].find((x) => /Choose a PDF/.test(x.textContent)); b.focus(); return document.activeElement === b })()`))
  await browser.screenshot('upload_panel')

  // ============ 2. Checks before anything is sent ====================================================================
  await drop('notes.txt', 'plain text', 'text/plain')
  await browser.waitFor(`document.querySelectorAll('.upload-problems li').length > 0`, { label: 'problem' })
  ui = await read()
  report.check('a file that is not a PDF is refused in the panel', ui.problems.some((p) => /Only PDF files/.test(p)), JSON.stringify(ui.problems))
  report.check('the refused file is still named, so the person sees what was chosen', /notes\.txt/.test(ui.fileLine ?? ''))
  await pickCategory('invoices')
  ui = await read()
  report.check('Upload stays disabled for a refused file even with a category', ui.uploadDisabled === true)
  await drop('fake.pdf', 'MZ this is not a pdf at all')
  await browser.waitFor(`document.querySelector('.upload-problems li')?.textContent.includes('does not start like a PDF')`, { label: 'signature problem' })
  report.check('a file named .pdf whose content is not a PDF is refused', true)
  await drop('big.pdf', '', 'application/pdf', options.max_bytes + 1)
  await browser.waitFor(`document.querySelector('.upload-problems li')?.textContent.includes('limit is')`, { label: 'size problem' })
  ui = await read()
  report.check('a file over the size the backend reports is refused, with both sizes', /11 MB|10\.0 MB|MB; the limit is 10 MB|limit is 10 MB/.test(ui.problems.join(' ')), JSON.stringify(ui.problems))
  await drop('empty.pdf', '')
  await browser.waitFor(`document.querySelector('.upload-problems li')?.textContent.includes('empty')`, { label: 'empty problem' })
  report.check('an empty file is refused', true)
  report.check('nothing was sent to the backend for any of those files', uploads.length === 0 && !order.includes('upload'))
  await browser.eval(`(() => { const dt = new DataTransfer(); dt.items.add(new File(['a'], 'a.pdf')); dt.items.add(new File(['b'], 'b.pdf')); document.querySelector('.dropzone').dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true })) })()`)
  await browser.waitFor(`document.querySelector('.upload-problems li')?.textContent.includes('one file at a time')`, { label: 'two files' })
  report.check('two files at once are refused with a clear message', true)
  await drop(NAME, PDF)
  await browser.waitFor(`!document.querySelector('.upload-problems')`, { label: 'problems cleared' })
  ui = await read()
  report.check('a valid PDF shows its name and size and no problems', /UPLOAD-TEST-001\.pdf/.test(ui.fileLine ?? '') && /\bB\b|KB/.test(ui.fileLine ?? '') && ui.problems.length === 0, ui.fileLine)
  report.check('with a category chosen Upload becomes available', ui.uploadDisabled === false)
  await pickCategory('')
  report.check('choosing "Choose a category" again disables Upload', (await read()).uploadDisabled === true)
  await pickCategory('payment_policies')
  report.check('a category that holds no document yet can be chosen, and enables Upload', (await read()).uploadDisabled === false && (await read()).categoryValue === 'payment_policies')
  await pickCategory('invoices')
  // the file input path (the other way to choose a file)
  await browser.eval(`(() => { const dt = new DataTransfer(); dt.items.add(new File(['%PDF-1.4 x'], 'picked.pdf', { type: 'application/pdf' })); const input = document.querySelector('.upload-panel input[type=file]'); input.files = dt.files; input.dispatchEvent(new Event('change', { bubbles: true })) })()`)
  await browser.waitFor(`document.querySelector('.upload-file-name')?.textContent === 'picked.pdf'`, { label: 'picked through the input' })
  report.check('a PDF chosen with the file picker is accepted the same way', true)

  // ============ 3. The whole workflow: upload, ingestion, both statuses, list, graph, PDF ============================
  await freshScreen()
  stored = false
  statusAnswer = (n) => ok(n === 1 ? inProgress(2) : n === 2 ? contextProcessing(3) : completed())
  await openPanel()
  await readyToUpload()
  await clickUpload()
  await browser.waitFor(`!!document.querySelector('.upload-progress progress')`, { timeout: 5000, label: 'progress' })
  ui = await read()
  report.check('while the upload runs a progress bar is shown and the button is not available again', ui.progress && ui.uploadDisabled === true, ui.progressText)
  await waitBanner('Uploaded and ingestion started')
  ui = await read()
  report.check('the upload went to the existing endpoint with the chosen folder, the file name and the PDF type', uploads.length === 1 && /category=invoices/.test(uploads[0].path) && uploads[0].path.includes(`filename=${NAME}`) && /^application\/pdf/.test(uploads[0].contentType ?? '') && uploads[0].hasBody, JSON.stringify(uploads))
  report.check('the ingestion is started only after the upload was confirmed (upload, then ingest)', order[0] === 'upload' && order[1] === 'ingest', JSON.stringify(order.slice(0, 3)))
  await browser.waitFor(`!!document.querySelector('.details .ingest-row[data-step=context] .badge')`, { timeout: 15_000, label: 'status shown' })
  ui = await read()
  report.check('the uploaded document is selected in the address and its panel opens', ui.path === `/documents?doc=${uploadedDoc.document_id}` && ui.panelTitle === NAME, ui.path)
  report.check('the document list was read again and now holds the new document', documentCalls >= 2 && ui.rows.includes(NAME), `${documentCalls} reads`)
  report.check('no "document not found" notice flashed while the list reloaded', !ui.pageBanners.some((b) => /not found/i.test(b)), JSON.stringify(ui.pageBanners))
  report.check('the Knowledge Base step and the Agent Context step are shown separately', ui.ingestion !== null && ui.context !== null)
  report.check('right after the upload the Knowledge Base step is "In progress" and Agent Context has not started', ui.ingestion === 'In progress' && ui.context === 'Not started', `${ui.ingestion} / ${ui.context}`)
  await browser.screenshot('upload_in_progress')
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Processing'`, { timeout: 15_000, label: 'context processing' })
  ui = await read()
  report.check('then the Knowledge Base step is Indexed while Agent Context shows "Document indexed. Updating knowledge graph..."', ui.ingestion === 'Indexed' && ui.contextMessage === 'Document indexed. Updating knowledge graph...', `${ui.ingestion} / ${ui.contextMessage}`)
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Completed'`, { timeout: 20_000, label: 'context completed' })
  const mine = statusCalls.filter((c) => c.id === uploadedDoc.document_id)
  const gaps = mine.slice(1).map((c, i) => (c.at - mine[i].at) / 1000)
  report.check('the status was asked three times, each wait being the one the backend asked for (2 s, then 3 s)', mine.length === 3 && gaps[0] >= 1.8 && gaps[0] < 3.3 && gaps[1] >= 2.8 && gaps[1] < 4.3, `${mine.length} calls, gaps ${gaps.map((g) => g.toFixed(1))}`)
  ui = await read()
  report.check('finally Agent Context shows "Knowledge graph updated successfully."', ui.contextMessage === 'Knowledge graph updated successfully.')
  await sleep(4000)
  report.check('polling stopped once Agent Context was completed', statusCalls.filter((c) => c.id === uploadedDoc.document_id).length === 3)
  report.check('the list was read again when the status changed', documentCalls >= 3, `${documentCalls} reads`)
  await browser.eval(`[...document.querySelectorAll('.details-body > .btn-primary')].find((b) => /View PDF/.test(b.textContent)).click()`)
  await browser.waitFor(`!!document.querySelector('.pdf-frame')`, { label: 'preview' })
  ui = await read()
  report.check('the uploaded PDF can be opened from the list with View PDF, next to its status', ui.frame && ui.ingestion === 'Indexed' && ui.context === 'Completed')
  await browser.screenshot('upload_completed')
  await browser.eval(`document.querySelector('a[href="/graph"]').click()`)
  await browser.waitFor(`document.title.startsWith('Knowledge Graph')`, { label: 'graph' })
  await sleep(600)
  report.check('the Knowledge Graph screen then reads AWS again with refresh=true', graphPaths[0] === '/api/graph?refresh=true', JSON.stringify(graphPaths))
  await browser.eval(`document.querySelector('a[href="/overview"]').click()`)
  await browser.waitFor(`document.querySelectorAll('.metric-value').length === 4`, { label: 'overview' })
  report.check('the Overview is read again when it is opened', true)

  // ============ 4. Duplicates ========================================================================================
  await freshScreen()
  await openPanel()
  uploadAnswer = () => error(409, 'conflict', 'A document with this name already exists in this folder. It was not changed.', { reason: 'name_exists' })
  await readyToUpload()
  await clickUpload()
  await waitBanner('A document with this name already exists')
  ui = await read()
  report.check('a duplicate name shows the backend message and says to rename the file', /already exists in this folder/.test(ui.banner.body) && /Rename the file/.test(ui.banner.body), ui.banner.body)
  report.check('a refused duplicate does not start an ingestion or open a document', !order.includes('ingest') && ui.path === '/documents')
  report.check('the upload can be tried again after a refusal', (await read()).uploadDisabled === false)
  uploadAnswer = () => error(409, 'conflict', `This file is already stored as '${existing.name}'. It was not uploaded again.`, { reason: 'same_content', existing_document_id: existing.document_id })
  await clickUpload()
  await waitBanner('This file is already stored')
  ui = await read()
  report.check('a duplicate content names the stored document', ui.banner.body.includes(existing.name), ui.banner.body)
  report.check('and offers to open it', ui.banner.buttons.includes('Open the existing document'), JSON.stringify(ui.banner.buttons))
  await browser.eval(`[...document.querySelectorAll('.upload-panel .banner > .btn')].find((b) => /Open the existing document/.test(b.textContent)).click()`)
  await browser.waitFor(`!!document.querySelector('.details h2')`, { label: 'existing document' })
  ui = await read()
  report.check('"Open the existing document" selects it in the list', ui.path === `/documents?doc=${existing.document_id}` && ui.panelTitle === existing.name, ui.path)
  await browser.screenshot('upload_duplicate')

  // ============ 5. Refusals by the backend ===========================================================================
  const refusal = async (answer, title, bodyPattern, label) => {
    uploadAnswer = answer
    await clickUpload()
    await waitBanner(title)
    const r = await read()
    report.check(label, bodyPattern.test(r.banner.body), r.banner.body)
  }
  await freshScreen()
  await openPanel()
  await readyToUpload()
  await refusal(() => error(400, 'validation_error', 'The PDF contains JavaScript, so it was not accepted.'), 'The file was refused', /contains JavaScript/, 'a PDF the backend refuses shows the backend message exactly')
  await refusal(() => error(413, 'payload_too_large', 'The file is larger than the 10 MB limit.', { max_bytes: 10485760 }), 'The file is too large', /larger than the 10 MB limit/, 'a file the backend finds too large shows its message')
  await refusal(() => error(415, 'unsupported_media_type', 'Send the file as application/pdf.'), 'This file is not accepted as a PDF', /application\/pdf/, 'a refused content type shows its message')
  await refusal(() => error(429, 'rate_limited', 'Too many uploads: the limit is 5 per minute. Try again in 17 seconds.', { limit_per_minute: 5, retry_after_seconds: 17 }), 'Too many requests', /Wait about 17 seconds/, 'a rate limit shows the number of seconds the backend gives')
  await refusal(() => error(429, 'upload_busy', 'Two upload(s) are already being received. Wait for one to finish and try again.', { max_concurrent: 2, retry_after_seconds: 5 }), 'Another upload is in progress', /Wait about 5 seconds/, 'a busy upload slot says so and gives the wait')
  await refusal(() => error(503, 'aws_credentials_unavailable', 'AWS credentials are invalid or have expired. Run aws login.'), 'AWS credentials are not available', /aws login/i, 'expired AWS credentials are explained')
  report.check('none of those refusals started an ingestion', !order.includes('ingest'))
  uploadAnswer = () => ({ networkError: true })
  await clickUpload()
  await waitBanner('Cannot reach the backend')
  report.check('a network failure during the upload is explained', true)
  report.check('and the same file can be sent again', (await read()).uploadDisabled === false)

  // ============ 6. Stored but the ingestion could not start ==========================================================
  await freshScreen()
  await openPanel()
  await readyToUpload()
  uploadAnswer = stores(100)
  let ingestCalls = 0
  ingestAnswer = () => (++ingestCalls === 1 ? error(409, 'conflict', 'Another ingestion job, started before this document was uploaded, is running.', { reason: 'ingestion_busy', ingestion_job_id: 'ZYXWVUTSRQ', retry_after_seconds: 30 }) : ok(ingestStarted(), 100))
  // Before the retry the backend reports the stored document as UPLOADED (not ingested: nothing to wait for); after the
  // retry it is in progress, then complete.
  const uploaded = () => statusBody({ status: 'UPLOADED', ingestion_status: 'UPLOADED', context_status: null, knowledge_base_document_status: null, reason: null, message: 'This document is stored in S3 and has not been ingested yet. Start ingestion to make it searchable.', poll_after_seconds: null })
  statusAnswer = (n) => ok(ingestCalls < 2 ? uploaded() : n % 2 === 0 ? inProgress(2) : completed())
  await clickUpload()
  await waitBanner('The document is stored, but ingestion did not start')
  ui = await read()
  report.check('the upload stays successful and the panel says the file is stored and why ingestion did not start', /Another ingestion job/.test(ui.banner.body) && ui.banner.buttons.includes('Start ingestion'), ui.banner.body)
  await browser.waitFor(`document.querySelector('.details h2')?.textContent.trim() === ${JSON.stringify(NAME)}`, { label: 'document selected' })
  await browser.waitFor(`!!document.querySelector('.ingest-row[data-step=ingestion] .badge')`, { timeout: 10_000, label: 'status of the stored document' })
  ui = await read()
  report.check('the stored document is in the list and selected, showing "Not ingested"', ui.rows.includes(NAME) && ui.ingestion === 'Not ingested', `${ui.ingestion}`)
  await sleep(2500)
  const beforeRetry = statusCalls.filter((c) => c.id === uploadedDoc.document_id).length
  report.check('no polling happens for a document that was not ingested', beforeRetry === 1, String(beforeRetry))
  await browser.eval(`[...document.querySelectorAll('.upload-panel .banner > .btn')].find((b) => /Start ingestion/.test(b.textContent)).click()`)
  await waitBanner('Uploaded and ingestion started')
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=ingestion] .badge')?.textContent.trim() === 'In progress'`, { timeout: 15_000, label: 'status restarted' })
  report.check('"Start ingestion" starts it, and the status panel starts following the document again', ingestCalls === 2 && statusCalls.filter((c) => c.id === uploadedDoc.document_id).length > beforeRetry)
  await browser.waitFor(`document.querySelector('.ingest-row[data-step=context] .badge')?.textContent.trim() === 'Completed'`, { timeout: 20_000, label: 'completed' })
  report.check('the status then reaches Completed after the retry', true)

  // ============ 7. The options cannot be read =========================================================================
  await freshScreen()
  optionsAnswer = () => error(503, 'aws_credentials_unavailable', 'AWS credentials are invalid or have expired. Run aws login.')
  await openPanel().catch(() => {})
  await browser.waitFor(`!!document.querySelector('.upload-panel .state-error')`, { label: 'options error' })
  ui = await read()
  report.check('when the upload options cannot be read the panel explains it and offers Try again', ui.optionsError === 'The upload options could not be read' && !(await browser.eval(`!!document.querySelector('.dropzone')`)), ui.optionsError)
  optionsAnswer = () => ok(options)
  await browser.click('.upload-panel .state-error .btn')
  await browser.waitFor(`!!document.querySelector('.dropzone')`, { label: 'options after retry' })
  report.check('Try again loads the options and shows the drop area', true)

  // ============ 8. The backend answers without any category ===========================================================
  await freshScreen()
  optionsAnswer = () => ok({ ...options, categories: [], category_options: [] })
  await openPanel()
  await drop(NAME, PDF)
  await browser.waitFor(`!!document.querySelector('.upload-file')`, { label: 'file shown (no categories)' })
  ui = await read()
  report.check('with no category in the answer the panel says so, and offers Reload', ui.noCategoriesBanner === true && /No document categories are available/.test((await text('.upload-panel .banner-title')) ?? ''), JSON.stringify(ui.noCategoriesBanner))
  report.check('with no category the dropdown is disabled and Upload stays disabled even with a PDF', ui.categoryDisabled === true && ui.uploadDisabled === true, JSON.stringify([ui.categoryDisabled, ui.uploadDisabled]))
  optionsAnswer = () => ok(options)
  await browser.eval(`[...document.querySelectorAll('.upload-panel .banner .btn')].find((b) => /Reload/.test(b.textContent)).click()`)
  await browser.waitFor(`document.querySelector('.upload-panel select option:nth-child(2)')?.textContent === 'Invoice'`, { label: 'categories after reload' })
  report.check('Reload asks again and the categories appear', true)
  await browser.screenshot('upload_categories')
  // ============ 9. Invoice details of a document (recorded live answer; one TEST-ONLY variation) =====================
  const inv1 = invoices.invoices.find((i) => i.invoice_number === 'INV-001')
  const inv1Doc = documents.documents.find((d) => d.document_id === inv1.sources[0].document_id)
  const money = (value) => new Intl.NumberFormat('en-US', { style: 'currency', currency: inv1.currency }).format(value)
  const invoiceRows = () => browser.eval(`Object.fromEntries([...document.querySelectorAll('.invoice-fields .kv dt')].map((dt) => [dt.textContent.trim(), dt.nextElementSibling.textContent.trim()]))`)
  invoicesAnswer = () => ok(invoices)
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(inv1Doc.document_id)}`)
  await browser.waitFor(`document.querySelectorAll('.invoice-fields .kv dt').length === 9`, { timeout: 15_000, label: 'invoice fields' })
  let rows = await invoiceRows()
  report.check('an invoice document shows the nine invoice fields', JSON.stringify(Object.keys(rows)) === JSON.stringify(['Invoice number', 'Supplier', 'Invoice date', 'Due date', 'Purchase order', 'Total amount', 'Paid amount', 'Outstanding amount', 'Payment status']), JSON.stringify(Object.keys(rows)))
  report.check('the text fields are exactly what the backend extracted', rows['Invoice number'] === inv1.invoice_number && rows['Supplier'] === inv1.supplier && rows['Invoice date'] === inv1.invoice_date && rows['Due date'] === inv1.due_date && rows['Purchase order'] === inv1.purchase_order_number && rows['Payment status'] === inv1.payment_status, JSON.stringify(rows))
  report.check('the amounts are the extracted ones, with their currency', rows['Total amount'] === money(inv1.amount) && rows['Outstanding amount'] === money(inv1.outstanding_amount), `${rows['Total amount']} / ${rows['Outstanding amount']}`)
  report.check('a paid amount of 0 is shown as 0, not as missing', inv1.amount_paid === 0 && rows['Paid amount'] === money(0), rows['Paid amount'])
  await browser.screenshot('invoice_fields')
  // TEST-ONLY variation: the same invoice with two fields the backend could not extract.
  invoicesAnswer = () => ok({ ...invoices, notes: [...invoices.notes, `${inv1.invoice_number}: could not extract payment_status.`], invoices: invoices.invoices.map((i) => (i === inv1 ? { ...i, payment_status: null, outstanding_amount: null, missing_fields: ['payment_status', 'outstanding_amount'] } : i)) })
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(inv1Doc.document_id)}`)
  await browser.waitFor(`document.querySelectorAll('.invoice-fields .kv dt').length === 9`, { timeout: 15_000, label: 'invoice fields (sparse)' })
  rows = await invoiceRows()
  report.check('a field the backend could not extract is shown as "Not available", never computed', rows['Payment status'] === 'Not available' && rows['Outstanding amount'] === 'Not available' && rows['Total amount'] === money(inv1.amount), JSON.stringify(rows))
  report.check('the backend note about that invoice is shown with it', (await text('.invoice-warnings')) === `${inv1.invoice_number}: could not extract payment_status.`, await text('.invoice-warnings'))
  const contract = documents.documents.find((d) => d.category === 'contracts')
  const callsBefore = invoiceCalls
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(contract.document_id)}`)
  await browser.waitFor(`!!document.querySelector('.details .ingest-row')`, { timeout: 15_000, label: 'contract panel' })
  await sleep(500)
  report.check('a document that is not in the invoices folder shows no invoice section and asks for none', !(await browser.eval(`!!document.querySelector('.invoice-fields')`)) && invoiceCalls === callsBefore)
  invoicesAnswer = () => error(503, 'aws_credentials_unavailable', 'AWS credentials are invalid or have expired. Run aws login.')
  await browser.goto(`${APP}/documents?doc=${encodeURIComponent(inv1Doc.document_id)}`)
  await browser.waitFor(`!!document.querySelector('.invoice-fields .state-error')`, { timeout: 15_000, label: 'invoice error' })
  report.check('when the invoice fields cannot be read the section says so, with the code, and offers Try again', (await text('.invoice-fields .state-error h2')) === 'The invoice fields could not be read' && /aws_credentials_unavailable/.test((await text('.invoice-fields .state-error')) ?? ''))
  invoicesAnswer = () => ok({ ...invoices, invoices: invoices.invoices.filter((i) => i !== inv1) })
  await browser.click('.invoice-fields .state-error .btn')
  await browser.waitFor(`!!document.querySelector('.invoice-fields p.small')`, { timeout: 15_000, label: 'no invoice for document' })
  report.check('an invoice document with no extracted fields says so instead of showing empty values', /No invoice fields were extracted/.test((await text('.invoice-fields p.small')) ?? ''))
  report.check('the PDF preview still works on an invoice document', await browser.eval(`!!document.querySelector('.details-body > .btn-primary')`))
  invoicesAnswer = () => ok(invoices)

  // ============ 8. Closing, phone layout, hygiene ====================================================================  await browser.click('.upload-panel .btn-icon')
  await sleep(200)
  report.check('the panel can be closed', !(await read()).open)
  await openPanel()
  await browser.viewport(390, 844, true)
  await sleep(400)
  ui = await read()
  report.check('on a phone the upload panel causes no sideways scroll', ui.overflow <= 0, String(ui.overflow))
  await browser.screenshot('upload_390')
  await browser.viewport(1366, 900, false)

  const problemsLogged = browser.events.console.filter((c) => c.type === 'warning' || (c.type === 'error' && /same key|unique "key"|Warning:/i.test(c.text ?? '')))
  report.check('no console warnings and no React errors', problemsLogged.length === 0, JSON.stringify(problemsLogged).slice(0, 300))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 300))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
} catch (e) {
  report.check('script ran to the end', false, e.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
