// What the screen shows for GET /api/documents/{id}/ingestion-status, and when to ask again.
// Pure functions (no React, no timers), so they can be unit tested.
//
// The backend reports two things: the Knowledge Base step (`ingestion_status`) and, once the document is indexed,
// the AWS Context step (`context_status`: PROCESSING, COMPLETED or FAILED). They are shown separately.

export const CONTEXT_PROCESSING_TEXT = 'Document indexed. Updating knowledge graph...'
export const CONTEXT_COMPLETED_TEXT = 'Knowledge graph updated successfully.'
export const CONTEXT_WAITING_TEXT = 'Starts once the Knowledge Base has indexed the document.'

const INGESTION_LABELS = {
  UPLOADED: { label: 'Not ingested', tone: 'muted' },
  INGESTION_IN_PROGRESS: { label: 'In progress', tone: 'info' },
  INGESTION_COMPLETED: { label: 'Indexed', tone: 'success' },
  FAILED: { label: 'Failed', tone: 'danger' },
}

const CONTEXT_LABELS = {
  PROCESSING: { label: 'Processing', tone: 'info' },
  COMPLETED: { label: 'Completed', tone: 'success' },
  FAILED: { label: 'Failed', tone: 'danger' },
}

// Longest delay setTimeout accepts.
const MAX_TIMER_MS = 2_147_483_647

const text = (value) => (typeof value === 'string' && value.trim() ? value.trim() : null)

/** Whether an answer has the fields this screen needs. Anything else is reported, never guessed at. */
export function isStatusResponse(data) {
  return Boolean(data) && typeof data === 'object' && typeof data.status === 'string'
}

/** The error shown when the backend answers 200 with something that is not a status. */
export const unexpectedResponseError = () => ({
  status: null,
  code: 'unexpected_response',
  message: 'The backend answered, but not with a processing status this screen understands.',
  details: {},
})

/** The Knowledge Base step. Falls back to the overall status for answers without `ingestion_status`. */
export function ingestionRow(data) {
  const key = data.ingestion_status || data.status
  const known = INGESTION_LABELS[key] || { label: key, tone: 'muted' }
  let message
  if (key === 'FAILED') {
    message = text(data.error_message) || text(data.message) || 'The ingestion failed.'
  } else if (key === 'INGESTION_COMPLETED') {
    message = 'The Knowledge Base has indexed this document.'
  } else {
    message = text(data.message) || ''
  }
  return { ...known, message }
}

/** The AWS Context step: null context_status means the document is not indexed yet. */
export function contextRow(data) {
  const state = data.context_status ?? null
  if (state === null) return { state, label: 'Not started', tone: 'muted', message: CONTEXT_WAITING_TEXT }
  const known = CONTEXT_LABELS[state] || { label: state, tone: 'muted' }
  let message
  if (state === 'PROCESSING') message = CONTEXT_PROCESSING_TEXT
  else if (state === 'COMPLETED') message = CONTEXT_COMPLETED_TEXT
  else if (state === 'FAILED') message = text(data.error_message) || text(data.message) || 'AWS Context could not be updated.'
  else message = text(data.message) || ''
  return { state, ...known, message }
}

/** True when polling has nothing more to wait for. */
export function isFinal(data) {
  if (data.context_status === 'COMPLETED' || data.context_status === 'FAILED') return true
  if (data.status === 'FAILED' || data.ingestion_status === 'FAILED') return true
  return false
}

/**
 * Milliseconds until the next request, or null to stop. The delay is the one the backend asks for
 * (`poll_after_seconds`); a missing, null or non-positive value means "nothing to wait for".
 */
export function nextPollDelay(data) {
  if (isFinal(data)) return null
  const seconds = data.poll_after_seconds
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds <= 0) return null
  return Math.min(Math.round(seconds * 1000), MAX_TIMER_MS)
}

/** Whether the person can ask again by hand: the context check failed, but the node may still appear. */
export const canCheckAgain = (data) => data.context_status === 'FAILED'

/** A short identity of the visible state, to notice that it changed between two answers. */
export const statusKey = (data) => `${data.status}|${data.ingestion_status ?? ''}|${data.context_status ?? ''}|${data.error_code ?? ''}`

export const hasChanged = (previous, next) => Boolean(previous) && statusKey(previous) !== statusKey(next)

/** The knowledge graph just gained this document, so graph-based screens are out of date. */
export const graphJustUpdated = (previous, next) => Boolean(previous) && previous.context_status !== 'COMPLETED' && next.context_status === 'COMPLETED'
