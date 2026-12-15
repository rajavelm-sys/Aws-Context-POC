import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { error, healthBody, ingestionStatusFor, installMock, isIngestionStatusPath, ok, recorded } from '../lib/mock.mjs'

import { APP } from '../lib/env.mjs'
const report = reporter('assistant')
const documents = recorded('documents.json')
const inv1 = documents.documents.find((d) => d.name.startsWith('INV-001'))
const inv2 = documents.documents.find((d) => d.name.startsWith('INV-002'))

const SUGGESTED = [
  'What is the outstanding amount for each supplier?',
  'Which invoices are overdue?',
  'What are the payment terms?',
  'Which supplier has the highest outstanding amount?',
  'What is the initial release date mentioned in the available documents?',
]

// Hostile content inside an otherwise normal answer. None of it may run, load or become a link.
const HOSTILE_ANSWER = [
  '## Outstanding by supplier',
  '',
  'The **total** is *USD 17,200.00*.',
  '',
  '| Supplier | Outstanding |',
  '|---|---:|',
  '| ABC Technologies | 15,000.00 |',
  '| BluePeak Office Supplies | 2,200.00 |',
  '',
  '- first point',
  '- second point',
  '',
  '<script>window.__pwned = "script"</script>',
  '<img src="x" onerror="window.__pwned = \'img\'">',
  '[click me](javascript:window.__pwned=\'link\')',
  '![tracker](http://localhost:5173/__tracking_pixel.png)',
  '[a safe link](https://aws.amazon.com/)',
].join('\n')

const asked = []
let ask = null
const queue = []
const next = (answer) => queue.push(answer)

const browser = await launch({ width: 1366, height: 900 })
const mock = await installMock(browser, [
  { match: isIngestionStatusPath, respond: (p) => ingestionStatusFor(p) },
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p === '/api/documents', respond: () => ok(documents) },
  { match: (p) => /^\/api\/documents\/[^/]+\/preview$/.test(p), respond: (p) => ok({ document_id: decodeURIComponent(p.split('/')[3]), url: 'http://localhost:5173/favicon.svg', expires_in_seconds: 300, expires_at: new Date().toISOString() }) },
  {
    match: (p, m) => p === '/api/assistant/ask' && m === 'POST',
    respond: (p, m, body) => {
      asked.push(body)
      return queue.length ? queue.shift() : ok({ question: body.question, answer: 'default answer', sources: [], citations: [], retrieval_status: 'answered_with_citations', message: null })
    },
  },
])
void ask

const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.trim() : null)
    const msgs = [...document.querySelectorAll('.msg')]
    return {
      path: location.pathname + location.search,
      title: document.title,
      h1: text(document.querySelector('h1')),
      welcome: !!document.querySelector('.chat-welcome'),
      chips: [...document.querySelectorAll('.chat-welcome .chip')].map((c) => text(c)),
      compactChips: [...document.querySelectorAll('.suggestions-compact .chip')].map((c) => text(c)),
      newChat: !!([...document.querySelectorAll('.page-actions .btn')].find((b) => /New chat/.test(b.textContent))),
      sendDisabled: document.querySelector('.composer-send').disabled,
      inputValue: document.querySelector('#question').value,
      maxLength: document.querySelector('#question').maxLength,
      label: text(document.querySelector('label[for=question]')),
      log: document.querySelector('.chat-log')?.getAttribute('role') + '/' + document.querySelector('.chat-log')?.getAttribute('aria-live'),
      messages: msgs.map((m) => ({ role: m.classList.contains('msg-user') ? 'user' : 'assistant', text: text(m.querySelector('.bubble')) })),
      pending: !!document.querySelector('.bubble-pending'),
      pendingText: text(document.querySelector('.bubble-pending')),
      lastAnswer: (() => { const a = [...document.querySelectorAll('.bubble-assistant')].pop(); return a ? { html: a.innerHTML, text: a.textContent.trim(), banners: [...a.querySelectorAll('.banner')].map((b) => text(b)), tables: a.querySelectorAll('.md table').length, headings: [...a.querySelectorAll('.md h3, .md h4, .md h5')].map((h) => text(h)), strong: [...a.querySelectorAll('.md strong')].map((s) => text(s)), lists: a.querySelectorAll('.md ul li').length, scripts: a.querySelectorAll('script').length, images: a.querySelectorAll('img').length, anchors: [...a.querySelectorAll('.md a')].map((x) => ({ href: x.getAttribute('href'), text: x.textContent, rel: x.rel, target: x.target })), sources: [...a.querySelectorAll('.source')].map((s) => ({ name: text(s.querySelector('.source-name')), page: text(s.querySelector('.source-page')), link: s.querySelector('a')?.getAttribute('href') ?? null, inactive: !!s.querySelector('.is-static') })), excerpts: [...a.querySelectorAll('.source-excerpt')].map((x) => ({ name: text(x.querySelector('.source-excerpt-name')), text: text(x.querySelector('p')) })), retry: !!a.querySelector('.banner .btn') } : null })(),
      pwned: window.__pwned ?? null,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
      logScrollable: (() => { const l = document.querySelector('.chat-log'); return l.scrollHeight > l.clientHeight })(),
      newestVisible: (() => { const l = document.querySelector('.chat-log'); const last = l.querySelector('.msg:last-of-type, .msg:last-child'); if (!last) return true; const a = last.getBoundingClientRect(); const b = l.getBoundingClientRect(); return a.bottom <= b.bottom + 2 })(),
    }
  })()`)

try {
  // ---------------------------------------------------------------- empty state
  await browser.goto(`${APP}/assistant`)
  await browser.waitFor(`!!document.querySelector('.chat-welcome')`, { label: 'welcome' })
  let ui = await read()
  report.check('screen is titled AI Assistant', ui.h1 === 'AI Assistant' && ui.title.startsWith('AI Assistant'), ui.title)
  report.check('shows the five required suggested questions, word for word', JSON.stringify(ui.chips) === JSON.stringify(SUGGESTED), JSON.stringify(ui.chips))
  report.check('no "New chat" button while the chat is empty', !ui.newChat)
  report.check('Send is disabled until something is typed', ui.sendDisabled)
  report.check('the question box has a label and a 2000 character limit', ui.label === 'Your question' && ui.maxLength === 2000, `${ui.label} / ${ui.maxLength}`)
  report.check('the conversation is a live log for screen readers', ui.log === 'log/polite', ui.log)
  const welcome = await browser.eval(`(() => {
    const cards = [...document.querySelectorAll('.chat-welcome .chip')].map((c) => c.getBoundingClientRect())
    const apart = (r, q) => r.right <= q.left + 1 || q.right <= r.left + 1 || r.bottom <= q.top + 1 || q.bottom <= r.top + 1
    const t = document.querySelector('.chat-thread').getBoundingClientRect()
    const l = document.querySelector('.chat-log').getBoundingClientRect()
    const send = document.querySelector('.composer-send')
    return {
      count: cards.length,
      columns: new Set(cards.map((r) => Math.round(r.left))).size,
      lastSpansBoth: cards[cards.length - 1].width > cards[0].width * 1.5,
      noOverlap: cards.every((r, i) => cards.every((q, j) => i === j || apart(r, q))),
      thread: { width: Math.round(t.width), leftGap: Math.round(t.left - l.left), rightGap: Math.round(l.right - t.right) },
      sendLabel: send.getAttribute('aria-label'),
      sendSize: Math.round(send.getBoundingClientRect().width),
      noStrip: !document.querySelector('.suggestion-strip'),
    }
  })()`)
  report.check('the starter questions are cards in two columns, and the odd one spans the full width', welcome.count === 5 && welcome.columns === 2 && welcome.lastSpansBoth && welcome.noOverlap, JSON.stringify(welcome))
  report.check('the conversation sits in one centred reading column no wider than 820 px', welcome.thread.width <= 820 && Math.abs(welcome.thread.leftGap - welcome.thread.rightGap) <= 2, JSON.stringify(welcome.thread))
  report.check('the send button is an icon button with an accessible name', welcome.sendLabel === 'Send question' && welcome.sendSize >= 36, `${welcome.sendLabel} ${welcome.sendSize}px`)
  report.check('the empty screen shows the cards only, not the suggestion row as well', welcome.noStrip)
  await browser.screenshot('assistant_empty')

  // ---------------------------------------------------------------- suggested question, hostile answer
  next(ok({
    question: SUGGESTED[0],
    answer: HOSTILE_ANSWER,
    sources: [
      { document_id: inv1.document_id, document_name: inv1.name, s3_key: inv1.s3_key, s3_uri: 's3://b/' + inv1.s3_key, page_number: 1, excerpt: 'Outstanding balance: 15,000.00 USD', score: null },
      { document_id: null, document_name: 'Some other file.pdf', s3_key: null, s3_uri: null, page_number: null, excerpt: null, score: null },
    ],
    citations: [],
    retrieval_status: 'answered_with_citations',
    message: null,
  }, 1500))
  await browser.eval(`[...document.querySelectorAll('.chat-welcome .chip')][0].click()`)
  await browser.waitFor(`!!document.querySelector('.bubble-pending')`, { timeout: 4000, label: 'pending bubble' })
  ui = await read()
  report.check('clicking a suggestion shows it as the user message immediately', ui.messages[0]?.role === 'user' && ui.messages[0].text === SUGGESTED[0], JSON.stringify(ui.messages[0]))
  report.check('a loading indicator is shown while waiting', ui.pending && /Searching your documents/.test(ui.pendingText), ui.pendingText)
  report.check('the welcome block is gone and "New chat" appears', !ui.welcome && ui.newChat)
  report.check('Send stays disabled while a question is running', ui.sendDisabled)
  await browser.waitFor(`!document.querySelector('.bubble-pending')`, { timeout: 10_000, label: 'answer' })
  ui = await read()
  report.check('the question was sent exactly as written', JSON.stringify(asked[0]) === JSON.stringify({ question: SUGGESTED[0] }), JSON.stringify(asked[0]))
  const a = ui.lastAnswer
  report.check('answer headings, bold, a table and a list are drawn as real elements', a.headings.includes('Outstanding by supplier') && a.strong.includes('total') && a.tables === 1 && a.lists === 2, JSON.stringify({ h: a.headings, s: a.strong, t: a.tables, l: a.lists }))
  report.check('a script in the answer did not run', ui.pwned === null, String(ui.pwned))
  report.check('no <script> or <img> element was created from the answer', a.scripts === 0 && a.images === 0, `${a.scripts} scripts, ${a.images} images`)
  report.check('the HTML in the answer is shown as plain text', a.text.includes('<script>window.__pwned') && a.text.includes('<img src="x"'), a.text.slice(0, 80))
  report.check('a javascript: link was not made clickable, its words are kept', !a.anchors.some((x) => /javascript/i.test(x.href)) && a.text.includes('click me'), JSON.stringify(a.anchors))
  report.check('an https link is clickable, opens in a new tab, and is marked noopener', a.anchors.length === 1 && a.anchors[0].href === 'https://aws.amazon.com/' && a.anchors[0].target === '_blank' && /noopener/.test(a.anchors[0].rel), JSON.stringify(a.anchors))
  report.check('the markdown image was never fetched', !browser.events.responses.some((r) => r.url.includes('__tracking_pixel')) && !browser.events.failed.some(() => false))
  report.check('a status with citations shows no warning', a.banners.length === 0, JSON.stringify(a.banners))
  report.check('sources are listed as compact chips with name and page; one without a document is marked inactive', a.sources.length === 2 && a.sources[0].name === inv1.name && a.sources[0].page === 'p. 1' && a.sources[1].page === null && a.sources[1].inactive && !a.sources[0].inactive, JSON.stringify(a.sources))
  report.check('the retrieved passage is kept for the one source that has one', a.excerpts.length === 1 && a.excerpts[0].name.startsWith(inv1.name) && a.excerpts[0].text === 'Outstanding balance: 15,000.00 USD', JSON.stringify(a.excerpts))
  report.check('a source with a document links to the PDF, one without does not', a.sources[0].link === `/documents?doc=${encodeURIComponent(inv1.document_id)}&view=pdf` && a.sources[1].link === null, JSON.stringify(a.sources.map((s) => s.link)))
  report.check('the suggested questions stay available above the input after the first answer', ui.compactChips.length === 5)
  report.check('the newest message is in view', ui.newestVisible)
  const design = await browser.eval(`(() => {
    const b = document.querySelector('.bubble-assistant')
    const cs = getComputedStyle(b)
    const frame = document.querySelector('.chat-thread').getBoundingClientRect()
    const chips = [...document.querySelectorAll('.suggestions-compact .chip')]
    const user = document.querySelector('.bubble-user')
    return {
      background: cs.backgroundColor,
      border: cs.borderTopWidth,
      author: b.querySelector('.msg-author')?.textContent.trim(),
      widthShare: +(b.getBoundingClientRect().width / frame.width).toFixed(2),
      sourcesHeight: Math.round(b.querySelector('.sources').getBoundingClientRect().height),
      stripOneRow: new Set(chips.map((c) => Math.round(c.getBoundingClientRect().top))).size === 1,
      userGapToEdge: Math.round(frame.right - user.getBoundingClientRect().right),
      excerptShown: b.querySelector('.source-excerpt p').checkVisibility(),
      excerptsClosed: !b.querySelector('.source-excerpts').open,
      hasDetailsMenu: !!document.querySelector('.suggest-more'),
    }
  })()`)
  report.check('the answer is not boxed (no background, no border) and is labelled "Assistant"', /rgba\(0, 0, 0, 0\)|transparent/.test(design.background) && design.border === '0px' && design.author === 'Assistant', JSON.stringify([design.background, design.border, design.author]))
  report.check('the answer uses most of the reading column, so tables have room', design.widthShare >= 0.85, String(design.widthShare))
  report.check("the user's message is aligned to the right edge of the column", design.userGapToEdge <= 2, String(design.userGapToEdge))
  report.check('two sources take at most 120 px (the old cards took about 150 px each)', design.sourcesHeight <= 120, `${design.sourcesHeight} px`)
  report.check('excerpts are folded away until asked for', design.excerptsClosed && !design.excerptShown)
  report.check('the suggested questions are one row above the input, not behind a menu', design.stripOneRow && !design.hasDetailsMenu)
  await browser.eval(`document.querySelector('.source-excerpts summary').click()`)
  await sleep(150)
  report.check('opening "Show excerpts" shows the retrieved passage', await browser.eval(`document.querySelector('.source-excerpt p').checkVisibility()`))
  await browser.eval(`document.querySelector('.source-excerpts summary').click()`)
  await browser.screenshot('assistant_answer')

  // ---------------------------------------------------------------- source link keeps the chat
  await browser.eval(`document.querySelector('.source a').click()`)
  await browser.waitFor(`location.pathname === '/documents' && !!document.querySelector('.pdf-frame')`, { label: 'document opened' })
  ui = await read().catch(() => null)
  report.check('"Open document" opens that PDF on the Documents screen', (await browser.eval('location.search')).includes('view=pdf') && (await browser.eval(`document.querySelector('.details h2')?.textContent`)) === inv1.name)
  await browser.eval(`[...document.querySelectorAll('.nav-link')].find((a) => /AI Assistant/.test(a.textContent)).click()`)
  await browser.waitFor(`location.pathname === '/assistant' && document.querySelectorAll('.msg').length >= 2`, { label: 'back in assistant' })
  ui = await read()
  report.check('the conversation is still there after visiting another screen', ui.messages.length === 2 && ui.messages[0].text === SUGGESTED[0], JSON.stringify(ui.messages.map((m) => m.role)))
  report.check('without a reload the answer is rendered once, not duplicated', asked.length === 1, String(asked.length))

  // ---------------------------------------------------------------- typed question, Enter and Shift+Enter, no citations
  next(ok({ question: 'q', answer: 'Paris is the capital of France.', sources: [], citations: [], retrieval_status: 'answered_without_citations', message: 'The answer was not grounded in the documents.' }, 300))
  await browser.type('#question', '  Capital of France?  ')
  await browser.page('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, modifiers: 8, text: '\r' })
  await browser.page('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, modifiers: 8 })
  await sleep(300)
  ui = await read()
  report.check('Shift+Enter adds a new line and does not send', asked.length === 1 && ui.inputValue.includes('\n'), JSON.stringify(ui.inputValue))
  await browser.eval(`(() => { const el = document.querySelector('#question'); const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set; setter.call(el, '  Capital of France?  '); el.dispatchEvent(new Event('input', { bubbles: true })) })()`)
  await sleep(150)
  await browser.page('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' })
  await browser.page('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 })
  await browser.waitFor(`document.querySelectorAll('.msg').length >= 4 && !document.querySelector('.bubble-pending')`, { label: 'second answer' })
  ui = await read()
  report.check('Enter sends the trimmed question and empties the box', asked.length === 2 && asked[1].question === 'Capital of France?' && ui.inputValue === '', JSON.stringify(asked[1]))
  report.check('an answer without citations carries a clear warning', ui.lastAnswer.banners.some((b) => /Not backed by your documents/.test(b) && /not grounded in the documents/.test(b)), JSON.stringify(ui.lastAnswer.banners))
  report.check('the answer text is still shown under the warning', ui.lastAnswer.text.includes('Paris is the capital of France.'))
  await browser.screenshot('assistant_uncited')

  // ---------------------------------------------------------------- nothing relevant
  next(ok({ question: 'q', answer: null, sources: [], citations: [], retrieval_status: 'no_relevant_information', message: 'No relevant information was found in the available documents.' }, 200))
  await browser.eval(`[...document.querySelectorAll('.suggestions-compact .chip')][2].click()`)
  await browser.waitFor(`document.querySelectorAll('.msg').length >= 6 && !document.querySelector('.bubble-pending')`, { label: 'third answer' })
  ui = await read()
  report.check('a suggestion used mid-conversation sends that exact question', asked.length >= 3 && asked[asked.length - 1].question === SUGGESTED[2], JSON.stringify(asked[asked.length - 1]))
  report.check('"no relevant information" shows the backend message and no empty answer', ui.lastAnswer.banners.length === 1 && /No relevant information was found/.test(ui.lastAnswer.banners[0]) && ui.lastAnswer.tables === 0, JSON.stringify(ui.lastAnswer.banners))

  // ---------------------------------------------------------------- failures and retry
  next(error(503, 'aws_credentials_unavailable', "AWS credentials are invalid or have expired. Run 'aws login' (or 'aws sso login') and retry."))
  await browser.type('#question', 'Which invoices are overdue?')
  await browser.click('.composer-send')
  await browser.waitFor(`!!document.querySelector('.bubble-assistant .banner-danger')`, { label: 'error bubble' })
  ui = await read()
  report.check('a failed question shows the cause and a retry button in the chat', /AWS credentials are not available/.test(ui.lastAnswer.banners[0]) && ui.lastAnswer.retry, JSON.stringify(ui.lastAnswer.banners))
  report.check('the failed question stays visible above the error', ui.messages.filter((m) => m.role === 'user').pop().text === 'Which invoices are overdue?')
  await browser.screenshot('assistant_error')
  const before = asked.length
  next(ok({ question: 'q', answer: 'INV-002 is described as partially paid; balance overdue.', sources: [{ document_id: inv2.document_id, document_name: inv2.name, s3_key: inv2.s3_key, s3_uri: null, page_number: 1, excerpt: 'Partially paid; balance overdue', score: null }], citations: [], retrieval_status: 'answered_with_citations', message: null }, 200))
  await browser.click('.bubble-assistant .banner-danger .btn')
  await browser.waitFor(`!document.querySelector('.banner-danger') && !document.querySelector('.bubble-pending') && document.querySelectorAll('.msg').length >= 8`, { label: 'retry answer' })
  ui = await read()
  report.check('"Try again" sends the same question once more and replaces the error', asked.length === before + 1 && asked[asked.length - 1].question === 'Which invoices are overdue?' && ui.lastAnswer.text.includes('partially paid'), JSON.stringify(asked[asked.length - 1]))
  report.check('only one user message exists for the retried question', ui.messages.filter((m) => m.role === 'user' && m.text === 'Which invoices are overdue?').length === 1)

  // Unreachable backend
  next({ networkError: true })
  await browser.type('#question', 'Will this work?')
  await browser.click('.composer-send')
  await browser.waitFor(`!!document.querySelector('.bubble-assistant .banner-danger')`, { label: 'network error bubble' })
  ui = await read()
  report.check('an unreachable backend is named in the chat', /Cannot reach the backend/.test(ui.lastAnswer.banners[0]), JSON.stringify(ui.lastAnswer.banners))

  // ---------------------------------------------------------------- slow request hint
  next(ok({ question: 'q', answer: 'Finally.', sources: [], citations: [], retrieval_status: 'answered_with_citations', message: null }, 11_500))
  await browser.type('#question', 'A slow question')
  await browser.click('.composer-send')
  await browser.waitFor(`!!document.querySelector('.bubble-pending')`)
  await browser.waitFor(`/Still working/.test(document.querySelector('.bubble-pending')?.textContent ?? '')`, { timeout: 14_000, label: 'slow hint' })
  report.check('after 10 seconds the loading bubble explains that it can take up to a minute', true)
  await browser.waitFor(`!document.querySelector('.bubble-pending')`, { timeout: 8000 })

  // ---------------------------------------------------------------- question is not lost on early answer, double send
  next(ok({ question: 'q', answer: 'ok', sources: [], citations: [], retrieval_status: 'answered_with_citations', message: null }, 800))
  const sentBefore = asked.length
  await browser.type('#question', 'Double click test')
  await browser.eval(`(() => { const b = document.querySelector('.composer-send'); b.click(); b.click(); b.click() })()`)
  await sleep(1500)
  report.check('clicking Send several times sends the question once', asked.length === sentBefore + 1, `${asked.length - sentBefore} requests`)

  // ---------------------------------------------------------------- six long sources stay compact
  const longName = (n) => `INV-00${n}_a_very_long_supplier_invoice_file_name_that_goes_on_and_on_and_on_to_test_that_it_is_cut_with_an_ellipsis.pdf`
  const sixSources = [1, 2, 3, 4, 5, 6].map((n) => ({ document_id: documents.documents[n].document_id, document_name: longName(n), s3_key: documents.documents[n].s3_key, s3_uri: null, page_number: n, excerpt: `Passage ${n}`, score: null }))
  next(ok({ question: 'q', answer: 'Here are the six documents.', sources: sixSources, citations: [], retrieval_status: 'answered_with_citations', message: null }, 100))
  await browser.type('#question', 'Show me six sources')
  await browser.click('.composer-send')
  await browser.waitFor(`!document.querySelector('.bubble-pending') && [...document.querySelectorAll('.bubble-assistant')].pop()?.querySelectorAll('.source').length === 6`, { label: 'six sources' })
  await sleep(300)
  const measureSix = () =>
    browser.eval(`(() => {
      const answer = [...document.querySelectorAll('.bubble-assistant')].pop()
      const box = answer.getBoundingClientRect()
      const names = [...answer.querySelectorAll('.source-name')]
      const log = document.querySelector('.chat-log')
      return {
        sources: answer.querySelectorAll('.source').length,
        sourcesHeight: Math.round(answer.querySelector('.sources').getBoundingClientRect().height),
        namesCut: names.every((n) => n.scrollWidth > n.clientWidth),
        chipsInside: [...answer.querySelectorAll('.source-chip')].every((c) => c.getBoundingClientRect().right <= box.right + 1),
        sideScroll: log.scrollWidth > log.clientWidth + 1,
        summary: answer.querySelector('.source-excerpts summary')?.textContent.trim(),
        titles: names.every((n) => n.closest('.source-chip').getAttribute('title')?.startsWith('Open ')),
      }
    })()`)
  const six = await measureSix()
  report.check('six sources with very long names take at most 200 px (the old cards took about 450 px)', six.sources === 6 && six.sourcesHeight <= 200, `${six.sourcesHeight} px`)
  report.check('long file names are cut with an ellipsis and stay inside the answer, with no sideways scroll', six.namesCut && six.chipsInside && !six.sideScroll, JSON.stringify(six))
  report.check('each chip has the full name in its tooltip, and one toggle covers all six excerpts', six.titles && six.summary === 'Show excerpts (6)', six.summary)
  await browser.screenshot('assistant_six_sources')

  // ---------------------------------------------------------------- narrow screen
  await browser.viewport(390, 844, true)
  await sleep(400)
  ui = await read()
  report.check('no horizontal overflow at 390 px with a long conversation', ui.overflow <= 0, String(ui.overflow))
  const phoneSix = await measureSix()
  report.check('on a phone the six long sources take at most 300 px and nothing overflows', phoneSix.sourcesHeight <= 300 && phoneSix.chipsInside && !phoneSix.sideScroll, JSON.stringify(phoneSix))
  const phone = await browser.eval(`(() => {
    const strip = document.querySelector('.suggestions-compact')
    const chips = [...strip.querySelectorAll('.chip')]
    const hint = document.querySelector('.composer-hint')
    const box = document.querySelector('.composer-box').getBoundingClientRect()
    const log = document.querySelector('.chat-log').getBoundingClientRect()
    return {
      stripScrolls: strip.scrollWidth > strip.clientWidth,
      oneRow: new Set(chips.map((c) => Math.round(c.getBoundingClientRect().top))).size === 1,
      keysHidden: getComputedStyle(document.querySelector('.hint-keys')).display === 'none',
      hintHeight: Math.round(hint.getBoundingClientRect().height),
      composerInside: box.left >= 0 && box.right <= window.innerWidth,
      logHeight: Math.round(log.height),
    }
  })()`)
  report.check('on a phone the suggestions are one scrollable row, not a tall list', phone.stripScrolls && phone.oneRow, JSON.stringify(phone))
  report.check('on a phone the hint under the input is one short line and the input fits the screen', phone.keysHidden && phone.hintHeight <= 20 && phone.composerInside, JSON.stringify(phone))
  report.check('on a phone the conversation keeps at least half of the screen height', phone.logHeight >= 400, `${phone.logHeight} px`)
  await browser.screenshot('assistant_390')
  await browser.viewport(1366, 900, false)

  // ---------------------------------------------------------------- new chat
  await browser.eval(`[...document.querySelectorAll('.page-actions .btn')].find((b) => /New chat/.test(b.textContent)).click()`)
  await sleep(300)
  ui = await read()
  report.check('"New chat" clears the conversation and shows the suggestions again', ui.welcome && ui.messages.length === 0 && ui.chips.length === 5)

  // ---------------------------------------------------------------- hygiene
  report.check('no console warnings', browser.events.console.filter((c) => c.type === 'warning').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'warning')).slice(0, 300))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 300))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
  report.check('nothing was written to browser storage', (await browser.eval(`localStorage.length + sessionStorage.length`)) === 0)
} catch (e) {
  report.check('script ran to the end', false, e.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
