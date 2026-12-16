// What the screen shows for GET /api/documents/{id}/ingestion-status, and when to ask again.
// Pure functions (no React, no timers), so they can be unit tested.
//
// The backend reports two things: the Knowledge Base step (`ingestion_status`) and, once the document is indexed,
// the AWS Context step (`context_status`: PROCESSING, COMPLETED or FAILED). They are shown separately.

export const CONTEXT_PROCESSING_TEXT = 'Document indexed. Updating knowledge graph...'
export const CONTEXT_COMPLETED_TEXT = 'Knowledge graph updated successfully.'
export const CONTEXT_WAITING_TEXT = 'Starts once the Knowledge Base has indexed the document.'
export const CONTEXT_EXTRACTING_TEXT = 'The document is in the graph. Extracting entities and relationships...'

const INGESTION_LABELS = {
  UPLOADED: { label: 'Not ingested', tone: 'muted' },
  INGESTION_IN_PROGRESS: { label: 'In progress', tone: 'info' },
  INGESTION_COMPLETED: { label: 'Indexed', tone: 'success' },
  FAILED: { label: 'Failed', tone: 'danger' },
}

const CONTEXT_LABELS = {
  PROCESSING: { label: 'Processing', tone: 'info' },
  EXTRACTING: { label: 'Extracting', tone: 'info' },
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
  else if (state === 'EXTRACTING') message = text(data.message) || CONTEXT_EXTRACTING_TEXT
  else if (state === 'COMPLETED') message = completedText(data)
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

// ------------------------------------------------------------------ one stage for the whole path
// The backend reports the Knowledge Base step and the AWS Context step separately. The person also wants one answer to "where is my
// document": these seven stages. A stage is only ever reached because AWS reported it; "Completed" needs the Context extraction check.
export const STAGES = [
  { id: 'uploaded', label: 'Uploaded' },
  { id: 'waiting_kb', label: 'Waiting for Knowledge Base sync' },
  { id: 'kb_processing', label: 'Knowledge Base processing' },
  { id: 'waiting_context', label: 'Waiting for Context ingestion' },
  { id: 'extracting', label: 'Extracting entities and relationships' },
  { id: 'completed', label: 'Completed' },
]
export const FAILED_STAGE = { id: 'failed', label: 'Failed' }
const STAGE_TONES = { uploaded: 'muted', waiting_kb: 'info', kb_processing: 'info', waiting_context: 'info', extracting: 'info', completed: 'success', failed: 'danger' }
const indexOfStage = (id) => STAGES.findIndex((stage) => stage.id === id)

const hasCounts = (data) => typeof data.entities_extracted === 'number'
const nothingExtracted = (data) => hasCounts(data) && data.entities_extracted === 0 && !data.relationships_extracted

function completedText(data) {
  if (!hasCounts(data)) return CONTEXT_COMPLETED_TEXT
  if (nothingExtracted(data)) return text(data.message) || 'AWS Context extracted no entities or relationships from this document.'
  const entities = data.entities_extracted
  const relationships = data.relationships_extracted ?? 0
  return `Knowledge graph updated: ${entities} connected ${entities === 1 ? 'entity' : 'entities'} and ${relationships} ${relationships === 1 ? 'relationship' : 'relationships'} extracted.`
}

/** The stage id for an answer of GET /api/documents/{id}/ingestion-status. */
export function stageId(data) {
  if (data.status === 'FAILED' || data.ingestion_status === 'FAILED' || data.context_status === 'FAILED') return 'failed'
  if (data.context_status === 'COMPLETED' || data.status === 'GRAPH_UPDATED') return 'completed'
  if (data.context_status === 'EXTRACTING' || data.status === 'CONTEXT_EXTRACTING') return 'extracting'
  if (data.context_status === 'PROCESSING' || data.status === 'CONTEXT_PROCESSING' || data.ingestion_status === 'INGESTION_COMPLETED' || data.status === 'INGESTION_COMPLETED') return 'waiting_context'
  const knowledgeBase = data.ingestion_status || data.status
  if (knowledgeBase === 'INGESTION_IN_PROGRESS') return data.ingestion_job_status === 'STARTING' ? 'waiting_kb' : 'kb_processing'
  if (data.reason === 'ingestion_busy') return 'waiting_kb'
  return 'uploaded'
}

/** Where the failure happened, as an index into STAGES: the AWS Context step, or the Knowledge Base. */
const failedAt = (data) => (data.context_status === 'FAILED' ? indexOfStage('waiting_context') : indexOfStage('kb_processing'))

/** { id, label, tone, index, failedAt, detail }: the one stage to show for a document. */
export function processingStage(data) {
  const id = stageId(data)
  if (id === 'failed') return { ...FAILED_STAGE, tone: STAGE_TONES.failed, index: -1, failedAt: failedAt(data), detail: text(data.error_message) || text(data.message) }
  const stage = STAGES[indexOfStage(id)]
  const tone = id === 'completed' && nothingExtracted(data) ? 'warning' : STAGE_TONES[id]
  return { ...stage, tone, index: indexOfStage(id), failedAt: null, detail: id === 'completed' ? completedText(data) : text(data.message) }
}

/** Every stage with its state, for the progress list: done, current, pending or failed. */
export function stageSteps(data) {
  const stage = processingStage(data)
  const stateOf = (index) => {
    if (stage.id === 'failed') return index < stage.failedAt ? 'done' : index === stage.failedAt ? 'failed' : 'pending'
    if (stage.id === 'completed') return 'done'
    return index < stage.index ? 'done' : index === stage.index ? 'current' : 'pending'
  }
  return STAGES.map((entry, index) => ({ ...entry, state: stateOf(index) }))
}
