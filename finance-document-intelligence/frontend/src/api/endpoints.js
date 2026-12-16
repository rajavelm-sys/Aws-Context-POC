import { API_BASE_URL, TIMEOUTS, api } from './client.js'
import { createNdjsonParser } from '../lib/ndjson.js'

// One function per backend endpoint. Every screen goes through these, so the URLs, timeouts and
// caching rules live in one place.

// A GET that is already running is shared instead of started twice (React StrictMode runs effects
// twice in development, and the graph request takes about 25 seconds).
const inflight = new Map()

function getOnce(url, config = {}) {
  const key = `${url}?${JSON.stringify(config.params ?? null)}`
  const running = inflight.get(key)
  if (running) return running
  const request = api
    .get(url, config)
    .then((response) => response.data)
    .finally(() => inflight.delete(key))
  inflight.set(key, request)
  return request
}

/** GET /api/health. `fresh` skips the backend's 30 second cache of the AWS checks. */
export const getHealth = (fresh = false) => getOnce('/health', { params: fresh ? { refresh: true } : undefined })

export const getOverview = () => getOnce('/dashboard/overview')

export const getDocuments = () => getOnce('/documents')

/**
 * GET /api/documents/{id}/preview. The URL in the answer is a short-lived credential (it is a
 * presigned S3 link), so this request is never shared or cached. `received_at` lets the screen
 * work out when the link stops working without trusting the clock of the backend.
 */
export const getPreviewUrl = (documentId) =>
  api.get(`/documents/${encodeURIComponent(documentId)}/preview`).then((response) => ({ ...response.data, received_at: Date.now() }))

/**
 * GET /api/documents/{id}/ingestion-status: the Knowledge Base step and the AWS Context step of one document.
 * It reads live AWS state on every call, so nothing is cached: only a request that is still running is shared
 * (React StrictMode starts the first one twice in development). The caller waits `poll_after_seconds` between calls.
 */
export const getIngestionStatus = (documentId) =>
  getOnce(`/documents/${encodeURIComponent(documentId)}/ingestion-status`)

/** GET /api/graph. `fresh` makes the backend read AWS Context again instead of using its 2 minute cache. */
export const getGraph = (fresh = false) =>
  getOnce('/graph', { params: fresh ? { refresh: true } : undefined, timeout: TIMEOUTS.graph })


/** GET /api/documents/upload/options: the folders a document can go to, the accepted type and the size limit. */
export const getUploadOptions = () => getOnce('/documents/upload/options')

/**
 * POST /api/documents/upload. The body is the PDF itself; the folder and the file name are query parameters.
 * `onProgress` receives the browser's progress events ({ loaded, total }). The answer only comes after S3 has confirmed
 * the object, so the status it carries is UPLOADED: the document is stored, not yet ingested.
 */
export const uploadDocument = (file, category, { onProgress } = {}) =>
  api
    .post('/documents/upload', file, {
      params: { category, filename: file.name },
      headers: { 'Content-Type': 'application/pdf' },
      timeout: TIMEOUTS.upload,
      onUploadProgress: onProgress,
    })
    .then((response) => response.data)

/** POST /api/documents/{id}/ingest: start (or follow) the Knowledge Base ingestion of a stored document. */
export const startIngestion = (documentId) => api.post(`/documents/${encodeURIComponent(documentId)}/ingest`).then((response) => response.data)

/** GET /api/invoices: the invoice fields the backend extracted from the invoice documents. */
export const getInvoices = () => getOnce('/invoices')

// ---------------------------------------------------------------------------------------------------------------------
// Retrieval comparison: the same question goes to the Bedrock Knowledge Base and to AWS Context.
// ---------------------------------------------------------------------------------------------------------------------

/** GET /api/comparison/conversations: the saved conversations, newest first. */
export const getComparisonConversations = () => api.get('/comparison/conversations').then((response) => response.data)

/** GET /api/comparison/conversations/{id}: every turn with both result panels, as saved in the database. */
export const getComparisonConversation = (conversationId) =>
  api.get(`/comparison/conversations/${encodeURIComponent(conversationId)}`).then((response) => response.data)



/**
 * POST /api/comparison/ask/stream. The answer is newline-delimited JSON, read as it arrives, so each panel can show its
 * result the moment that pipeline is done. `onEvent` receives { event: 'turn' | 'result' | 'complete' | 'error', ... }.
 * Problems found before the stream starts (bad question, unknown conversation, rate limit) reject with the same error
 * shape as every other request. axios cannot read a response body while it is still arriving, so this uses fetch.
 */
export async function streamComparison(question, conversationId, { onEvent, signal } = {}) {
  let response
  try {
    response = await fetch(`${API_BASE_URL}/api/comparison/ask/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson' },
      body: JSON.stringify({ question, conversation_id: conversationId || null }),
      signal,
    })
  } catch (error) {
    if (error?.name === 'AbortError') throw error
    const unreachable = { status: null, code: 'network_error', message: `Cannot reach the backend at ${API_BASE_URL}. Check that it is running.`, details: {} }
    throw unreachable
  }
  if (!response.ok) throw await readHttpError(response)
  const parser = createNdjsonParser(onEvent)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    parser.push(decoder.decode(value, { stream: true }))
  }
  parser.end(decoder.decode())
}

/** An error response of fetch in the shape of api/errors.js: { status, code, message, details }. */
async function readHttpError(response) {
  const payload = await response.json().then(
    (body) => body?.error ?? null,
    () => null,
  )
  if (payload && typeof payload === 'object') {
    return { status: response.status, code: payload.code || 'error', message: payload.message || 'The request failed.', details: payload.details || {} }
  }
  return { status: response.status, code: `http_${response.status}`, message: `The backend answered HTTP ${response.status} without an error description.`, details: {} }
}

// ---------------------------------------------------------------------------------------------------------------------
// Document deletion. Nothing is deleted unless the backend says it is switched on (DOCUMENT_DELETION_ENABLED=true).
// ---------------------------------------------------------------------------------------------------------------------

/** GET /api/documents/deletion-options: whether deleting is switched on, and the bucket and prefix it would delete from. */
export const getDeletionOptions = () => getOnce('/documents/deletion-options')

/**
 * POST /api/documents/{id}/deletions. The body is only the file name the reader typed: the bucket and the key come from the
 * document id and the backend's configuration. The answer is the queued operation; follow it with getDeletion.
 */
export const startDeletion = (documentId, confirmName) =>
  api.post(`/documents/${encodeURIComponent(documentId)}/deletions`, { confirm_name: confirmName }).then((response) => response.data)

/** GET /api/documents/deletions/{operation_id}: the status of every step. Never cached. */
export const getDeletion = (operationId) => api.get(`/documents/deletions/${encodeURIComponent(operationId)}`).then((response) => response.data)

// Graph cleanup (the dry run only reads; the other three write only when the backend has graph deletion switched on) and
// the check for documents deleted outside the application.
export const createCleanupPlan = () => api.post('/documents/cleanup/plans').then((response) => response.data)
export const getLatestCleanupPlan = () => api.get('/documents/cleanup/plans/latest').then((response) => response.data)
export const getCleanupPlan = (planId) => api.get(`/documents/cleanup/plans/${encodeURIComponent(planId)}`).then((response) => response.data)
export const draftCleanupPlan = (planId, planHash) =>
  api.post(`/documents/cleanup/plans/${encodeURIComponent(planId)}/draft`, { plan_hash: planHash }).then((response) => response.data)
export const publishCleanupPlan = (planId, planHash) =>
  api.post(`/documents/cleanup/plans/${encodeURIComponent(planId)}/publish`, { plan_hash: planHash }).then((response) => response.data)
export const rejectCleanupPlan = (planId) => api.post(`/documents/cleanup/plans/${encodeURIComponent(planId)}/reject`).then((response) => response.data)
export const getReconciliation = () => api.get('/documents/reconciliation').then((response) => response.data)
export const runReconciliation = () => api.post('/documents/reconciliation/run').then((response) => response.data)

/** POST /api/documents/deletions/{operation_id}/retry: run the failed Knowledge Base or Context step again (never S3). */
export const retryDeletion = (operationId) => api.post(`/documents/deletions/${encodeURIComponent(operationId)}/retry`).then((response) => response.data)