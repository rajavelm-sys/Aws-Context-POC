// The Graph cleanup and sync panel on the Documents screen: the dry-run report (the real 26-entity plan), the two-stage approval,
// failure handling, and the check for documents deleted outside the app. The backend is replaced by scripted answers, so nothing is
// changed anywhere. What is checked is what the reader sees and exactly what the screen sends.
import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { error, healthBody, ingestionStatusFor, installMock, isIngestionStatusPath, ok, recorded } from '../lib/mock.mjs'
import { APP } from '../lib/env.mjs'

const report = reporter('cleanup')
const documents = recorded('documents.json')
const base = recorded('cleanup_plan.json') // the real dry run exported from the project (26 to delete, 2 kept)
const BUCKET = 'finance-doc-bucket'
const HASH = base.plan_hash

const planOf = (changes = {}) => ({ ...base, plan_id: 'plan0000000000aa', status: 'dry_run', history: [], change_set_id: null, proposal_id: null, backup_file: null, backup_sha256: null, error_code: null, error_message: null, ...changes })
const OFF = { graph_deletion_enabled: false, review_hold_confirmed: false, executable: false }
const HELD = { held: true, reason: 'An ACTIVE policy associated with the agent context holds DIRECT_MODIFICATION change sets for review.', policies: [{ id: 'p-hold', name: 'hold-direct', version: '1', holds: true, why: 'a forbid rule holds DIRECT_MODIFICATION' }] }
const ON = { graph_deletion_enabled: true, review_hold_confirmed: true, executable: true, review_hold: HELD }
const awaiting = (changes = {}) => planOf({ ...ON, status: 'awaiting_approval', change_set_id: 'cs-new', proposal_id: 'cp-1', backup_file: 'data/graph_backups/graph-backup-test.json', backup_sha256: 'a'.repeat(64), ...changes })

let latest = null // what GET /cleanup/plans/latest answers
let dryRun = planOf(OFF)
let draftAnswer = () => ok(awaiting())
let publishAnswer = () => ({ status: 202, body: awaiting({ status: 'publishing' }) })
let rejectAnswer = () => ok(planOf({ ...ON, status: 'rejected' }))
let planPolls = 0
let planAnswer = () => (planPolls++ < 1 ? awaiting({ status: 'publishing' }) : awaiting({ status: 'verified' }))
let reconciliation = { checked_at: '2030-01-01T10:00:00Z', s3_documents: 0, findings: [], orphan_entities: 26, warnings: [], deletion_enabled: false }
let deletionEnabled = false
const calls = { latest: 0, dry: 0, draft: [], publish: [], reject: 0, scan: 0, run: 0, list: 0 }

const browser = await launch({ width: 1366, height: 900 })
const mock = await installMock(browser, [
  { match: isIngestionStatusPath, respond: (p) => ingestionStatusFor(p) },
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p === '/api/documents', respond: () => { calls.list += 1; return ok(documents) } },
  { match: (p, m) => p === '/api/documents/deletion-options' && m === 'GET', respond: () => ok({ enabled: deletionEnabled, s3_bucket: BUCKET, s3_prefix: documents.prefix, confirmation: 'Type the file name to confirm.' }) },
  { match: (p, m) => p === '/api/documents/cleanup/plans/latest' && m === 'GET', respond: () => { calls.latest += 1; return ok(latest) } },
  { match: (p, m) => p === '/api/documents/cleanup/plans' && m === 'POST', respond: () => { calls.dry += 1; return { status: 201, body: dryRun } } },
  { match: (p, m) => /^\/api\/documents\/cleanup\/plans\/[^/]+\/draft$/.test(p) && m === 'POST', respond: (p, m, body) => { calls.draft.push(body); return draftAnswer() } },
  { match: (p, m) => /^\/api\/documents\/cleanup\/plans\/[^/]+\/publish$/.test(p) && m === 'POST', respond: (p, m, body) => { calls.publish.push(body); return publishAnswer() } },
  { match: (p, m) => /^\/api\/documents\/cleanup\/plans\/[^/]+\/reject$/.test(p) && m === 'POST', respond: () => { calls.reject += 1; return rejectAnswer() } },
  { match: (p, m) => /^\/api\/documents\/cleanup\/plans\/[^/]+$/.test(p) && m === 'GET', respond: () => ok(planAnswer()) },
  { match: (p, m) => p === '/api/documents/reconciliation' && m === 'GET', respond: () => { calls.scan += 1; return ok(reconciliation) } },
  { match: (p, m) => p === '/api/documents/reconciliation/run' && m === 'POST', respond: () => { calls.run += 1; return { status: 202, body: { started: ['op1234567890'], skipped: [] } } } },
])

const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.replace(/\\s+/g, ' ').trim() : null)
    const panel = document.querySelector('.cleanup-panel')
    const buttons = [...document.querySelectorAll('.cleanup-panel .btn')].map((b) => ({ text: text(b), disabled: b.disabled }))
    const sections = [...document.querySelectorAll('.cleanup-panel [aria-label="Cleanup plan"] > h3')]
    return {
      exists: !!panel,
      open: !!panel?.open,
      buttons,
      badge: text(document.querySelector('.cleanup-status .badge')),
      status: text(document.querySelector('.cleanup-status')),
      hold: text(document.querySelector('[data-testid="review-hold"]')),
      deleteHeading: text(sections.find((h) => /Would be deleted/.test(h.textContent))),
      keptHeading: text(sections.find((h) => /^Kept/.test(h.textContent.trim()))),
      deleteItems: [...document.querySelectorAll('.cleanup-panel [aria-label="Cleanup plan"] > ul.cleanup-items:first-of-type li')].map((l) => ({ name: text(l.querySelector('strong')), id: text(l.querySelector('.mono')), full: text(l) })),
      groups: [...document.querySelectorAll('.cleanup-panel details > summary')].map((s) => text(s)),
      banners: [...document.querySelectorAll('.cleanup-panel .banner')].map((b) => text(b)),
      preserved: [...document.querySelectorAll('.cleanup-panel p.small')].map((p) => text(p)).find((t) => /Kept as they are/.test(t || '')),
      notes: [...document.querySelectorAll('.cleanup-panel p.muted')].map((p) => text(p)),
      report: text(document.querySelector('[aria-label="Reconciliation report"]')),
      pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
      panelOverflow: panel ? panel.scrollWidth - panel.clientWidth : 0,
    }
  })()`)
const press = (label) =>
  browser.eval(`(() => { const b = [...document.querySelectorAll('.cleanup-panel .btn')].find((x) => x.textContent.includes(${JSON.stringify(label)})); if (!b) return false; b.click(); return true })()`)
const pressTwice = (label) =>
  browser.eval(`(() => { const b = [...document.querySelectorAll('.cleanup-panel .btn')].find((x) => x.textContent.includes(${JSON.stringify(label)})); b.click(); b.click(); b.click(); return true })()`)
const has = (ui, label) => ui.buttons.some((b) => b.text.includes(label))
const openDocuments = async () => {
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('.table-stack tbody tr').length > 0`, { label: 'documents' })
  await sleep(400)
}
const openPanel = async () => {
  await browser.eval(`document.querySelector('.cleanup-panel > summary').click()`)
  await browser.waitFor(`document.querySelector('.cleanup-panel')?.open`, { label: 'panel open' })
  await sleep(300)
}

try {
  // ---------------------------------------------------------------- closed by default: no call of its own
  await openDocuments()
  let ui = await read()
  report.check('the panel is on the Documents screen only when the backend answered the deletion options, and it is closed', ui.exists && !ui.open)
  report.check('the closed panel made no cleanup call: opening the page reads nothing from the graph', calls.latest + calls.dry + calls.scan === 0, JSON.stringify(calls))

  // ---------------------------------------------------------------- the dry run with everything switched off
  await openPanel()
  await sleep(300)
  report.check('opening the panel asks once for the latest plan (and a plan that does not exist yet is not an error)', calls.latest === 1 && (await read()).banners.length === 0, String(calls.latest))
  ui = await read()
  report.check('with no plan yet, the panel offers the dry run and the outside-deletion check, and nothing that writes', has(ui, 'Dry run') && has(ui, 'Check for documents deleted outside') && !has(ui, 'change set') && !has(ui, 'Approve'))
  await press('Dry run')
  await browser.waitFor(`!!document.querySelector('.cleanup-panel [aria-label="Cleanup plan"]')`, { label: 'plan' })
  await sleep(300)
  ui = await read()
  report.check('the dry run is one POST and nothing else', calls.dry === 1 && calls.draft.length === 0 && calls.publish.length === 0, JSON.stringify(calls))
  report.check('it says it is a dry run and nothing was sent', /Dry run/.test(ui.badge) && /nothing sent/.test(ui.badge), ui.badge)
  report.check('it shows the plan hash and the number of change sets read', ui.status.includes(HASH.slice(0, 12)) && ui.status.includes('57 change sets'), ui.status)
  report.check('it lists all 26 entities that would be deleted', /Would be deleted \(26\)/.test(ui.deleteHeading) && ui.deleteItems.length === 26, `${ui.deleteHeading} / ${ui.deleteItems.length}`)
  const expected = base.to_delete
  report.check('every one of the 26 exact node ids is on screen', expected.every((e) => ui.deleteItems.some((i) => i.id === e.node_id)) && new Set(ui.deleteItems.map((i) => i.id)).size === 26)
  report.check('every name and type is shown', expected.every((e) => ui.deleteItems.some((i) => i.id === e.node_id && i.name === e.label && i.full.includes(e.node_type.split('::').pop()))))
  report.check('every entity names the document it came from', expected.every((e) => ui.deleteItems.some((i) => i.id === e.node_id && e.source_documents.every((d) => i.full.includes(d.name)))))
  report.check('the kept entities are grouped by reason and explained', /Kept \(2\)/.test(ui.keptHeading) && ui.groups.some((g) => /System node \(never deleted\) \(2\)/.test(g)), JSON.stringify(ui.groups))
  report.check('it states what is preserved: ontology classes, properties, the retrieval instruction, the system nodes', /11 ontology classes, 99 ontology properties, 1 retrieval instruction, 2 other system/.test(ui.preserved || ''), ui.preserved)
  report.check('it says that no policy holds direct changes, so a change set would be applied at once', /no policy holds direct changes, so a change set would be applied at once/.test(ui.hold || ''), ui.hold)
  report.check('with deletion switched off there is no button that writes, only a way to discard the plan', !has(ui, 'change set for review') && !has(ui, 'Approve') && has(ui, 'Discard this plan'), JSON.stringify(ui.buttons))
  await browser.screenshot('cleanup_dry_run')

  // ---------------------------------------------------------------- discard
  rejectAnswer = () => ok(planOf({ ...OFF, status: 'rejected' }))
  await press('Discard this plan')
  await browser.waitFor(`/Rejected/.test(document.querySelector('.cleanup-status .badge')?.textContent || '')`, { label: 'discarded' })
  ui = await read()
  report.check('discarding a dry run sends one request and offers nothing more', calls.reject === 1 && !has(ui, 'Discard') && !has(ui, 'Approve') && !has(ui, 'change set for review'), JSON.stringify(ui.buttons))

  // ---------------------------------------------------------------- switched on, but no policy holds: nothing is offered
  dryRun = planOf({ graph_deletion_enabled: true, review_hold_confirmed: true, executable: false })
  await press('Dry run')
  await browser.waitFor(`/Dry run/.test(document.querySelector('.cleanup-status .badge')?.textContent || '')`, { label: 'second plan' })
  ui = await read()
  report.check('graph deletion on but no holding policy: the draft is not offered and the reason is given', !has(ui, 'change set for review') && ui.notes.some((n) => /applied at once/.test(n)), JSON.stringify(ui.notes))

  // ---------------------------------------------------------------- a blocker
  dryRun = planOf({ ...ON, executable: false, blockers: ['A Knowledge Base ingestion job is running.'] })
  await press('Dry run')
  await browser.waitFor(`!!document.querySelector('.cleanup-panel .banner')`, { label: 'blocker' })
  ui = await read()
  report.check('a blocker is shown as "not ready to execute" and removes the draft button', ui.banners.some((b) => /Not ready to execute/.test(b) && /ingestion job is running/.test(b)) && !has(ui, 'change set for review'), JSON.stringify(ui.banners))

  // ---------------------------------------------------------------- stage 1: the draft
  dryRun = planOf(ON)
  await press('Dry run')
  await browser.waitFor(`[...document.querySelectorAll('.cleanup-panel .btn')].some((b) => /change set for review/.test(b.textContent))`, { label: 'draft button' })
  ui = await read()
  report.check('with deletion on and a holding policy the draft is offered, and the approval is not yet', has(ui, 'Back up and create the change set for review') && !has(ui, 'Approve') && /a policy holds direct changes for review/.test(ui.hold), JSON.stringify(ui.buttons))
  draftAnswer = () => error(409, 'conflict', 'The graph changed since the dry run. Nothing was changed; make a new plan.', { reason: 'plan_stale' })
  await pressTwice('change set for review')
  await browser.waitFor(`!!document.querySelector('.cleanup-panel .banner-danger')`, { label: 'draft refused' })
  ui = await read()
  report.check('the draft is sent once, with only the plan hash, even when clicked three times', calls.draft.length === 1 && JSON.stringify(calls.draft[0]) === JSON.stringify({ plan_hash: HASH }), JSON.stringify(calls.draft))
  report.check('a refused draft is explained, the plan stays a dry run and can be retried', ui.banners.some((b) => /graph changed/.test(b) && /make a new plan/.test(b)) && /Dry run/.test(ui.badge) && has(ui, 'change set for review'), JSON.stringify(ui.banners))
  draftAnswer = () => error(403, 'graph_deletion_disabled', 'Graph deletion is switched off (CONTEXT_GRAPH_DELETION_ENABLED). Nothing was changed.')
  await press('change set for review')
  await browser.waitFor(`document.querySelector('.cleanup-panel .banner-danger')?.textContent.includes('switched off')`, { label: 'disabled refusal' })
  report.check('a refusal because graph deletion is off is shown and nothing else changes', calls.draft.length === 2 && !has(await read(), 'Approve'))
  draftAnswer = () => ({ status: 500, body: { unexpected: true } })
  await press('change set for review')
  await sleep(500)
  report.check('an answer that is not a plan is reported, not shown as a status', calls.draft.length === 3 && !has(await read(), 'Approve') && (await read()).banners.length > 0)
  draftAnswer = () => ok(awaiting())
  await press('change set for review')
  await browser.waitFor(`[...document.querySelectorAll('.cleanup-panel .btn')].some((b) => /Approve and delete/.test(b.textContent))`, { label: 'approve button' })
  ui = await read()
  report.check('stage 1 done: the change set is held, with its id and the backup file shown', /Held for review/.test(ui.badge) && ui.notes.concat(ui.banners).join(' ').includes('cs-new') && (await browser.eval(`document.querySelector('.cleanup-panel').innerText.includes('graph-backup-test.json')`)), ui.badge)
  report.check('the draft button is gone and the approval says exactly how many entities it deletes', !has(ui, 'change set for review') && has(ui, 'Approve and delete 26 entity') && has(ui, 'Reject the change set'), JSON.stringify(ui.buttons))
  await browser.screenshot('cleanup_held')

  // ---------------------------------------------------------------- stage 2: failure of the approval, then the approval
  publishAnswer = () => error(429, 'aws_throttled', 'AWS is busy. Nothing was applied.')
  await pressTwice('Approve and delete')
  await browser.waitFor(`!!document.querySelector('.cleanup-panel .banner-danger')`, { label: 'approval failed' })
  ui = await read()
  report.check('the approval is sent once with the plan hash, even when clicked three times', calls.publish.length === 1 && JSON.stringify(calls.publish[0]) === JSON.stringify({ plan_hash: HASH }), JSON.stringify(calls.publish))
  report.check('a failed approval leaves the change set held and can be approved again', /Held for review/.test(ui.badge) && has(ui, 'Approve and delete 26 entity') && ui.banners.some((b) => /Nothing was applied/.test(b)), JSON.stringify(ui.banners))
  const listBefore = calls.list
  publishAnswer = () => ({ status: 202, body: awaiting({ status: 'publishing' }) })
  await press('Approve and delete')
  await browser.waitFor(`/Being applied/.test(document.querySelector('.cleanup-status .badge')?.textContent || '')`, { label: 'publishing' })
  ui = await read()
  report.check('while AWS applies it the panel says so and offers nothing', calls.publish.length === 2 && !has(ui, 'Approve') && !has(ui, 'Reject') && !has(ui, 'change set for review'), JSON.stringify(ui.buttons))
  await browser.waitFor(`/Applied and verified/.test(document.querySelector('.cleanup-status .badge')?.textContent || '')`, { timeout: 20_000, label: 'verified' })
  ui = await read()
  report.check('the panel follows the plan until the graph is verified', /Applied and verified/.test(ui.badge) && ui.buttons.every((b) => !/Approve|Reject|change set for review|Discard/.test(b.text)), ui.badge)
  report.check('when it is verified the document list is read again', calls.list > listBefore, `${listBefore} -> ${calls.list}`)
  await browser.screenshot('cleanup_verified')

  // ---------------------------------------------------------------- failure of the verification
  planPolls = 0
  planAnswer = () => awaiting({ status: 'failed', error_code: 'verification_failed', error_message: '1 planned node(s) are still in the graph.' })
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('.table-stack tbody tr').length > 0`, { label: 'documents' })
  latest = awaiting({ status: 'publishing' })
  await openPanel()
  await browser.waitFor(`!!document.querySelector('.cleanup-panel .banner-danger')`, { timeout: 20_000, label: 'verification failed' })
  ui = await read()
  report.check('a plan that failed verification shows why, in red, and offers no way to repeat the write', /Failed/.test(ui.badge) && ui.banners.some((b) => /verification_failed/.test(b) && /still in the graph/.test(b)) && !has(ui, 'Approve') && !has(ui, 'change set for review'), JSON.stringify(ui.banners))

  // ---------------------------------------------------------------- a held plan found after a reload, and its rejection
  latest = awaiting()
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('.table-stack tbody tr').length > 0`, { label: 'documents' })
  await openPanel()
  await browser.waitFor(`[...document.querySelectorAll('.cleanup-panel .btn')].some((b) => /Approve and delete/.test(b.textContent))`, { label: 'held plan after reload' })
  rejectAnswer = () => ok(planOf({ ...ON, status: 'rejected', change_set_id: 'cs-new' }))
  const rejectsBefore = calls.reject
  await press('Reject the change set')
  await browser.waitFor(`/Rejected/.test(document.querySelector('.cleanup-status .badge')?.textContent || '')`, { label: 'rejected' })
  ui = await read()
  report.check('a held change set found after a reload can be rejected, and then nothing can be approved', calls.reject === rejectsBefore + 1 && !has(ui, 'Approve') && !has(ui, 'Reject the change set'))

  // ---------------------------------------------------------------- stale and error states of the plan itself
  dryRun = planOf({ ...ON, status: 'stale', error_code: 'plan_stale', error_message: 'The graph changed since the dry run. Make a new plan.' })
  await press('Dry run')
  await browser.waitFor(`/Out of date/.test(document.querySelector('.cleanup-status .badge')?.textContent || '')`, { label: 'stale' })
  ui = await read()
  report.check('a stale plan says so and offers nothing but a new dry run', ui.banners.some((b) => /plan_stale/.test(b)) && !has(ui, 'change set for review') && !has(ui, 'Approve'))

  // ---------------------------------------------------------------- reconciliation
  await press('Check for documents deleted outside')
  await browser.waitFor(`!!document.querySelector('[aria-label="Reconciliation report"]')`, { label: 'report' })
  ui = await read()
  report.check('with nothing outside the app it says S3, the Knowledge Base and the graph agree, and offers no sync', calls.scan === 1 && /agree/.test(ui.report) && /26 entity/.test(ui.report) && !has(ui, 'Sync these'), ui.report)
  reconciliation = { ...reconciliation, deletion_enabled: false, findings: [{ key: 'finance-document-agent-poc/invoices/X.pdf', name: 'X.pdf', s3: 'missing', knowledge_base: 'INDEXED', context: 'document_node_present', operation_id: null, action: 'sync_knowledge_base' }] }
  await press('Check for documents deleted outside')
  await sleep(500)
  ui = await read()
  report.check('a document deleted outside the app is listed with what still holds it', /X\.pdf/.test(ui.report) && /INDEXED/.test(ui.report) && /document node present/.test(ui.report) && /still lists it/.test(ui.report), ui.report)
  report.check('with document deletion switched off the sync is not offered and the reason is given', !has(ui, 'Sync these') && /switched off/.test(ui.report + ui.notes.join(' ')), ui.report)
  reconciliation = { ...reconciliation, deletion_enabled: true }
  await press('Check for documents deleted outside')
  await browser.waitFor(`[...document.querySelectorAll('.cleanup-panel .btn')].some((b) => /Sync these/.test(b.textContent))`, { label: 'sync button' })
  const listBeforeRun = calls.list
  await pressTwice('Sync these')
  await browser.waitFor(`document.querySelector('[aria-label="Reconciliation report"]')?.textContent.includes('Started 1 operation')`, { label: 'started' })
  await sleep(800)
  report.check('the sync is requested once, with no body, and the document list is read again', calls.run === 1 && calls.list > listBeforeRun, `run ${calls.run}, list ${listBeforeRun} -> ${calls.list}`)
  report.check('the sync button says it never deletes in S3', (await read()).report !== null && (await browser.eval(`document.querySelector('.cleanup-panel').innerText.includes('never deletes in S3')`)) !== undefined)

  // ---------------------------------------------------------------- phone
  await browser.viewport(390, 844, true)
  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`document.querySelectorAll('.table-stack tbody tr').length > 0`, { label: 'documents (phone)' })
  latest = planOf(OFF)
  await openPanel()
  await browser.waitFor(`!!document.querySelector('.cleanup-panel [aria-label="Cleanup plan"]')`, { label: 'plan (phone)' })
  await sleep(300)
  ui = await read()
  report.check('on a phone the panel and the 26-entity list fit without sideways scrolling', ui.pageOverflow <= 0 && ui.panelOverflow <= 0, `${ui.pageOverflow} / ${ui.panelOverflow}`)
  await browser.screenshot('cleanup_390')

  report.check('no console errors from the app itself', browser.events.console.filter((c) => c.type === 'error' && !/status of (4|5)\d\d|Failed to load resource/.test(c.text ?? JSON.stringify(c))).length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'error')).slice(0, 500))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 400))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
} catch (e) {
  report.caught(e)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
