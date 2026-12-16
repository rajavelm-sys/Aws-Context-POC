// Answers /api/* requests inside the browser with recorded or injected responses.
// Lets a check run without AWS, and provoke failures (expired credentials, timeouts, bad data) on purpose.
// The recorded files in e2e/fixtures come from the live API (see e2e/record-fixtures.mjs); no presigned PDF link is ever recorded.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { API, FIXTURES_DIR } from './env.mjs'


export const recorded = (name) => JSON.parse(readFileSync(join(FIXTURES_DIR, name), 'utf8'))

const toBase64 = (value) => Buffer.from(JSON.stringify(value)).toString('base64')

/**
 * routes: array of { match: (url, method) => boolean, respond: (url, method, body) => ({ status, body, delayMs }) }
 * The first matching route wins. A request that matches nothing is failed loudly (and recorded in `unmatched`).
 */
// Answers for calls that a screen makes only because a document is selected or a panel is opened. A spec that is not about
// them does not have to list them; a spec that is about them lists its own route first, which wins. Both come from the live
// API (fixtures/upload_options.json, fixtures/invoices.json).
const DEFAULT_ROUTES = [
  { match: (p, m) => p === '/api/documents/upload/options' && m === 'GET', respond: () => ({ status: 200, body: recorded('upload_options.json') }) },
  { match: (p, m) => p === '/api/invoices' && m === 'GET', respond: () => ({ status: 200, body: recorded('invoices.json') }) },
  // The Documents screen asks whether deleting is switched on. By default it is not, like the real backend.
  { match: (p, m) => p === '/api/documents/deletion-options' && m === 'GET', respond: () => ({ status: 200, body: { enabled: false, s3_bucket: 'finance-doc-bucket', s3_prefix: 'finance-document-agent-poc/', confirmation: 'Type the file name to confirm.' } }) },
]

export async function installMock(browser, routes) {
  const seen = []
  const unmatched = []
  await browser.page('Fetch.enable', { patterns: [{ urlPattern: `${API}/api/*`, requestStage: 'Request' }] })
  browser.on('Fetch.requestPaused', async (event) => {
    const { requestId, request } = event
    const url = new URL(request.url)
    const path = url.pathname + url.search
    if (request.method === 'OPTIONS') {
      await browser.page('Fetch.fulfillRequest', {
        requestId,
        responseCode: 204,
        responseHeaders: corsHeaders(request),
        body: '',
      })
      return
    }
    const route = routes.find((r) => r.match(path, request.method)) ?? DEFAULT_ROUTES.find((r) => r.match(path, request.method))
    if (!route) {
      unmatched.push(`${request.method} ${path}`)
      await browser.page('Fetch.failRequest', { requestId, errorReason: 'Failed' })
      return
    }
    seen.push(`${request.method} ${path}`)
    let body
    try {
      body = request.postData ? JSON.parse(request.postData) : null
    } catch {
      body = null
    }
    const answer = await route.respond(path, request.method, body, request)
    if (answer.delayMs) await new Promise((resolve) => setTimeout(resolve, answer.delayMs))
    if (answer.networkError) {
      await browser.page('Fetch.failRequest', { requestId, errorReason: 'ConnectionRefused' })
      return
    }
    await browser.page('Fetch.fulfillRequest', {
      requestId,
      responseCode: answer.status ?? 200,
      responseHeaders: [...corsHeaders(request), { name: 'Content-Type', value: answer.contentType ?? 'application/json' }],
      // A string in "raw" is sent as it is (for example newline-delimited JSON); anything else is sent as JSON.
      body: typeof answer.raw === 'string' ? Buffer.from(answer.raw).toString('base64') : toBase64(answer.body),
    })
  })
  return { seen, unmatched }
}

function corsHeaders(request) {
  const origin = request.headers.Origin || request.headers.origin || 'http://localhost:5173'
  return [
    { name: 'Access-Control-Allow-Origin', value: origin },
    { name: 'Access-Control-Allow-Headers', value: '*' },
    { name: 'Access-Control-Allow-Methods', value: 'GET, POST, OPTIONS' },
  ]
}

export const error = (status, code, message, details = {}) => ({ status, body: { error: { code, message, details } } })
export const ok = (body, delayMs = 0) => ({ status: 200, body, delayMs })

/** A health answer in the shape of GET /api/health. */
export function healthBody(status = 'ok') {
  const service = (state) => ({ status: state, detail: null, error_code: state === 'ok' ? null : 'aws_credentials_unavailable', latency_ms: 120 })
  const bad = status !== 'ok'
  return {
    status,
    service: 'finance-document-intelligence',
    version: '0.1.0',
    region: 'us-east-1',
    aws_configuration: { status: 'complete', s3_bucket: 'b', s3_prefix: 'p/', knowledge_base_id: 'k', data_source_id: 'd', agent_context_id: 'a', context_connection: 'c' },
    aws: {
      status,
      account_id: bad ? null : '000000000000',
      services: { credentials: service(bad ? 'error' : 'ok'), s3: service(bad ? 'error' : 'ok'), knowledge_base: service(bad ? 'error' : 'ok'), agent_context: service(bad ? 'error' : 'ok') },
      checked_at: new Date().toISOString(),
      cached: false,
    },
    timestamp: new Date().toISOString(),
  }
}

/** True for GET /api/documents/{id}/ingestion-status. */
export const isIngestionStatusPath = (path) => /^\/api\/documents\/[^/]+\/ingestion-status$/.test(path)

/**
 * The recorded answer of the live API for a document that is in the knowledge graph (fixtures/ingestion_status_completed.json),
 * with the document id of the one asked for. Specs that are not about the status use it so the panel has something to show.
 */
export const ingestionStatusFor = (path) => ok({ ...recorded('ingestion_status_completed.json'), document_id: decodeURIComponent(path.split('/')[3]) })
