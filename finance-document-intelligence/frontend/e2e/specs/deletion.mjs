// Deleting a document from the Documents screen: the Delete action, the confirmation, the progress and the retry.
// The backend is replaced by scripted answers, so nothing is deleted anywhere. What is checked here is what the reader sees and
// what the screen sends: the typed file name (and nothing else) when deleting, one request even on a double click, a retry
// only for the Knowledge Base or Context step, and "Pending reconciliation" shown plainly when the graph node remains.
import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { error, healthBody, ingestionStatusFor, installMock, isIngestionStatusPath, ok, recorded } from '../lib/mock.mjs'
import { APP } from '../lib/env.mjs'

const report = reporter('deletion')
const documents = recorded('documents.json')
const doc = documents.documents.find((d) => d.name.startsWith('INV-001'))
const BUCKET = 'finance-doc-bucket'

const OPTIONS = { enabled: true, s3_bucket: BUCKET, s3_prefix: documents.prefix, confirmation: 'Type the file name to confirm.' }
let options = { ...OPTIONS, enabled: false }

const operation = (changes = {}) => ({
  operation_id: 'a1b2c3d4e5f60718',
  document_id: doc.document_id,
  document_name: doc.name,
  s3_bucket: BUCKET,
  s3_key: doc.s3_key,
  status: 'pending',
  s3: { status: 'pending', bucket: BUCKET, key: doc.s3_key, deleted_at: null },
  knowledge_base: { status: 'not_started', ingestion_job_id: null, ingestion_job_status: null, documents_deleted: null },
  context: { status: 'not_started', document_node_id: null, node_found_before: null, orphan_candidates: [], reconciliation_note: null },
  error: null,
  message: 'The deletion is queued.',
  retry_count: 0,
  can_retry: false,
  retry_step: null,
  started_at: '2030-01-01T10:00:00.000+00:00',
  completed_at: null,
  history: [],
  ...changes,
})
const S3_DONE = { status: 'deleted', bucket: BUCKET, key: doc.s3_key, deleted_at: '2030-01-01T10:00:01.000+00:00' }
const KB_DONE = { status: 'verified', ingestion_job_id: 'JOB0000001', ingestion_job_status: 'COMPLETE', documents_deleted: 1 }
const candidate = { node_id: 'supplier-only-here', label: 'Only Here Ltd', node_type: 'Supplier', reason: 'connected only to the Document node that is still in the graph' }

const states = {
  running: [
    operation({ status: 'deleting_from_s3', s3: { ...S3_DONE, status: 'deleting', deleted_at: null }, message: 'Deleting the document from S3.' }),
    operation({ status: 'knowledge_base_syncing', s3: S3_DONE, knowledge_base: { ...KB_DONE, status: 'syncing', ingestion_job_status: 'IN_PROGRESS' }, message: 'Syncing the Knowledge Base.' }),
    operation({ status: 'context_updating', s3: S3_DONE, knowledge_base: KB_DONE, context: { status: 'checking', document_node_id: null, node_found_before: true, orphan_candidates: [], reconciliation_note: null } }),
    operation({
      status: 'partially_completed',
      s3: S3_DONE,
      knowledge_base: KB_DONE,
      context: { status: 'pending_reconciliation', document_node_id: 'document:x', node_found_before: true, orphan_candidates: [candidate], reconciliation_note: 'The Document node is still in the AWS Context graph.' },
      error: { step: 'context', code: 'context_pending_reconciliation', message: 'The Document node is still in the graph.' },
      message: 'The document is deleted from S3 and the Knowledge Base, but its node is still in the AWS Context graph (pending reconciliation).',
      can_retry: true,
      retry_step: 'context',
      completed_at: '2030-01-01T10:05:00.000+00:00',
    }),
  ],
  retried: operation({
    status: 'completed', s3: S3_DONE, knowledge_base: KB_DONE, retry_count: 1,
    context: { status: 'verified', document_node_id: 'document:x', node_found_before: true, orphan_candidates: [], reconciliation_note: 'The Document node is gone from the graph.' },
    message: 'Completed: S3, the Knowledge Base and the AWS Context graph no longer hold the document.', completed_at: '2030-01-01T10:06:00.000+00:00',
  }),
  s3Failed: operation({
    status: 'failed', s3: { status: 'failed', bucket: BUCKET, key: doc.s3_key, deleted_at: null },
    error: { step: 's3', code: 'aws_access_denied', message: 'S3 refused the delete.' }, message: 'The deletion stopped: S3 did not confirm the deletion. Nothing else was changed.',
    completed_at: '2030-01-01T10:00:02.000+00:00',
  }),
}

const posts = [] // POST /deletions bodies
const retries = []
let polls = 0
let current = 'running'
let listCalls = 0
let startAnswer = () => ok(states.running[0], 150)

const browser = await launch({ width: 1366, height: 900 })
const mock = await installMock(browser, [
  { match: isIngestionStatusPath, respond: (p) => ingestionStatusFor(p) },
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p === '/api/documents', respond: () => { listCalls += 1; return ok(documents) } },
  { match: (p) => /^\/api\/documents\/[^/]+\/preview$/.test(p), respond: () => ok({ document_id: doc.document_id, url: `${APP}/favicon.svg`, expires_in_seconds: 300, expires_at: new Date().toISOString() }) },
  { match: (p, m) => p === '/api/documents/deletion-options' && m === 'GET', respond: () => ok(options) },
  {
    match: (p, m) => /^\/api\/documents\/[^/]+\/deletions$/.test(p) && m === 'POST',
    respond: (p, m, body) => {
      posts.push({ path: p, body })
      return startAnswer()
    },
  },
  {
    match: (p, m) => /^\/api\/documents\/deletions\/[^/]+$/.test(p) && m === 'GET',
    respond: () => {
      if (current === 'running') {
        const next = states.running[Math.min(1 + polls, states.running.length - 1)]
        polls += 1
        return ok(next)
      }
      return ok(states[current])
    },
  },
  {
    match: (p, m) => /^\/api\/documents\/deletions\/[^/]+\/retry$/.test(p) && m === 'POST',
    respond: (p) => {
      retries.push(p)
      current = 'retried'
      return { status: 202, body: operation({ ...states.running[2], status: 'context_updating', retry_count: 1 }) }
    },
  },
])

const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.replace(/\\s+/g, ' ').trim() : null)
    const dialog = document.querySelector('.delete-dialog')
    const rows = [...document.querySelectorAll('.table-stack tbody tr')]
    const confirm = [...document.querySelectorAll('.delete-footer .btn')].find((b) => /Delete permanently/.test(b.textContent))
    return {
      deleteButtons: [...document.querySelectorAll('button[aria-label^="Delete document:"]')].map((b) => ({ disabled: b.disabled, title: b.title })),
      rows: rows.length,
      dialogOpen: !!dialog?.open,
      title: text(document.querySelector('#delete-title')),
      facts: text(document.querySelector('.delete-facts')),
      warning: text(document.querySelector('.delete-dialog .banner-danger')),
      confirmLabel: text(document.querySelector('.delete-confirm')),
      confirmDisabled: confirm ? confirm.disabled : null,
      footer: [...document.querySelectorAll('.delete-footer .btn')].map((b) => text(b)),
      badge: text(document.querySelector('.delete-overall .badge')),
      steps: [...document.querySelectorAll('.delete-step')].map((s) => text(s)),
      message: text(document.querySelector('.delete-progress > p')),
      banners: [...document.querySelectorAll('.delete-dialog .banner')].map((b) => text(b)),
      candidates: [...document.querySelectorAll('.delete-candidates li')].map((l) => text(l)),
      retry: text([...document.querySelectorAll('.delete-progress .btn')].find((b) => /Retry|again/.test(b.textContent))),
      overflow: dialog ? dialog.scrollWidth - dialog.clientWidth : 0,
      pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
      rowNames: rows.map((r) => text(r.querySelector('.link-button'))),
    }
  })()`)
const openDialog = async () => {
  await browser.eval(`document.querySelector('button[aria-label=${JSON.stringify('Delete document: ' + doc.name)}]').click()`)
  await browser.waitFor(`!!document.querySelector('.delete-dialog')?.open`, { label: 'dialog' })
}
const closeDialog = async () => {
  await browser.eval(`[...document.querySelectorAll('.delete-footer .btn')].find((b) => /Cancel|Close/.test(b.textContent)).click()`)
  await browser.waitFor(`!document.querySelector('.delete-dialog')`, { label: 'dialog closed' })
}

try {
  // ---------------------------------------------------------------- switched off
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('.table-stack tbody tr').length > 0`, { label: 'documents' })
  await sleep(500)
  let ui = await read()
  report.check('every row has a Delete button', ui.deleteButtons.length === documents.documents.length && ui.rows === documents.documents.length, String(ui.deleteButtons.length))
  report.check('while the backend has deletion switched off, every Delete button is disabled and says why', ui.deleteButtons.every((b) => b.disabled && /switched off/.test(b.title)), JSON.stringify(ui.deleteButtons[0]))
  await browser.eval(`document.querySelector('button[aria-label^="Delete document:"]').click()`)
  await sleep(300)
  report.check('clicking a disabled Delete opens nothing and sends nothing', !(await read()).dialogOpen && posts.length === 0)

  // ---------------------------------------------------------------- confirmation
  options = OPTIONS
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('.table-stack tbody tr').length > 0`, { label: 'documents' })
  await sleep(500)
  ui = await read()
  report.check('when deletion is switched on, the Delete buttons are enabled', ui.deleteButtons.every((b) => !b.disabled))
  await openDialog()
  ui = await read()
  report.check('the dialog asks before anything happens', /Delete this document permanently/.test(ui.title) && ui.posts === undefined && posts.length === 0, ui.title)
  report.check('it shows the document name, the S3 bucket and the exact S3 object key', ui.facts.includes(doc.name) && ui.facts.includes(BUCKET) && ui.facts.includes(doc.s3_key), ui.facts)
  report.check('it warns that the deletion is permanent and removes the indexed knowledge', /cannot be undone/i.test(ui.warning) && /permanently deleted from Amazon S3/.test(ui.warning) && /Knowledge Base/.test(ui.warning) && /AWS Context/.test(ui.warning), ui.warning)
  report.check('it never offers to delete graph entities', !/delete (the )?(suppliers?|entities|nodes)/i.test(ui.warning))
  report.check('the file name must be typed, and Delete permanently is disabled until it is', ui.confirmDisabled === true && ui.confirmLabel.includes(doc.name))
  await browser.type('.delete-confirm input', doc.name.slice(0, -1))
  report.check('a name that is almost right is not enough', (await read()).confirmDisabled === true)
  await browser.type('.delete-confirm input', doc.name.toLowerCase() === doc.name ? doc.name.toUpperCase() : doc.name.toLowerCase())
  report.check('a name with the wrong case is not enough', (await read()).confirmDisabled === true)
  await closeDialog()
  report.check('Cancel closes the dialog and nothing was sent', posts.length === 0 && retries.length === 0)
  await browser.screenshot('deletion_confirm')

  // ---------------------------------------------------------------- deleting: pending reconciliation
  await openDialog()
  await browser.type('.delete-confirm input', doc.name)
  report.check('typing the exact file name enables Delete permanently', (await read()).confirmDisabled === false)
  await browser.eval(`(() => { const b = [...document.querySelectorAll('.delete-footer .btn')].find((x) => /Delete permanently/.test(x.textContent)); b.click(); b.click(); b.click() })()`)
  await browser.waitFor(`!!document.querySelector('.delete-progress')`, { label: 'progress' })
  await sleep(300)
  report.check('one request is sent even when the button is clicked three times', posts.length === 1, String(posts.length))
  report.check('the request carries only the typed file name, to the document id of the selected row', JSON.stringify(posts[0].body) === JSON.stringify({ confirm_name: doc.name }) && posts[0].path === `/api/documents/${doc.document_id}/deletions`, JSON.stringify(posts[0]))
  ui = await read()
  report.check('progress is shown with the S3, Knowledge Base and Context steps', ui.steps.length === 3 && /Amazon S3/.test(ui.steps[0]) && /Knowledge Base/.test(ui.steps[1]) && /AWS Context/.test(ui.steps[2]), JSON.stringify(ui.steps))
  report.check('the dialog says the deletion is running and offers no retry yet', !ui.retry && ui.footer.some((f) => /keeps running/.test(f)), JSON.stringify(ui.footer))
  await browser.key('Escape')
  await sleep(300)
  report.check('Escape does not hide a deletion that is running', (await read()).dialogOpen === true)
  await browser.screenshot('deletion_running')
  await browser.waitFor(`document.querySelector('.delete-overall .badge')?.textContent === 'Partially completed'`, { timeout: 25_000, label: 'partially completed' })
  ui = await read()
  report.check('the final status is Partially completed, not Completed, when the graph node remains', ui.badge === 'Partially completed' && !ui.banners.some((b) => /^Completed/.test(b)), String(ui.badge))
  report.check('S3 and the Knowledge Base show as done, the Context step as pending reconciliation', /Deleted and confirmed/.test(ui.steps[0]) && /no longer indexed/.test(ui.steps[1]) && /Pending reconciliation/.test(ui.steps[2]), JSON.stringify(ui.steps))
  report.check('a Pending reconciliation notice says the graph node is still there and that the app does not change the graph', ui.banners.some((b) => /Pending reconciliation/.test(b) && /still in the AWS Context graph/.test(b) && /does not change the graph/.test(b)), JSON.stringify(ui.banners))
  report.check('entities that were connected only to the document are listed for review, with a note that nothing was deleted', ui.candidates.length === 1 && /Only Here Ltd/.test(ui.candidates[0]) && ui.banners.length >= 1, JSON.stringify(ui.candidates))
  report.check('only the Context step can be retried, and the screen says S3 is not touched again', ui.retry === 'Check the AWS Context graph again' && /not touched again/.test(await browser.eval(`document.querySelector('.delete-progress').innerText`)), String(ui.retry))
  report.check('the document list was read again once S3 had lost the object', listCalls >= 2, String(listCalls))
  await browser.screenshot('deletion_pending_reconciliation')

  // ---------------------------------------------------------------- retry
  const before = listCalls
  await browser.eval(`[...document.querySelectorAll('.delete-progress .btn')].find((b) => /again/.test(b.textContent)).click()`)
  await browser.waitFor(`document.querySelector('.delete-overall .badge')?.textContent === 'Completed'`, { timeout: 15_000, label: 'completed' })
  ui = await read()
  report.check('a retry goes to the retry endpoint of that operation, once', retries.length === 1 && /\/deletions\/a1b2c3d4e5f60718\/retry$/.test(retries[0]), JSON.stringify(retries))
  report.check('Completed appears only when S3, the Knowledge Base and Context are all verified', ui.badge === 'Completed' && /Deleted and confirmed/.test(ui.steps[0]) && /no longer indexed/.test(ui.steps[1]) && /gone from the graph/.test(ui.steps[2]), JSON.stringify(ui.steps))
  report.check('no retry is offered once everything is verified', !ui.retry)
  await sleep(500)
  report.check('the document list was read again at the end', listCalls > before, `${before} -> ${listCalls}`)
  await closeDialog()

  // ---------------------------------------------------------------- S3 failure: nothing to retry
  current = 's3Failed'
  startAnswer = () => ok(states.s3Failed, 100)
  await openDialog()
  await browser.type('.delete-confirm input', doc.name)
  await browser.eval(`[...document.querySelectorAll('.delete-footer .btn')].find((x) => /Delete permanently/.test(x.textContent)).click()`)
  await browser.waitFor(`document.querySelector('.delete-overall .badge')?.textContent === 'Failed'`, { timeout: 15_000, label: 'failed' })
  ui = await read()
  report.check('when S3 fails the status is Failed with the reason, and Knowledge Base and Context stay not started', ui.badge === 'Failed' && ui.banners.some((b) => /S3 refused the delete/.test(b)) && /Not started/.test(ui.steps[1]) && /Not started/.test(ui.steps[2]), JSON.stringify(ui.steps))
  report.check('after an S3 failure there is no retry button: S3 deletion is never retried', !ui.retry)
  await closeDialog()

  // ---------------------------------------------------------------- the backend refuses
  startAnswer = () => error(403, 'deletion_disabled', 'Document deletion is switched off. Nothing was changed.')
  await openDialog()
  await browser.type('.delete-confirm input', doc.name)
  await browser.eval(`[...document.querySelectorAll('.delete-footer .btn')].find((x) => /Delete permanently/.test(x.textContent)).click()`)
  await browser.waitFor(`!!document.querySelector('.delete-dialog .banner-danger[role=alert]') && document.querySelector('.delete-dialog').innerText.includes('Nothing was deleted')`, { timeout: 10_000, label: 'refusal' })
  ui = await read()
  report.check('a refusal by the backend is explained and says nothing was deleted; the dialog stays open to try again or cancel', ui.dialogOpen && ui.banners.some((b) => /switched off/.test(b) && /Nothing was deleted/.test(b)) && ui.footer.includes('Cancel'), JSON.stringify(ui.banners))
  await closeDialog()

  // ---------------------------------------------------------------- phone
  options = OPTIONS
  current = 'running'
  await browser.viewport(390, 844, true)
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('.table-stack tbody tr').length > 0`, { label: 'documents (phone)' })
  await sleep(500)
  await openDialog()
  ui = await read()
  const box = await browser.eval(`(() => { const r = document.querySelector('.delete-dialog').getBoundingClientRect(); return { left: Math.round(r.left), right: Math.round(r.right), w: window.innerWidth } })()`)
  report.check('on a phone the dialog fits inside the screen without sideways scrolling', box.left >= 0 && box.right <= box.w && ui.overflow <= 0 && ui.pageOverflow <= 0, JSON.stringify(box))
  await browser.screenshot('deletion_390')
  await closeDialog()

  report.check('no console errors from the app itself', browser.events.console.filter((c) => c.type === 'error').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'error')).slice(0, 400))
  report.check('no console warnings', browser.events.console.filter((c) => c.type === 'warning').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'warning')).slice(0, 400))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 400))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
} catch (e) {
  report.caught(e)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
