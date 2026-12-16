import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  STATUS_LABELS,
  canConfirmDeletion,
  documentIsGone,
  isFinal,
  isOperation,
  nextPollDelay,
  retryLabel,
  statusLabel,
  statusTone,
  stepRows,
} from '../src/lib/deletion.js'

const operation = (changes = {}) => ({
  operation_id: 'abcdef0123456789',
  status: 'pending',
  s3: { status: 'pending' },
  knowledge_base: { status: 'not_started' },
  context: { status: 'not_started' },
  can_retry: false,
  retry_step: null,
  ...changes,
})

test('the nine overall statuses have the wording of the specification', () => {
  assert.deepEqual(Object.values(STATUS_LABELS), [
    'Pending',
    'Deleting from S3',
    'S3 deleted',
    'Knowledge Base syncing',
    'Knowledge Base updated',
    'Context updating',
    'Completed',
    'Partially completed',
    'Failed',
  ])
  assert.equal(statusLabel('something_new'), 'something_new')
})

test('only the three final statuses stop the polling, and only completed is green', () => {
  for (const status of ['completed', 'partially_completed', 'failed']) assert.equal(isFinal(status), true)
  for (const status of ['pending', 'deleting_from_s3', 's3_deleted', 'knowledge_base_syncing', 'knowledge_base_updated', 'context_updating']) {
    assert.equal(isFinal(status), false)
    assert.equal(nextPollDelay(operation({ status })), 2000)
  }
  assert.equal(nextPollDelay(operation({ status: 'partially_completed' })), null)
  assert.equal(statusTone('completed'), 'success')
  assert.equal(statusTone('partially_completed'), 'warning')
  assert.equal(statusTone('failed'), 'danger')
  assert.equal(statusTone('context_updating'), 'info')
})

test('the delete button needs the exact file name: same case, same spaces, nothing missing', () => {
  const name = 'INV-001_supplier_invoice.pdf'
  assert.equal(canConfirmDeletion(name, name), true)
  for (const typed of ['', 'inv-001_supplier_invoice.pdf', `${name} `, ` ${name}`, 'INV-001', 'INV-001_supplier_invoice.PDF', null, undefined, 42]) {
    assert.equal(canConfirmDeletion(typed, name), false, String(typed))
  }
  assert.equal(canConfirmDeletion('', ''), false) // an unnamed document can never be confirmed
})

test('each step is shown with its own state, and a node that stays is "pending reconciliation", not success', () => {
  const rows = stepRows(operation({ s3: { status: 'deleted' }, knowledge_base: { status: 'verified' }, context: { status: 'pending_reconciliation' } }))
  assert.deepEqual(
    rows.map((row) => [row.id, row.tone]),
    [['s3', 'success'], ['knowledge_base', 'success'], ['context', 'warning']],
  )
  assert.match(rows[2].text, /Pending reconciliation/)
  const failed = stepRows(operation({ s3: { status: 'deleted' }, knowledge_base: { status: 'failed' } }))
  assert.equal(failed[1].tone, 'danger')
  assert.equal(failed[2].text, 'Not started')
  assert.equal(stepRows(null).length, 3) // never throws on a missing operation
})

test('a retry is offered only for a Knowledge Base or Context step, and never for S3', () => {
  assert.equal(retryLabel(operation({ can_retry: true, retry_step: 'knowledge_base' })), 'Retry Knowledge Base sync')
  assert.equal(retryLabel(operation({ can_retry: true, retry_step: 'context' })), 'Check the AWS Context graph again')
  assert.equal(retryLabel(operation({ can_retry: false, retry_step: 'knowledge_base' })), null)
  assert.equal(retryLabel(operation({ can_retry: true, retry_step: 's3' })), null)
  assert.equal(retryLabel(operation({ can_retry: true, retry_step: null })), null)
  assert.equal(retryLabel(null), null)
})

test('the document list is read again only once S3 has really lost the object', () => {
  assert.equal(documentIsGone(operation({ s3: { status: 'deleted' } })), true)
  for (const status of ['pending', 'deleting', 'failed']) assert.equal(documentIsGone(operation({ s3: { status } })), false)
})

test('a response that is not a deletion status is never drawn as one', () => {
  assert.equal(isOperation(operation()), true)
  for (const value of [null, undefined, {}, { operation_id: 'x' }, { ...operation(), s3: null }, 'completed', [], { ...operation(), status: 7 }]) {
    assert.equal(isOperation(value), false)
  }
})
