import { TIMEOUTS, api } from './client.js'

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

/** POST /api/assistant/ask. Each question is answered on its own: the backend keeps no conversation. */
export const askAssistant = (question) =>
  api.post('/assistant/ask', { question }, { timeout: TIMEOUTS.assistant }).then((response) => response.data)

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
