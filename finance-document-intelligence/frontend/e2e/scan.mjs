// Static safety scans. No browser, no backend, no AWS call.
//   1. No real data is hard-coded in frontend/src (the list of values to look for is derived from the recorded
//      fixtures, backend/.env.example and the backend ground-truth file, so it is never typed in here).
//   2. frontend/src does not use browser storage, HTML injection, eval or stray console output.
//   3. The only web address in frontend/src is the default backend address.
//   4. The frontend uses exactly the approved libraries and nothing else.
//   5. No credential, session token or presigned-link material is anywhere in the project (values from your AWS
//      credentials file are loaded only to look for them. They are never printed).
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { homedir } from 'node:os'
import { join, relative, sep } from 'node:path'
import { reporter } from './lib/cdp.mjs'
import { FIXTURES_DIR, FRONTEND_DIR, OUT_DIR, PROJECT_DIR } from './lib/env.mjs'

const report = reporter('scan')
const SKIP_DIRS = new Set(['node_modules', '.venv', 'dist', '.git', '__pycache__', '.pytest_cache'])
const rel = (path) => relative(PROJECT_DIR, path).split(sep).join('/')

function walk(dir, found = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (SKIP_DIRS.has(entry.name)) continue
    const full = join(dir, entry.name)
    if (entry.isDirectory()) walk(full, found)
    else if (statSync(full).size <= 20 * 1024 * 1024) found.push(full)
  }
  return found
}

try {
  const srcFiles = walk(join(FRONTEND_DIR, 'src')).filter((f) => /\.(jsx?|css|html)$/.test(f))
  const lines = srcFiles.flatMap((file) => readFileSync(file, 'utf8').split('\n').map((text, index) => ({ file: rel(file), line: index + 1, text })))
  report.note(`frontend/src: ${srcFiles.length} files, ${lines.length} lines`)

  // ---------------------------------------------------------------- 1. hard-coded data
  const needles = new Set()
  const documents = JSON.parse(readFileSync(join(FIXTURES_DIR, 'documents.json'), 'utf8'))
  for (const d of documents.documents) {
    needles.add(d.name)
    needles.add(d.name.split('_')[0]) // INV-001
    if (d.category.includes('_')) needles.add(d.category) // payment_policies
  }
  const graph = JSON.parse(readFileSync(join(FIXTURES_DIR, 'graph.json'), 'utf8'))
  for (const n of graph.nodes) if (n.name && n.name.length >= 6) needles.add(n.name)
  const overview = JSON.parse(readFileSync(join(FIXTURES_DIR, 'overview.json'), 'utf8'))
  const formatAmount = (value) => new Intl.NumberFormat('en-US', { minimumFractionDigits: 2 }).format(value)
  if (overview.outstanding_amount.value) {
    needles.add(formatAmount(overview.outstanding_amount.value))
    needles.add(String(overview.outstanding_amount.value))
  }
  const envExample = readFileSync(join(PROJECT_DIR, 'backend', '.env.example'), 'utf8')
  for (const m of envExample.matchAll(/^\s*([A-Z0-9_]+)\s*=\s*(\S+)\s*$/gm)) {
    const value = m[2]
    if (value.length >= 8 && !/^https?:/.test(value) && !/^us-[a-z]+-\d$/.test(value)) needles.add(value)
  }
  const truth = readFileSync(join(PROJECT_DIR, 'backend', 'tests', 'integration', 'ground_truth.py'), 'utf8')
  for (const m of truth.matchAll(/:\s*"([^"]{4,})"/g)) needles.add(m[1]) // supplier names, ids, terms, dates, statuses
  for (const m of truth.matchAll(/"(INV-\d+)"/g)) needles.add(m[1])
  for (const m of truth.matchAll(/:\s*(\d+\.\d+)/g)) {
    const value = Number(m[1])
    if (value > 0) {
      needles.add(formatAmount(value))
      needles.add(String(value).replace(/\.0$/, ''))
    }
  }
  // Short or generic strings would cause false alarms (for example "USD" or "Net 30").
  const list = [...needles].filter((n) => n && n.length >= 5 && !/^\d{1,4}$/.test(n)).sort()

  // Lines where one of those values appears as an example inside a comment. Add to this list only with a reason.
  const allowed = [{ file: 'frontend/src/lib/format.js', text: "'payment_policies' -> 'Payment Policies'", reason: 'a comment showing how a folder name is made readable' }]
  const hits = []
  for (const needle of list) {
    for (const l of lines) {
      if (!l.text.includes(needle)) continue
      if (allowed.some((a) => a.file === l.file && l.text.includes(a.text))) continue
      hits.push(`${l.file}:${l.line} contains "${needle}"`)
    }
  }
  report.note(`looked for ${list.length} values that exist only in the real AWS data (document names, supplier and entity names, ids, amounts)`)
  report.check('no real AWS data is hard-coded in frontend/src', hits.length === 0, hits.slice(0, 5).join(' | '))

  // ---------------------------------------------------------------- 2. risky patterns
  const find = (pattern) => lines.filter((l) => pattern.test(l.text)).map((l) => `${l.file}:${l.line}`)
  report.check('no browser storage (localStorage, sessionStorage, indexedDB, cookies)', find(/localStorage|sessionStorage|indexedDB|document\.cookie/).length === 0, find(/localStorage|sessionStorage|indexedDB|document\.cookie/).join(', '))
  report.check('no HTML injection and no eval (dangerouslySetInnerHTML, innerHTML, document.write, eval, new Function)', find(/dangerouslySetInnerHTML|\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function/).length === 0, find(/dangerouslySetInnerHTML|\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function/).join(', '))
  const consoleCalls = lines.filter((l) => /console\.(log|info|debug|warn|error)/.test(l.text))
  report.check('console output exists only in the error boundary (and never prints a link)', consoleCalls.every((l) => l.file.endsWith('ErrorBoundary.jsx')), consoleCalls.map((l) => `${l.file}:${l.line}`).join(', '))
  report.check('no AWS SDK or AWS credentials are used in the frontend', find(/@aws-sdk|aws-sdk|AWS_ACCESS|AWS_SECRET|X-Amz-/).length === 0, find(/@aws-sdk|aws-sdk|AWS_ACCESS|AWS_SECRET|X-Amz-/).join(', '))

  // ---------------------------------------------------------------- 3. web addresses
  const urls = new Set()
  for (const l of lines) for (const m of l.text.matchAll(/https?:\/\/[^\s'"`)>]+/g)) urls.add(`${m[0]}  (${l.file}:${l.line})`)
  const unexpected = [...urls].filter((u) => !u.startsWith('http://127.0.0.1:8000'))
  report.check('the only web address in frontend/src is the default backend address', unexpected.length === 0, unexpected.slice(0, 4).join(' | '))

  // ---------------------------------------------------------------- 4. dependencies
  const pkg = JSON.parse(readFileSync(join(FRONTEND_DIR, 'package.json'), 'utf8'))
  const approved = ['@xyflow/react', 'axios', 'lucide-react', 'react', 'react-dom', 'react-is', 'react-router-dom', 'recharts']
  const actual = Object.keys(pkg.dependencies ?? {}).sort()
  report.check('the frontend depends on exactly the approved libraries', JSON.stringify(actual) === JSON.stringify(approved), JSON.stringify(actual))
  const lock = JSON.parse(readFileSync(join(FRONTEND_DIR, 'package-lock.json'), 'utf8'))
  report.check('the lock file agrees with package.json (no unrecorded dependency)', approved.every((name) => lock.packages?.[`node_modules/${name}`]), '')

  // ---------------------------------------------------------------- 5. credentials
  const values = []
  const credentialFile = join(homedir(), '.aws', 'credentials')
  if (existsSync(credentialFile)) {
    for (const line of readFileSync(credentialFile, 'utf8').split(/\r?\n/)) {
      const m = /^\s*(aws_access_key_id|aws_secret_access_key|aws_session_token)\s*=\s*(\S+)/i.exec(line)
      if (m && m[2].length >= 16) values.push(m[2])
    }
  }
  for (const name of ['AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN']) if ((process.env[name] ?? '').length >= 16) values.push(process.env[name])
  const variants = values.flatMap((v) => [v, encodeURIComponent(v), encodeURIComponent(v).replace(/%2F/g, '/')]).map((v) => Buffer.from(v))
  const patterns = {
    'presigned token': /X-Amz-Security-Token(?:=|%3D)[A-Za-z0-9%/+=_-]{20,}/i,
    'presigned signature': /X-Amz-Signature(?:=|%3D)[0-9a-f]{32,}/i,
    'presigned credential': /X-Amz-Credential(?:=|%3D)[A-Za-z0-9%/_-]{10,}/i,
    'access key id': /\b(?:ASIA|AKIA)[A-Z0-9]{16}\b/,
    'session token prefix': /(?:IQoJb3JpZ2lu|FwoGZXIvYXdz)[A-Za-z0-9/+=]{20,}/,
  }
  const files = walk(PROJECT_DIR)
  const flagged = []
  for (const file of files) {
    const data = readFileSync(file)
    if (variants.some((v) => data.includes(v))) flagged.push(`${rel(file)} (a value from your AWS credentials)`)
    const text = data.toString('latin1')
    for (const [name, rx] of Object.entries(patterns)) {
      const m = rx.exec(text)
      if (m && !(name === 'access key id' && m[0].includes('FAKE'))) flagged.push(`${rel(file)} (${name})`)
    }
  }
  report.note(`credential scan: ${files.length} project files (including ${files.filter((f) => f.startsWith(OUT_DIR)).length} result and screenshot files), ${values.length} real credential values loaded for matching`)
  report.check('no credential, session token or presigned link in any project file, result or screenshot', flagged.length === 0, flagged.slice(0, 5).join(' | '))
  report.check('the real AWS credential values were available to match against (otherwise the scan proves less)', values.length > 0 || process.env.E2E_ALLOW_NO_CREDENTIAL_VALUES === '1', 'no ~/.aws/credentials values found. Set E2E_ALLOW_NO_CREDENTIAL_VALUES=1 if you sign in some other way')
} catch (error) {
  report.caught(error)
}
process.exitCode = report.finish() ? 1 : 0
