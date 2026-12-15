// Minimal Chrome DevTools Protocol driver for headless Microsoft Edge. No dependency: it uses Node's built-in
// fetch and WebSocket.
// URLs are redacted before they are printed or stored: a presigned S3 link is a credential.
import { spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { OUT_DIR, findEdge } from './env.mjs'


export const SHOTS = join(OUT_DIR, 'screenshots')
mkdirSync(SHOTS, { recursive: true })

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

export function redact(value) {
  return String(value ?? '')
    .replace(/([?&]X-Amz-[A-Za-z-]+=)[^&\s"')]*/gi, '$1<redacted>')
    .replace(/(https:\/\/[^\s"'?)]*amazonaws\.com[^\s"'?)]*)\?[^\s"')]*/gi, '$1?<redacted>')
}

export async function launch({ port = 9333, width = 1366, height = 900 } = {}) {
  const profile = mkdtempSync(join(tmpdir(), 'e2e_edge_'))
  const proc = spawn(
    findEdge(),
    ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', `--user-data-dir=${profile}`, `--remote-debugging-port=${port}`, `--window-size=${width},${height}`, 'about:blank'],
    { stdio: 'ignore' },
  )
  let version
  for (let i = 0; i < 120 && !version; i += 1) {
    try {
      version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json()
    } catch {
      await sleep(150)
    }
  }
  if (!version) {
    proc.kill()
    throw new Error('Edge did not start')
  }

  const ws = new WebSocket(version.webSocketDebuggerUrl)
  await new Promise((resolve, reject) => {
    ws.onopen = resolve
    ws.onerror = () => reject(new Error('websocket failed'))
  })

  let nextId = 1
  const listeners = new Map()
  const pending = new Map()
  const events = { console: [], exceptions: [], logs: [], failed: [], responses: [] }
  const send = (method, params = {}, sessionId) =>
    new Promise((resolve, reject) => {
      const id = nextId++
      pending.set(id, { resolve, reject })
      ws.send(JSON.stringify({ id, method, params, sessionId }))
    })

  let sessionId = null
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data)
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id)
      pending.delete(msg.id)
      if (msg.error) reject(new Error(msg.error.message))
      else resolve(msg.result)
      return
    }
    if (!msg.method || msg.sessionId !== sessionId) return
    const p = msg.params
    for (const listener of listeners.get(msg.method) ?? []) listener(p)
    if (msg.method === 'Runtime.consoleAPICalled') {
      const text = p.args.map((a) => a.value ?? a.description ?? '').join(' ')
      events.console.push({ type: p.type, text: redact(text).slice(0, 400) })
    } else if (msg.method === 'Runtime.exceptionThrown') {
      events.exceptions.push(redact(p.exceptionDetails.exception?.description || p.exceptionDetails.text).slice(0, 600))
    } else if (msg.method === 'Log.entryAdded') {
      events.logs.push({ level: p.entry.level, text: redact(p.entry.text).slice(0, 300), url: redact(p.entry.url) })
    } else if (msg.method === 'Network.loadingFailed') {
      events.failed.push({ error: p.errorText, canceled: Boolean(p.canceled), type: p.type })
    } else if (msg.method === 'Network.responseReceived') {
      events.responses.push({ url: redact(p.response.url), status: p.response.status, mime: p.response.mimeType, type: p.type })
    }
  }

  const { targetId } = await send('Target.createTarget', { url: 'about:blank' })
  sessionId = (await send('Target.attachToTarget', { targetId, flatten: true })).sessionId
  const page = (method, params) => send(method, params, sessionId)
  for (const domain of ['Page', 'Runtime', 'Network', 'Log']) await page(`${domain}.enable`)

  const api = {
    events,
    page,
    on(method, listener) {
      if (!listeners.has(method)) listeners.set(method, [])
      listeners.get(method).push(listener)
    },
    async goto(url) {
      await page('Page.navigate', { url })
      await sleep(300)
    },
    async eval(expression) {
      const result = await page('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
      if (result.exceptionDetails) {
        throw new Error(`eval failed: ${redact(result.exceptionDetails.exception?.description || result.exceptionDetails.text)}`)
      }
      return result.result.value
    },
    async waitFor(expression, { timeout = 20_000, label = expression } = {}) {
      const started = Date.now()
      let last
      while (Date.now() - started < timeout) {
        try {
          last = await api.eval(expression)
          if (last) return last
        } catch (error) {
          last = error.message
        }
        await sleep(150)
      }
      throw new Error(`timed out waiting for: ${label} (last: ${JSON.stringify(last)?.slice(0, 200)})`)
    },
    async viewport(w, h, mobile = false) {
      await page('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile })
      await sleep(250)
    },
    async screenshot(name, { fullPage = false } = {}) {
      const { data } = await page('Page.captureScreenshot', { format: 'png', captureBeyondViewport: fullPage })
      const file = join(SHOTS, `${name}.png`)
      writeFileSync(file, Buffer.from(data, 'base64'))
      return file
    },
    async click(selector) {
      return api.eval(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.click(); return true })()`)
    },
    async type(selector, text) {
      const ok = await api.eval(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.focus(); return true })()`)
      if (!ok) return false
      await page('Input.insertText', { text })
      return true
    },
    async key(key, code = key) {
      await page('Input.dispatchKeyEvent', { type: 'keyDown', key, code, windowsVirtualKeyCode: key === 'Enter' ? 13 : 0 })
      await page('Input.dispatchKeyEvent', { type: 'keyUp', key, code, windowsVirtualKeyCode: key === 'Enter' ? 13 : 0 })
    },
    async close() {
      try {
        ws.close()
      } catch {
        // already closed
      }
      proc.kill()
      await sleep(500)
      try {
        rmSync(profile, { recursive: true, force: true })
      } catch {
        // Edge may still hold a file for a moment; the profile is in %TEMP% and harmless
      }
    },
  }
  return api
}

class SkipSignal extends Error {}

/** Collects PASS/FAIL lines and writes them to a result file. finish() returns the number of failures. */
export function reporter(name) {
  const logFile = join(OUT_DIR, 'results', `${name}.txt`)
  mkdirSync(join(OUT_DIR, 'results'), { recursive: true })
  const lines = []
  let failed = 0
  let skipReason = null
  return {
    check(name, ok, detail = '') {
      if (!ok) failed += 1
      lines.push(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  [${redact(detail).slice(0, 300)}]` : ''}`)
    },
    note(text) {
      lines.push(`      ${redact(text)}`)
    },
    /** The check cannot run in this situation (for example live AWS checks while signed out). Not a failure. */
    skipped(reason) {
      writeFileSync(logFile, `SKIPPED: ${reason}\n`)
      return 0
    },
    /** Stop this check without failing it: it needs something that is not available right now. */
    skip(reason) {
      throw new SkipSignal(reason)
    },
    /** Call from the catch block: a skip is recorded as a skip, anything else as a failure. */
    caught(error) {
      if (error instanceof SkipSignal) skipReason = error.message
      else this.check('script ran to the end', false, error.message)
    },
    finish() {
      if (skipReason) return this.skipped(skipReason)
      lines.push('', `${failed === 0 ? 'ALL CHECKS PASSED' : `${failed} CHECK(S) FAILED`}  (${lines.filter((l) => l.startsWith('PASS')).length} passed)`)
      writeFileSync(logFile, `${lines.join('\n')}\n`)
      return failed
    },
  }
}
