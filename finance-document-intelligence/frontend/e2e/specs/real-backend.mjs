// Real browser, REAL backend, no scripted answers, for the situation where the AWS sign-in has expired: every
// AWS-backed endpoint answers with the genuine 503 aws_credentials_unavailable and /api/health reports "degraded".
// When AWS is signed in there is no failure to observe, so this check skips itself (use live.mjs instead).
import { launch, reporter } from '../lib/cdp.mjs'

import { API, APP } from '../lib/env.mjs'
const report = reporter('real-backend')
const browser = await launch({ width: 1366, height: 900 })

const errorState = () =>
  browser.eval(`(() => ({ title: document.querySelector('.state-error h2')?.textContent.trim() ?? null, code: document.querySelector('.state-error .detail.muted')?.textContent.trim() ?? null, hint: [...document.querySelectorAll('.state-error .detail')].map((e) => e.textContent.trim()).join(' | '), retry: !!document.querySelector('.state-error .btn') }))()`)

try {
  // The real health report, as the sidebar shows it
  const health = await (await fetch(`${API}/api/health?refresh=true`)).json()
  if (health.status === 'ok') report.skip('AWS is signed in and healthy, so there is no credential failure to observe. Run the live check instead, or sign out of AWS to run this one.')
  report.note(`real /api/health: status=${health.status}; services=${JSON.stringify(Object.fromEntries(Object.entries(health.aws.services).map(([k, v]) => [k, v.status])))}`)

  await browser.goto(`${APP}/overview`)
  await browser.waitFor(`!!document.querySelector('.state-error')`, { timeout: 20_000, label: 'overview error' })
  let e = await errorState()
  report.check('Overview, real backend: expired credentials are explained', e.title === 'AWS credentials are not available' && /aws_credentials_unavailable \(HTTP 503\)/.test(e.code ?? '') && e.retry, JSON.stringify(e))
  report.check('Overview shows the backend wording and the sign-in hint', /aws login|aws sso login/.test(e.hint) && /Sign in to AWS again/.test(e.hint), e.hint.slice(0, 160))

  await browser.waitFor(`document.querySelector('.status-label') && !/Checking/.test(document.querySelector('.status-label').textContent)`, { timeout: 20_000, label: 'status chip' })
  const chip = await browser.eval(`(() => { document.querySelector('.status-details summary')?.click(); return { label: document.querySelector('.status-label').textContent.trim(), dot: [...document.querySelector('.status-dot').classList].join(' '), rows: [...document.querySelectorAll('.status-details dl > div')].map((r) => r.textContent.trim().replace(/\\s+/g, ' ')) } })()`)
  report.check('the sidebar reports the real degraded state', health.status === 'degraded' ? chip.label === 'AWS partly unavailable' && /status-warn/.test(chip.dot) : chip.label === 'AWS connected', JSON.stringify(chip))
  report.check('the sidebar details list the four AWS checks with their real result', chip.rows.length === 5 && chip.rows.some((r) => /Credentials/.test(r)) && chip.rows.some((r) => /Agent Context/.test(r)), JSON.stringify(chip.rows))
  const clip = await browser.eval(`(() => {
    const bar = document.querySelector('.sidebar').getBoundingClientRect()
    const status = document.querySelector('.status')
    const offenders = [...document.querySelectorAll('.sidebar *')].filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && (r.right > bar.right + 0.5 || r.left < bar.left - 0.5) }).map((el) => el.className || el.tagName)
    return { offenders, scrolls: status.scrollWidth > status.clientWidth + 1, sidebarRight: Math.round(bar.right) }
  })()`)
  report.check('with the details open and a service failing, nothing in the sidebar runs past its edge', clip.offenders.length === 0 && !clip.scrolls, JSON.stringify(clip))
  await browser.screenshot('real_overview')

  await browser.goto(`${APP}/documents`)
  await browser.waitFor(`!!document.querySelector('.state-error')`, { timeout: 20_000, label: 'documents error' })
  e = await errorState()
  report.check('Documents, real backend: expired credentials are explained', e.title === 'AWS credentials are not available' && e.retry, JSON.stringify(e))

  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`!!document.querySelector('.state-error')`, { timeout: 30_000, label: 'graph error' })
  e = await errorState()
  report.check('Knowledge Graph, real backend: expired credentials are explained', e.title === 'AWS credentials are not available' && e.retry, JSON.stringify(e))
  report.check('the graph screen shows no canvas when there is nothing to draw', (await browser.eval(`document.querySelectorAll('.react-flow__node').length`)) === 0)

  await browser.goto(`${APP}/assistant`)
  await browser.waitFor(`!!document.querySelector('.chat-welcome .chip')`, { label: 'assistant' })
  await browser.eval(`document.querySelector('.chat-welcome .chip').click()`)
  await browser.waitFor(`!!document.querySelector('.bubble-assistant .banner-danger')`, { timeout: 60_000, label: 'assistant error' })
  const chat = await browser.eval(`(() => ({ banner: document.querySelector('.bubble-assistant .banner-danger').textContent.trim().replace(/\\s+/g, ' '), users: document.querySelectorAll('.msg-user').length }))()`)
  report.check('Assistant, real backend: the failure appears in the chat with a retry button', /AWS credentials are not available/.test(chat.banner) && /Try again/.test(chat.banner) && chat.users === 1, chat.banner.slice(0, 160))
  const button = await browser.eval(`(() => { const b = document.querySelector('.bubble-assistant .banner-danger .btn').getBoundingClientRect(); const banner = document.querySelector('.bubble-assistant .banner-danger').getBoundingClientRect(); return { h: Math.round(b.height), w: Math.round(b.width), bannerH: Math.round(banner.height) } })()`)
  report.check('the retry button keeps its normal size inside the banner (not stretched)', button.h <= 40 && button.h < button.bannerH, JSON.stringify(button))
  await browser.click('.bubble-assistant .banner-danger .btn')
  await browser.waitFor(`!document.querySelector('.bubble-pending') && !!document.querySelector('.bubble-assistant .banner-danger')`, { timeout: 60_000, label: 'second error' })
  const again = await browser.eval(`({ users: document.querySelectorAll('.msg-user').length, errors: document.querySelectorAll('.banner-danger').length })`)
  report.check('Try again against the real backend replaces the error, it does not pile up messages', again.users === 1 && again.errors === 1, JSON.stringify(again))
  await browser.screenshot('real_assistant')

  // A real, malformed deep link: the backend refuses the id itself (400), the screen must cope
  await browser.goto(`${APP}/documents?doc=not*valid&view=pdf`)
  await browser.waitFor(`!!document.querySelector('.state-error') || !!document.querySelector('.banner')`, { timeout: 20_000 })
  report.check('a malformed document link does not crash the Documents screen', (await browser.eval(`!!document.querySelector('.sidebar')`)))

  const warnings = browser.events.console.filter((c) => c.type === 'warning')
  const reactErrors = browser.events.console.filter((c) => c.type === 'error' && /React|prop|key|hook|Warning/i.test(c.text))
  report.check('no React warnings or errors in the console', warnings.length === 0 && reactErrors.length === 0, JSON.stringify([...warnings, ...reactErrors]).slice(0, 300))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 300))
  const apiResponses = browser.events.responses.filter((r) => r.url.startsWith(`${API}/api`))
  const statuses = {}
  for (const r of apiResponses) statuses[`${r.status} ${r.url.replace('http://127.0.0.1:8000', '').split('?')[0].replace(/\/[A-Za-z0-9_-]{30,}/g, '/{id}')}`] = (statuses[`${r.status} ${r.url.replace('http://127.0.0.1:8000', '').split('?')[0].replace(/\/[A-Za-z0-9_-]{30,}/g, '/{id}')}`] || 0) + 1
  report.note('real API answers seen by the browser: ' + JSON.stringify(statuses))
  report.check('the browser reached the real backend across origins (no CORS failure)', apiResponses.length > 0 && !browser.events.failed.some((f) => !f.canceled), JSON.stringify(browser.events.failed).slice(0, 200))
} catch (err) {
  report.caught(err)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
