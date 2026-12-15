import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  CONTEXT_COMPLETED_TEXT,
  CONTEXT_PROCESSING_TEXT,
  canCheckAgain,
  contextRow,
  graphJustUpdated,
  hasChanged,
  ingestionRow,
  isFinal,
  isStatusResponse,
  nextPollDelay,
  statusKey,
} from '../src/lib/ingestionStatus.js'

// Test-only answers in the shape of GET /api/documents/{id}/ingestion-status. The application never contains such data.
const answer = (fields) => ({ status: 'UPLOADED', ingestion_status: 'UPLOADED', context_status: null, error_code: null, error_message: null, message: 'm', poll_after_seconds: null, ...fields })
const processing = answer({ status: 'CONTEXT_PROCESSING', ingestion_status: 'INGESTION_COMPLETED', context_status: 'PROCESSING', reason: 'waiting_for_context', poll_after_seconds: 10 })
const completed = answer({ status: 'GRAPH_UPDATED', ingestion_status: 'INGESTION_COMPLETED', context_status: 'COMPLETED' })
const failed = answer({ status: 'FAILED', ingestion_status: 'INGESTION_COMPLETED', context_status: 'FAILED', error_code: 'context_not_updated', error_message: 'The node did not appear within 10 minutes.', message: 'The node did not appear within 10 minutes.' })

test('PROCESSING shows the required sentence and the Knowledge Base step as indexed', () => {
  assert.equal(contextRow(processing).message, 'Document indexed. Updating knowledge graph...')
  assert.equal(CONTEXT_PROCESSING_TEXT, 'Document indexed. Updating knowledge graph...')
  assert.equal(contextRow(processing).tone, 'info')
  assert.equal(ingestionRow(processing).label, 'Indexed')
  assert.equal(ingestionRow(processing).tone, 'success')
})

test('COMPLETED shows the required sentence', () => {
  assert.equal(contextRow(completed).message, 'Knowledge graph updated successfully.')
  assert.equal(CONTEXT_COMPLETED_TEXT, 'Knowledge graph updated successfully.')
  assert.equal(contextRow(completed).tone, 'success')
})

test('FAILED shows the backend error message, not a canned one', () => {
  const row = contextRow(failed)
  assert.equal(row.message, 'The node did not appear within 10 minutes.')
  assert.equal(row.tone, 'danger')
  assert.equal(contextRow({ ...failed, error_message: 'Another message from AWS.' }).message, 'Another message from AWS.')
})

test('FAILED falls back to message, then to a generic sentence, when error_message is missing', () => {
  assert.equal(contextRow({ ...failed, error_message: null, message: 'From message.' }).message, 'From message.')
  assert.equal(contextRow({ ...failed, error_message: '  ', message: '' }).message, 'AWS Context could not be updated.')
})

test('before indexing the Context step is "Not started" and has no status of its own', () => {
  const row = contextRow(answer({}))
  assert.equal(row.state, null)
  assert.equal(row.label, 'Not started')
  assert.equal(ingestionRow(answer({})).label, 'Not ingested')
})

test('the ingestion step is separate from the context step', () => {
  const both = answer({ status: 'FAILED', ingestion_status: 'INGESTION_COMPLETED', context_status: 'FAILED', error_message: 'ctx' })
  assert.equal(ingestionRow(both).label, 'Indexed')
  assert.equal(contextRow(both).label, 'Failed')
})

test('a failed ingestion shows its own error message', () => {
  const bad = answer({ status: 'FAILED', ingestion_status: 'FAILED', error_code: 'document_failed', error_message: 'The Knowledge Base could not index this document.' })
  assert.equal(ingestionRow(bad).message, 'The Knowledge Base could not index this document.')
  assert.equal(ingestionRow(bad).tone, 'danger')
  assert.equal(contextRow(bad).label, 'Not started')
})

test('an answer from an older backend (no ingestion_status) still shows the Knowledge Base step', () => {
  const old = { status: 'INGESTION_IN_PROGRESS', message: 'The Knowledge Base is ingesting the documents.', poll_after_seconds: 10 }
  assert.equal(ingestionRow(old).label, 'In progress')
  assert.equal(contextRow(old).label, 'Not started')
})

test('the next request waits exactly what the backend asks for', () => {
  assert.equal(nextPollDelay(processing), 10_000)
  assert.equal(nextPollDelay({ ...processing, poll_after_seconds: 30 }), 30_000)
  assert.equal(nextPollDelay({ ...processing, poll_after_seconds: 2.5 }), 2500)
  assert.equal(nextPollDelay(answer({ status: 'INGESTION_IN_PROGRESS', ingestion_status: 'INGESTION_IN_PROGRESS', poll_after_seconds: 7 })), 7000)
})

test('polling stops when the context is COMPLETED or FAILED, whatever poll_after_seconds says', () => {
  assert.equal(nextPollDelay({ ...completed, poll_after_seconds: 10 }), null)
  assert.equal(nextPollDelay({ ...failed, poll_after_seconds: 10 }), null)
  assert.equal(isFinal(completed), true)
  assert.equal(isFinal(failed), true)
  assert.equal(isFinal(processing), false)
})

test('polling stops when the ingestion failed, or when the backend gives no delay', () => {
  assert.equal(nextPollDelay(answer({ status: 'FAILED', ingestion_status: 'FAILED', poll_after_seconds: 10 })), null)
  assert.equal(nextPollDelay(answer({ poll_after_seconds: null })), null)
  assert.equal(nextPollDelay({ status: 'UPLOADED' }), null)
})

test('a bad delay never causes a tight loop', () => {
  for (const bad of [0, -5, NaN, Infinity, '10', undefined]) assert.equal(nextPollDelay({ ...processing, poll_after_seconds: bad }), null, String(bad))
})

test('a very large delay is limited to what a timer accepts', () => {
  assert.equal(nextPollDelay({ ...processing, poll_after_seconds: 1e12 }), 2_147_483_647)
})

test('"Check again" is offered only after a failed context check', () => {
  assert.equal(canCheckAgain(failed), true)
  assert.equal(canCheckAgain(processing), false)
  assert.equal(canCheckAgain(completed), false)
  assert.equal(canCheckAgain(answer({ status: 'FAILED', ingestion_status: 'FAILED' })), false)
})

test('a change between two answers is noticed, a repeat is not', () => {
  assert.equal(hasChanged(null, processing), false)
  assert.equal(hasChanged(processing, { ...processing }), false)
  assert.equal(hasChanged(processing, completed), true)
  assert.equal(hasChanged(processing, failed), true)
  assert.notEqual(statusKey(completed), statusKey(failed))
})

test('the graph counts as updated only when COMPLETED is reached after an earlier answer', () => {
  assert.equal(graphJustUpdated(processing, completed), true)
  assert.equal(graphJustUpdated(null, completed), false) // first answer: nothing changed while watching
  assert.equal(graphJustUpdated(completed, completed), false)
  assert.equal(graphJustUpdated(processing, failed), false)
})

test('only an object with a string status is accepted as an answer', () => {
  assert.equal(isStatusResponse(completed), true)
  for (const bad of [null, undefined, 'x', 5, [], {}, { status: 3 }]) assert.equal(isStatusResponse(bad), false, JSON.stringify(bad))
})
