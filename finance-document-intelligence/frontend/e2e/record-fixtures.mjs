// fixtures/graph.json is NOT re-recorded: it is the 30-entity answer the small-graph checks (specs/graph.mjs) are written for.
// Re-records the three API responses that the "recorded" checks replay (e2e/fixtures/*.json), from the LIVE backend.
// Read-only: it only calls GET /api/health, /api/documents, /api/dashboard/overview and /api/graph.
// Needs the backend running and AWS signed in. Nothing is written unless all three answers are good, and never a
// presigned link (the preview endpoint is not called).
//
//   npm run e2e:record
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { API, FIXTURES_DIR } from './lib/env.mjs'

async function get(path) {
  const response = await fetch(API + path, { signal: AbortSignal.timeout(180_000) })
  const text = await response.text()
  if (!response.ok) throw new Error(`GET ${path} answered HTTP ${response.status}: ${text.slice(0, 200)}`)
  return { text, json: JSON.parse(text) }
}

try {
  const health = (await get('/api/health?refresh=true')).json
  if (health.status !== 'ok') throw new Error('AWS is not healthy (/api/health says degraded). Sign in with "aws sso login", restart the backend, and try again.')

  const wanted = {
    'documents.json': await get('/api/documents'),
    'overview.json': await get('/api/dashboard/overview'),
    'graph_full.json': await get('/api/graph?refresh=true'),
  }

  const problems = []
  for (const [name, { text, json }] of Object.entries(wanted)) {
    if (/X-Amz-|AKIA|ASIA[A-Z0-9]{16}|aws_secret|SecurityToken/i.test(text)) problems.push(`${name} contains credential-like text`)
    if (name === 'documents.json' && !(json.total > 0)) problems.push('documents.json has no documents')
    if (name === 'graph_full.json' && !(json.nodes.length > 0)) problems.push('graph_full.json has no nodes')
    if (name === 'graph_full.json' && json.complete !== true) problems.push('graph_full.json is flagged incomplete')
    if (name === 'overview.json' && json.total_documents.status !== 'available') problems.push('overview.json: total documents is unavailable')
  }
  if (problems.length) throw new Error(`Nothing was written. ${problems.join('; ')}`)

  for (const [name, { json }] of Object.entries(wanted)) {
    const file = join(FIXTURES_DIR, name)
    const before = existsSync(file) ? readFileSync(file, 'utf8') : null
    const after = `${JSON.stringify(json, null, 2)}\n`
    writeFileSync(file, after)
    console.log(`${name.padEnd(15)} ${before === null ? 'created' : before === after ? 'unchanged' : 'UPDATED'}  (${after.length} bytes)`)
  }
  console.log('Fixtures recorded from the live API. Review any UPDATED file before you commit it.')
} catch (error) {
  console.error(error.message)
  process.exitCode = 1
}
