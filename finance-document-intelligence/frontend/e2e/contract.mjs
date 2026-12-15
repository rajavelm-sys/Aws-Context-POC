// Compares what the frontend calls (src/api/endpoints.js) with what the RUNNING backend publishes (/openapi.json).
// No AWS call is made: FastAPI generates the OpenAPI document itself, and the three requests at the end are refused by
// the backend before it would touch AWS. Needs the backend to be running (it does not need AWS to be signed in).
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { reporter } from './lib/cdp.mjs'
import { API, APP, FRONTEND_DIR } from './lib/env.mjs'

const report = reporter('contract')
const src = readFileSync(join(FRONTEND_DIR, 'src', 'api', 'endpoints.js'), 'utf8')

try {
  const spec = await (await fetch(`${API}/openapi.json`)).json()

  // What the frontend asks for, read from its own source.
  const used = []
  for (const m of src.matchAll(/getOnce\('([^']+)'/g)) used.push({ method: 'get', path: `/api${m[1]}` })
  for (const m of src.matchAll(/(?:api\.get|getOnce)\(`([^`]+)`/g)) used.push({ method: 'get', path: `/api${m[1].replace(/\$\{[^}]+\}/g, '{document_id}')}` })
  for (const m of src.matchAll(/\.post\('([^']+)'/g)) used.push({ method: 'post', path: `/api${m[1]}` })
  for (const m of src.matchAll(/\.post\(`([^`]+)`/g)) used.push({ method: 'post', path: `/api${m[1].replace(/\$\{[^}]+\}/g, '{document_id}')}` })

  report.note(`frontend calls found in endpoints.js: ${used.map((u) => `${u.method.toUpperCase()} ${u.path}`).join(' | ')}`)
  report.check('the frontend uses eleven calls (health, overview, documents, preview, ingestion status, graph, upload options, upload, ingest, invoices, ask)', used.length === 11, String(used.length))
  for (const call of used) {
    const entry = spec.paths?.[call.path]?.[call.method]
    report.check(`backend publishes ${call.method.toUpperCase()} ${call.path}`, Boolean(entry), entry ? entry.summary : 'not in openapi.json')
  }

  const refreshParam = (path) => (spec.paths[path]?.get?.parameters ?? []).some((p) => p.name === 'refresh' && p.in === 'query')
  report.check('GET /api/health accepts ?refresh', refreshParam('/api/health'))
  report.check('GET /api/graph accepts ?refresh', refreshParam('/api/graph'))

  const ask = spec.paths['/api/assistant/ask']?.post
  const bodyRef = ask?.requestBody?.content?.['application/json']?.schema?.$ref ?? ''
  const bodySchema = spec.components?.schemas?.[bodyRef.split('/').pop()]
  report.check('POST /api/assistant/ask takes a JSON body with a required "question"', Array.isArray(bodySchema?.required) && bodySchema.required.includes('question'), JSON.stringify(bodySchema?.required))
  const limit = Number(/MAX_QUESTION_LENGTH\s*=\s*(\d+)/.exec(readFileSync(join(FRONTEND_DIR, 'src', 'chat', 'suggestions.js'), 'utf8'))?.[1])
  report.check('the question length limit in the API is the one the question box uses', bodySchema?.properties?.question?.maxLength === limit && limit > 0, `API ${bodySchema?.properties?.question?.maxLength}, frontend ${limit}`)

  // Fields the screens read, against the response models the backend publishes.
  const schema = (name) => spec.components.schemas[name]
  const has = (model, fields) => fields.every((f) => f in (schema(model)?.properties ?? {}))
  report.check('Overview reads fields that exist', has('DashboardOverview', ['generated_at', 'total_documents', 'invoice_count', 'supplier_count', 'outstanding_amount', 'categories', 'recent_documents', 'notes']) && has('Metric', ['status', 'value', 'unit', 'reason']) && has('CategoryCount', ['category', 'count']))
  report.check('Documents reads fields that exist', has('DocumentList', ['documents', 'total', 'prefix', 'truncated']) && has('DocumentMetadata', ['document_id', 'name', 's3_key', 'category', 'file_type', 'size_bytes', 'last_modified']) && has('PreviewUrl', ['document_id', 'url', 'expires_in_seconds', 'expires_at']))
  report.check('Processing status reads fields that exist', has('IngestionStatusResponse', ['status', 'ingestion_status', 'context_status', 'error_code', 'error_message', 'message', 'poll_after_seconds', 'document_id']))
  const sameSet = (actual, expected) => JSON.stringify([...(actual ?? [])].sort()) === JSON.stringify([...expected].sort())
  report.check('the Agent Context states the screen shows are the ones the backend can send', sameSet(schema('ContextStatus')?.enum, ['PROCESSING', 'COMPLETED', 'FAILED']), JSON.stringify(schema('ContextStatus')?.enum))
  report.check('the overall statuses the backend can send include the ones the screen handles', ['UPLOADED', 'INGESTION_IN_PROGRESS', 'INGESTION_COMPLETED', 'CONTEXT_PROCESSING', 'GRAPH_UPDATED', 'FAILED'].every((s) => (schema('ProcessingStatus')?.enum ?? []).includes(s)), JSON.stringify(schema('ProcessingStatus')?.enum))
  report.check('Upload reads fields that exist', has('UploadOptions', ['categories', 'accepted_extensions', 'accepted_content_types', 'max_bytes']) && has('UploadResponse', ['document', 'status', 'sha256', 'message']))
  const upload = spec.paths['/api/documents/upload']?.post
  const uploadParams = (upload?.parameters ?? []).filter((p) => p.in === 'query').map((p) => p.name).sort()
  report.check('POST /api/documents/upload takes the folder and the file name as query parameters', JSON.stringify(uploadParams) === JSON.stringify(['category', 'filename']), JSON.stringify(uploadParams))
  report.check('Invoice details read fields that exist', has('InvoiceList', ['invoices', 'notes']) && has('Invoice', ['invoice_number', 'supplier', 'invoice_date', 'due_date', 'purchase_order_number', 'amount', 'amount_paid', 'outstanding_amount', 'payment_status', 'currency', 'sources', 'warnings']) && has('SourceReference', ['document_id']))
  const live = await fetch(`${API}/api/live`)
  report.check('GET /api/live answers alive from the real backend', live.status === 200 && (await live.json()).status === 'alive', String(live.status))
  report.check('Assistant reads fields that exist', has('AskResponse', ['answer', 'sources', 'retrieval_status', 'message']) && has('SourceReference', ['document_id', 'document_name', 's3_uri', 'page_number', 'excerpt']))
  const statuses = schema('AskResponse')?.properties?.retrieval_status?.enum ?? []
  report.check('the three assistant statuses the screen handles are the ones the backend can send', JSON.stringify([...statuses].sort()) === JSON.stringify(['answered_with_citations', 'answered_without_citations', 'no_relevant_information']), JSON.stringify(statuses))
  report.check('Graph reads fields that exist', has('GraphResponse', ['nodes', 'edges', 'node_type_counts', 'truncated', 'complete', 'notes']) && has('GraphNode', ['id', 'name', 'type', 'type_label', 'properties']) && has('GraphEdge', ['id', 'source', 'target', 'type', 'type_label', 'properties']))
  report.check('Health reads fields that exist', has('HealthResponse', ['status', 'region', 'aws']) && has('AwsHealth', ['status', 'services']) && has('ServiceStatus', ['status', 'error_code']))

  // Real requests that need no AWS: the route, the method and the error envelope the frontend expects.
  const bad = await fetch(`${API}/api/documents/not*valid/preview`)
  const badBody = await bad.json().catch(() => null)
  report.check('a malformed document id gets the standard error envelope from the real backend', bad.status >= 400 && bad.status < 500 && Boolean(badBody?.error?.code) && Boolean(badBody?.error?.message), `${bad.status} ${badBody?.error?.code}`)
  const empty = await fetch(`${API}/api/assistant/ask`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: '   ' }) })
  const emptyBody = await empty.json().catch(() => null)
  report.check('a blank question is refused with validation_error before any AWS call', empty.status === 422 && emptyBody?.error?.code === 'validation_error', `${empty.status} ${emptyBody?.error?.code}`)
  const cors = await fetch(`${API}/api/health`, { headers: { Origin: APP } })
  report.check('the backend allows the frontend origin (CORS)', cors.headers.get('access-control-allow-origin') === APP, String(cors.headers.get('access-control-allow-origin')))
} catch (error) {
  report.caught(error)
}
process.exitCode = report.finish() ? 1 : 0
