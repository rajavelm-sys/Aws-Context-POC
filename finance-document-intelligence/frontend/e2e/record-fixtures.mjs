// Re-records the API responses that the "recorded" checks replay (e2e/fixtures/*.json), from the LIVE backend.
//   documents.json   GET /api/documents
//   overview.json    GET /api/dashboard/overview
//   graph.json       GET /api/graph   the graph of the CURRENT Agent Context (specs/graph.mjs)
// fixtures/graph_full.json is NOT re-recorded: it is the large (146 entities, 219 relationships) answer of the first Agent Context, kept as a
// stress test for the large-graph checks (specs/graph-full.mjs) and the view tests (tests/graphView.test.js), which count its entities.
// Read-only: it only calls GET /api/health, /api/documents, /api/dashboard/overview and /api/graph.
// Needs the backend running and AWS signed in. Nothing is written unless every answer asked for is good, and never a
// presigned link (the preview endpoint is not called).
//
//   npm run e2e:record                   everything above
//   npm run e2e:record -- graph.json     only the named fixtures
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

  const only = process.argv.slice(2)
  const sources = {
    'documents.json': () => get('/api/documents'),
    'overview.json': () => get('/api/dashboard/overview'),
    'graph.json': () => get('/api/graph?refresh=true'),
  }
  const unknown = only.filter((name) => !sources[name])
  if (unknown.length) throw new Error(`Unknown fixture: ${unknown.join(', ')}. Choose from ${Object.keys(sources).join(', ')}.`)
  const wanted = {}
  for (const name of only.length ? only : Object.keys(sources)) wanted[name] = await sources[name]()

  const problems = []
  for (const [name, { text, json }] of Object.entries(wanted)) {
    if (/X-Amz-|AKIA|ASIA[A-Z0-9]{16}|aws_secret|SecurityToken/i.test(text)) problems.push(`${name} contains credential-like text`)
    if (name === 'documents.json' && !(json.total > 0)) problems.push('documents.json has no documents')
    if (name === 'graph.json' && !(json.nodes.length > 0)) problems.push('graph.json has no nodes')
    if (name === 'graph.json' && json.complete !== true) problems.push('graph.json is flagged incomplete')
    if (name === 'graph.json' && !(json.edges.length > 0)) problems.push('graph.json has no relationships')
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
