// Checks the documentation itself. No browser, no backend, no AWS.
//   1. Every relative link in every .md file points at a file that exists.
//   2. Every file path the docs mention in `backticks` exists (generated or git-ignored files are listed below).
//   3. Every PowerShell code block parses (a typo in a command is found here, not by a reader).
//   4. No leftover placeholder or stale status wording ("Pending", "TODO", "TBD", "setup-check").
//   5. Every file in docs/ is linked from the README.
import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, relative, resolve, sep } from 'node:path'
import { reporter } from './lib/cdp.mjs'
import { FRONTEND_DIR, PROJECT_DIR } from './lib/env.mjs'

const report = reporter('docs')
const SKIP_DIRS = new Set(['node_modules', '.venv', 'dist', '.git', '__pycache__', '.pytest_cache', '.out'])

// Files and folders that the docs name but that do not exist in a fresh checkout (generated, ignored, or local).
const NOT_IN_CHECKOUT = [/(^|[\\/])\.env$/, /(^|[\\/])\.venv([\\/]|$)/, /(^|[\\/])node_modules([\\/]|$)/, /(^|[\\/])dist([\\/]|$)/, /(^|[\\/])\.out([\\/]|$)/, /(^|[\\/])__pycache__/, /\.pytest_cache/, /^backend[\\/]\.env$/, /^frontend[\\/]\.env$/]

// Places a short path such as `lib/markdown.js` or `tests/test_graph.py` may be relative to.
const BASES = ['', 'backend', 'backend/app', 'backend/tests', 'frontend', 'frontend/src', 'frontend/tests', 'frontend/e2e', 'frontend/e2e/lib', 'frontend/e2e/specs', 'docs', 'frontend/src/lib', 'frontend/src/api', 'backend/scripts', 'backend/app/aws', 'backend/app/utils']
const FILE_TOKEN = /^[\w.\-@]+(?:[\\/][\w.\-@]+)*\.(?:py|js|jsx|mjs|md|json|css|txt|ps1|ini|example|html|svg)$/

function walk(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (SKIP_DIRS.has(entry.name)) continue
    const full = join(dir, entry.name)
    if (entry.isDirectory()) walk(full, out)
    else if (entry.name.endsWith('.md')) out.push(full)
  }
  return out
}

const rel = (path) => relative(PROJECT_DIR, path).split(sep).join('/')
const exists = (path) => existsSync(path) && (statSync(path).isFile() || statSync(path).isDirectory())

try {
  const files = walk(PROJECT_DIR)
  report.note(`documentation files: ${files.map(rel).join(', ')}`)

  const brokenLinks = []
  const missingPaths = []
  const staleWords = []
  const blocks = []

  for (const file of files) {
    const text = readFileSync(file, 'utf8')
    const name = rel(file)

    // 1. links
    for (const m of text.matchAll(/\[[^\]]+\]\(([^)\s]+)\)/g)) {
      const target = m[1]
      if (/^(https?:|mailto:|#)/.test(target)) continue
      const clean = decodeURIComponent(target.split('#')[0])
      if (clean && !exists(resolve(dirname(file), clean))) brokenLinks.push(`${name} -> ${target}`)
    }

    // 3. PowerShell blocks (also remember the plain text with code blocks removed, for the other checks)
    let prose = text
    for (const m of text.matchAll(/```(\w*)\r?\n([\s\S]*?)```/g)) {
      const line = text.slice(0, m.index).split('\n').length
      if (m[1].toLowerCase() === 'powershell') blocks.push({ where: `${name}:${line}`, code: m[2] })
      prose = prose.replace(m[0], '')
    }

    // 2. file paths in `backticks` (in prose and tables, not in code blocks)
    for (const m of prose.matchAll(/`([^`\n]+)`/g)) {
      const token = m[1].trim()
      if (!FILE_TOKEN.test(token) || /^https?:/.test(token)) continue
      if (NOT_IN_CHECKOUT.some((rx) => rx.test(token))) continue
      const found = BASES.some((base) => exists(resolve(PROJECT_DIR, base, token.replace(/\\/g, '/'))))
      if (!found) missingPaths.push(`${name}: ${token}`)
    }

    // 4. stale wording
    prose.split('\n').forEach((l, i) => {
      if (/\|\s*Pending\s*\|/.test(l) || /\b(TODO|TBD|FIXME)\b/.test(l) || /setup-check/i.test(l)) staleWords.push(`${name}:${i + 1}: ${l.trim().slice(0, 80)}`)
    })
  }

  report.check('every relative link in the documentation points at a file that exists', brokenLinks.length === 0, brokenLinks.slice(0, 5).join(' | '))
  report.check('every file path named in the documentation exists in the project', missingPaths.length === 0, [...new Set(missingPaths)].slice(0, 8).join(' | '))
  report.check('no placeholder or stale status wording ("Pending", TODO, TBD, setup-check)', staleWords.length === 0, staleWords.slice(0, 4).join(' | '))

  // 3. parse the PowerShell blocks with PowerShell's own parser
  const work = mkdtempSync(join(tmpdir(), 'docs_check_'))
  try {
    const jsonFile = join(work, 'blocks.json')
    writeFileSync(jsonFile, JSON.stringify(blocks))
    const script = `$b = @(Get-Content -Raw -LiteralPath '${jsonFile.replace(/'/g, "''")}' | ConvertFrom-Json); foreach ($x in $b) { $t = $null; $e = $null; $null = [System.Management.Automation.Language.Parser]::ParseInput($x.code, [ref]$t, [ref]$e); if ($e.Count -gt 0) { 'ERR|' + $x.where + '|' + $e[0].Message } }; 'DONE'`
    const output = execFileSync('powershell', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script], { encoding: 'utf8', timeout: 60_000 })
    const errors = output.split(/\r?\n/).filter((l) => l.startsWith('ERR|'))
    report.note(`PowerShell blocks parsed: ${blocks.length}`)
    report.check('the parser ran over every PowerShell block', output.includes('DONE') && blocks.length > 0, `${blocks.length} blocks`)
    report.check('every PowerShell command block in the documentation is valid syntax', errors.length === 0, errors.slice(0, 3).join(' | '))
  } finally {
    rmSync(work, { recursive: true, force: true })
  }

  // 5. the documentation index
  const readme = readFileSync(join(PROJECT_DIR, 'README.md'), 'utf8')
  const docs = readdirSync(join(PROJECT_DIR, 'docs')).filter((n) => n.endsWith('.md'))
  const unlisted = docs.filter((n) => !readme.includes(`docs/${n}`))
  report.check('every file in docs/ is linked from the README', unlisted.length === 0, unlisted.join(', '))
  report.check('the frontend README exists and points at the project README', existsSync(join(FRONTEND_DIR, 'README.md')) && /project `?README\.md`?/.test(readFileSync(join(FRONTEND_DIR, 'README.md'), 'utf8')), '')
} catch (error) {
  report.caught(error)
}
process.exitCode = report.finish() ? 1 : 0
