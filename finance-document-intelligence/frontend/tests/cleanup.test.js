import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  canRunReconciliation,
  cleanupActions,
  cleanupIsRunning,
  cleanupLabel,
  cleanupTone,
  findingText,
  groupByReason,
  isPlan,
  reasonTitle,
} from '../src/lib/cleanup.js'

const plan = (changes = {}) => ({
  plan_id: 'p'.repeat(12),
  plan_hash: 'a'.repeat(64),
  status: 'dry_run',
  to_delete: [{ node_id: 'supplier:aaaaaaaaaaaaaaaa', reason_code: 'only_removed_documents' }],
  to_retain: [],
  blockers: [],
  graph_deletion_enabled: true,
  review_hold_confirmed: true,
  executable: true,
  ...changes,
})

test('a dry run that can be executed offers the draft and the discard, but not the approval', () => {
  const actions = cleanupActions(plan())
  assert.deepEqual([actions.draft, actions.publish, actions.reject], [true, false, true])
})

test('a held change set offers the approval and the rejection, not a second draft', () => {
  const actions = cleanupActions(plan({ status: 'awaiting_approval' }))
  assert.deepEqual([actions.draft, actions.publish, actions.reject], [false, true, true])
})

test('nothing is offered while graph deletion is off, and the reason is given', () => {
  const actions = cleanupActions(plan({ graph_deletion_enabled: false, executable: false }))
  assert.equal(actions.draft, false)
  assert.match(actions.why, /switched off/)
})

test('a blocker or an empty plan removes the draft and says why', () => {
  assert.match(cleanupActions(plan({ blockers: ['A Knowledge Base ingestion job is running.'], executable: false })).why, /ingestion job/)
  assert.match(cleanupActions(plan({ to_delete: [], executable: false })).why, /Nothing in the graph/)
})

test('a policy that does not hold direct changes removes the draft and says so', () => {
  const actions = cleanupActions(plan({ executable: false, review_hold: { held: false, reason: 'No associated ACTIVE policy holds DIRECT_MODIFICATION change sets, so a direct change set would be applied at once.', policies: [] } }))
  assert.equal(actions.draft, false)
  assert.match(actions.why, /applied at once/)
  assert.match(cleanupActions(plan({ executable: false, review_hold: null })).why, /could not be read/)
})

test('the review hold has to be confirmed before a draft is offered', () => {
  const actions = cleanupActions(plan({ review_hold_confirmed: false, executable: false, review_hold: { held: true, reason: '', policies: [] } }))
  assert.equal(actions.draft, false)
  assert.match(actions.why, /CONTEXT_REVIEW_HOLD_CONFIRMED/)
})

test('a finished, rejected or stale plan offers nothing', () => {
  for (const status of ['verified', 'rejected', 'stale', 'failed', 'publishing']) {
    const actions = cleanupActions(plan({ status }))
    assert.deepEqual([actions.draft, actions.publish, actions.reject], [false, false, false], status)
  }
  assert.deepEqual(cleanupActions(null), { draft: false, publish: false, reject: false, why: null })
})

test('only a plan the backend is working on is polled', () => {
  assert.equal(cleanupIsRunning(plan({ status: 'publishing' })), true)
  assert.equal(cleanupIsRunning(plan({ status: 'awaiting_approval' })), false)
  assert.equal(cleanupIsRunning(null), false)
})

test('labels and tones', () => {
  assert.equal(cleanupLabel('awaiting_approval'), 'Held for review')
  assert.equal(cleanupLabel('something_new'), 'something_new')
  assert.equal(cleanupTone('verified'), 'success')
  assert.equal(cleanupTone('failed'), 'danger')
  assert.equal(cleanupTone('stale'), 'warning')
})

test('isPlan rejects anything that is not a plan', () => {
  assert.equal(isPlan(plan()), true)
  for (const bad of [null, {}, { plan_id: 'x' }, { ...plan(), to_delete: null }, 'plan']) assert.equal(isPlan(bad), false)
})

test('retained entities are grouped by reason with a readable title', () => {
  const groups = groupByReason([
    { node_id: 'a', reason_code: 'shared_with_live_document' },
    { node_id: 'b', reason_code: 'protected_type' },
    { node_id: 'c', reason_code: 'shared_with_live_document' },
  ])
  assert.deepEqual(groups.map((g) => [g.code, g.items.length]), [['shared_with_live_document', 2], ['protected_type', 1]])
  assert.match(reasonTitle('protected_type'), /never deleted/)
})

test('the reconciliation button needs deletion switched on and something that is not already running', () => {
  const finding = (action) => ({ key: 'k', action })
  assert.equal(canRunReconciliation({ deletion_enabled: true, findings: [finding('sync_knowledge_base')] }), true)
  assert.equal(canRunReconciliation({ deletion_enabled: false, findings: [finding('sync_knowledge_base')] }), false)
  assert.equal(canRunReconciliation({ deletion_enabled: true, findings: [finding('in_progress')] }), false)
  assert.equal(canRunReconciliation({ deletion_enabled: true, findings: [] }), false)
  assert.equal(findingText(finding('check_context')), 'The graph still has its Document node')
})
