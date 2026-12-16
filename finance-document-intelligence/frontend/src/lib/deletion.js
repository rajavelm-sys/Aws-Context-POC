// Pure helpers for the document deletion screens. No React and no browser globals, so Node can test them.

export const STATUS_LABELS = {
  pending: 'Pending',
  deleting_from_s3: 'Deleting from S3',
  s3_deleted: 'S3 deleted',
  knowledge_base_syncing: 'Knowledge Base syncing',
  knowledge_base_updated: 'Knowledge Base updated',
  context_updating: 'Context updating',
  completed: 'Completed',
  partially_completed: 'Partially completed',
  failed: 'Failed',
}

const FINAL = new Set(['completed', 'partially_completed', 'failed'])

export const POLL_MS = 2000

/** True once the backend has nothing more to do for this operation (it may still be retried). */
export const isFinal = (status) => FINAL.has(status)

export const statusLabel = (status) => STATUS_LABELS[status] || status || '\u2014'

export function statusTone(status) {
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'partially_completed') return 'warning'
  return 'info'
}

/** The reader may delete only after typing the exact file name (case and spaces count). */
export function canConfirmDeletion(typed, name) {
  return typeof typed === 'string' && typeof name === 'string' && name !== '' && typed === name
}

/** A response is usable when it has the fields the screen reads. Anything else is shown as an error, never as a status. */
export function isOperation(value) {
  return Boolean(
    value &&
      typeof value === 'object' &&
      typeof value.operation_id === 'string' &&
      typeof value.status === 'string' &&
      value.s3 &&
      value.knowledge_base &&
      value.context,
  )
}

/** Milliseconds until the next poll, or null when the operation is final. */
export const nextPollDelay = (operation) => (isFinal(operation?.status) ? null : POLL_MS)

const S3_TEXT = {
  pending: ['Waiting', 'muted'],
  deleting: ['Deleting the object', 'info'],
  deleted: ['Deleted and confirmed', 'success'],
  failed: ['Not confirmed deleted', 'danger'],
}
const KB_TEXT = {
  not_started: ['Not started', 'muted'],
  syncing: ['Sync running', 'info'],
  verified: ['Document no longer indexed', 'success'],
  failed: ['Sync failed', 'danger'],
}
const CONTEXT_TEXT = {
  not_started: ['Not started', 'muted'],
  checking: ['Checking the graph', 'info'],
  verified: ['Document node gone from the graph', 'success'],
  pending_reconciliation: ['Pending reconciliation: node still in the graph', 'warning'],
  cleanup_pending: ['Document node gone; its exclusive entities are still stored (cleanup plan waits for approval)', 'warning'],
  failed: ['Could not be checked', 'danger'],
}

/** The three steps, in order, with a readable state and a tone for each. */
export function stepRows(operation) {
  const pick = (table, status) => table[status] || [status || '\u2014', 'muted']
  const [s3Text, s3Tone] = pick(S3_TEXT, operation?.s3?.status)
  const [kbText, kbTone] = pick(KB_TEXT, operation?.knowledge_base?.status)
  const [ctxText, ctxTone] = pick(CONTEXT_TEXT, operation?.context?.status)
  return [
    { id: 's3', label: 'Amazon S3', status: operation?.s3?.status, text: s3Text, tone: s3Tone },
    { id: 'knowledge_base', label: 'Bedrock Knowledge Base', status: operation?.knowledge_base?.status, text: kbText, tone: kbTone },
    { id: 'context', label: 'AWS Context graph', status: operation?.context?.status, text: ctxText, tone: ctxTone },
  ]
}

/** What the Retry button says, or null when no step can be retried. S3 is never offered. */
export function retryLabel(operation) {
  if (!operation?.can_retry) return null
  if (operation.retry_step === 'knowledge_base') return 'Retry Knowledge Base sync'
  if (operation.retry_step === 'context') return 'Check the AWS Context graph again'
  return null
}

/** True when the permanent copy of the document is gone from S3, so the document list must be read again. */
export const documentIsGone = (operation) => operation?.s3?.status === 'deleted'
