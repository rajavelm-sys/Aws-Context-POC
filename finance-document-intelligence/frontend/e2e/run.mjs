// Runs the end-to-end checks and prints one line per check.
//
//   npm run e2e              everything that can run now
//   npm run e2e:recorded     the four screens on recorded API answers (needs only the frontend)
//   npm run e2e:backend      the screens against the real backend while AWS is signed OUT (skips itself when signed in)
//   npm run e2e:live         the screens against live AWS (needs AWS signed in)
//   npm run contract         frontend calls against the backend's published API (needs the backend)
//   npm run scan             hard-coded data, risky patterns, dependencies, credentials (needs nothing)
//   npm run docs             links, file paths and PowerShell blocks in the documentation (needs nothing)
//
// Before running: start the frontend (npm run dev). For anything beyond "recorded" and "scan" also start the backend.
import { spawn } from 'node:child_process'
import { existsSync, readFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { API, APP, E2E_DIR, OUT_DIR } from './lib/env.mjs'

const SUITES = {
  scan: { files: ['scan'], needs: [] },
  docs: { files: ['docs'], needs: [] },
  recorded: { files: ['overview', 'overview-states', 'documents', 'deletion', 'cleanup', 'upload', 'ingestion-status', 'processing-stages', 'assistant', 'graph', 'graph-full', 'gaps'], needs: ['frontend'] },
  contract: { files: ['contract'], needs: ['backend'] },
  backend: { files: ['real-backend'], needs: ['frontend', 'backend'] },
  live: { files: ['live'], needs: ['frontend', 'backend', 'aws'] },
}
const SPEC_DIR = (name) => (['scan', 'docs', 'contract'].includes(name) ? E2E_DIR : join(E2E_DIR, 'specs'))
const TIMEOUT_MS = { live: 8 * 60_000, default: 4 * 60_000 }

const requested = process.argv[2] ?? 'all'
if (requested !== 'all' && !SUITES[requested]) {
  console.error(`Unknown suite "${requested}". Use one of: all, ${Object.keys(SUITES).join(', ')}`)
  process.exit(2)
}

async function reachable(url, timeout = 15_000) {
  try {
    const response = await fetch(url, { signal: AbortSignal.timeout(timeout) })
    return response.ok ? response : null
  } catch {
    return null
  }
}

async function awsStatus() {
  const response = await reachable(`${API}/api/health?refresh=true`, 40_000)
  if (!response) return { backend: false, aws: false }
  const body = await response.json().catch(() => null)
  return { backend: true, aws: body?.status === 'ok' }
}

function runSpec(name) {
  const file = join(SPEC_DIR(name), `${name}.mjs`)
  const resultFile = join(OUT_DIR, 'results', `${name}.txt`)
  rmSync(resultFile, { force: true })
  const started = Date.now()
  return new Promise((resolve) => {
    const child = spawn(process.execPath, [file], { cwd: E2E_DIR, stdio: ['ignore', 'ignore', 'pipe'], windowsHide: true })
    let stderr = ''
    child.stderr.on('data', (chunk) => (stderr = (stderr + chunk).slice(-1500)))
    const limit = TIMEOUT_MS[name] ?? TIMEOUT_MS.default
    const timer = setTimeout(() => {
      spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore' })
      stderr += `\nTimed out after ${limit / 1000} s and was stopped.`
    }, limit)
    child.on('exit', (code) => {
      clearTimeout(timer)
      const seconds = (Date.now() - started) / 1000
      if (!existsSync(resultFile)) return resolve({ name, state: 'CRASHED', detail: stderr.trim() || `exit code ${code}`, seconds, fails: [] })
      const lines = readFileSync(resultFile, 'utf8').split(/\r?\n/).filter(Boolean)
      const last = lines[lines.length - 1]
      const fails = lines.filter((l) => l.startsWith('FAIL'))
      if (last.startsWith('SKIPPED')) return resolve({ name, state: 'SKIPPED', detail: last.replace(/^SKIPPED:\s*/, ''), seconds, fails })
      const passed = Number(/\((\d+) passed\)/.exec(last)?.[1] ?? 0)
      resolve({ name, state: fails.length === 0 && /ALL CHECKS PASSED/.test(last) ? 'PASSED' : 'FAILED', detail: `${passed} checks passed`, seconds, fails })
    })
  })
}

// ------------------------------------------------------------------ preflight
const names = requested === 'all' ? ['scan', 'docs', 'recorded', 'contract', 'backend', 'live'] : [requested]
const needsFrontend = names.some((n) => SUITES[n].needs.includes('frontend'))
const needsBackend = names.some((n) => SUITES[n].needs.includes('backend'))

if (needsFrontend && !(await reachable(APP, 10_000))) {
  console.error(`The frontend is not running at ${APP}. Start it first:\n  cd frontend\n  npm run dev`)
  process.exit(2)
}
let status = { backend: false, aws: false }
if (needsBackend) {
  status = await awsStatus()
  if (!status.backend && requested !== 'all') {
    console.error(`The backend is not running at ${API}. Start it first:\n  cd backend\n  .\\.venv\\Scripts\\Activate.ps1\n  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`)
    process.exit(2)
  }
}
console.log(`Frontend ${needsFrontend ? 'running' : 'not needed'}; backend ${needsBackend ? (status.backend ? 'running' : 'NOT running') : 'not needed'}; AWS ${status.backend ? (status.aws ? 'signed in and healthy' : 'NOT healthy (signed out or expired)') : 'unknown'}.\n`)

// ------------------------------------------------------------------ run
const results = []
for (const suiteName of names) {
  const suite = SUITES[suiteName]
  let skipReason = null
  if (requested === 'all') {
    if (suite.needs.includes('backend') && !status.backend) skipReason = 'the backend is not running'
    else if (suite.needs.includes('aws') && !status.aws) skipReason = 'AWS is not signed in and healthy'
  }
  for (const file of suite.files) {
    if (skipReason) {
      results.push({ name: file, state: 'SKIPPED', detail: skipReason, seconds: 0, fails: [] })
    } else {
      process.stdout.write(`running ${file} ...\r`)
      results.push(await runSpec(file))
    }
    const r = results[results.length - 1]
    console.log(`${r.state.padEnd(8)} ${r.name.padEnd(16)} ${r.detail.split('\n')[0].slice(0, 110)}  (${r.seconds.toFixed(0)} s)`.padEnd(120))
    for (const f of r.fails) console.log(`           ${f.slice(0, 200)}`)
  }
}

const count = (state) => results.filter((r) => r.state === state).length
console.log(`\n${count('PASSED')} passed, ${count('FAILED') + count('CRASHED')} failed, ${count('SKIPPED')} skipped.`)
console.log(`Details and screenshots: ${OUT_DIR}`)
process.exitCode = count('FAILED') + count('CRASHED') > 0 ? 1 : 0
