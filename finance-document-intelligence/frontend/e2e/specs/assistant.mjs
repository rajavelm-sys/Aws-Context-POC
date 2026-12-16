// The AI Assistant screen: a chat where one question goes to the AWS Knowledge Base and to AWS Context, and the two answers are
// shown below it in two equal panels. The comparison API is replaced by an in-memory copy of what the backend does (it keeps
// conversations and answers the stream), so the whole screen is checked without AWS: conversations survive a reload, the old
// /compare address redirects, one failing system does not hide the other, long answers and hostile text stay inside the panel,
// and there is no rating feature anywhere.
import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { healthBody, installMock, ok, recorded } from '../lib/mock.mjs'
import { APP } from '../lib/env.mjs'

const report = reporter('assistant')
const documents = recorded('documents.json')
const inv1 = documents.documents.find((d) => d.name.startsWith('INV-001'))

const HOSTILE_ANSWER = [
  '## Outstanding by supplier',
  '',
  'The **total** is *USD 17,200.00*.',
  '',
  '<script>window.__pwned = "script"</script>',
  '<img src="x" onerror="window.__pwned = \'img\'">',
  "[click me](javascript:window.__pwned='link')",
  '[a safe link](https://aws.amazon.com/)',
].join('\n')

const row = (i) => `| Supplier number ${i} Pvt. Ltd. | INV-${1000 + i} | 2030-01-${10 + i} | USD ${i},500.00 | USD ${i},000.00 | USD 500.00 | Pending approval | A long note about this invoice that does not fit in one short cell |`
const LONG_ANSWER = [
  '## A long answer',
  ...Array.from({ length: 12 }, (_, i) => `Paragraph ${i + 1}. ${'Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor. '.repeat(5)}`),
  '',
  '| Supplier | Invoice | Due date | Total | Paid | Outstanding | Status | Notes |',
  '|---|---|---|---|---|---|---|---|',
  ...Array.from({ length: 6 }, (_, i) => row(i + 1)),
  '',
  `LONGTOKEN${'A'.repeat(220)}`,
  '',
  ...Array.from({ length: 8 }, (_, i) => `- list item ${i + 1}`),
].join('\n')

// ------------------------------------------------------------------ a small in-memory backend
const conversations = new Map() // id -> { id, title, created_at, updated_at, turns: [] }
const asked = [] // the bodies of POST /api/comparison/ask/stream
let counter = 0
let scenario = { kb: 'answer', ctx: 'answer' } // 'answer' | 'fail'
let clock = Date.parse('2030-01-01T10:00:00Z')
const stamp = () => new Date((clock += 60_000)).toISOString()

const result = (pipeline, mode, question) => {
  const base = {
    pipeline, status: 'success', answer: null, retrieval_status: 'answered_with_citations', message: null, elapsed_ms: pipeline === 'knowledge_base' ? 1840 : 5230,
    sources: [], retrieved: [], citations: [], trace: [], graph_nodes: [], graph_edges: [], document_references: [], warnings: [], error: null, history_turns_sent: 0, session_id: null,
  }
  if (mode === 'fail') {
    return { ...base, status: 'error', retrieval_status: 'error', message: 'This system did not answer.', error: { code: 'aws_timeout', message: `The ${pipeline} call timed out.`, details: {} }, elapsed_ms: 140000 }
  }
  const source = { document_id: inv1.document_id, document_name: inv1.name, s3_key: inv1.s3_key, s3_uri: 's3://b/' + inv1.s3_key, page_number: 1, excerpt: 'Outstanding balance: 15,000.00 USD', score: null }
  const text = question === 'hostile' ? HOSTILE_ANSWER : question === 'long' ? LONG_ANSWER : null
  if (pipeline === 'knowledge_base') {
    return {
      ...base,
      answer: text ?? `KB answer to: ${question}`,
      sources: [source],
      retrieved: [{ index: 0, item_type: 'chunk', cited: true, text: 'chunk text', summary: null, node_id: null, node_type: null, edge_from: null, edge_to: null, edge_type: null, aws_document_id: null, source, properties: {} }],
      citations: [{ answer_span: 'KB answer', span_start: 0, span_end: 9, references: [{ kind: 'chunk', result_index: 0, node_id: null, edge_from: null, edge_to: null, aws_document_id: null, source }] }],
      trace: [{ id: 't1', step: 'Planning', status: 'SUCCEEDED', message: 'planned', queries: ['q'], warnings: [], failures: [] }],
    }
  }
  return {
    ...base,
    answer: text ?? `Context answer to: ${question}`,
    sources: [source],
    graph_nodes: [{ id: 'n1', node_type: 'Supplier', properties: { name: 'ABC' } }, { id: 'n2', node_type: 'Invoice', properties: {} }],
    graph_edges: [{ source: 'n1', target: 'n2', type: 'ISSUED', properties: {} }],
    document_references: [{ aws_document_id: 's3://b/' + inv1.s3_key, source }],
    session_id: 'session-1',
  }
}

const summary = (c) => ({ conversation_id: c.id, title: c.title, created_at: c.created_at, updated_at: c.updated_at, turn_count: c.turns.length })

const routes = [
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p === '/api/documents', respond: () => ok(documents) },
  { match: (p, m) => p === '/api/comparison/conversations' && m === 'GET', respond: () => ok({ conversations: [...conversations.values()].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).map(summary) }) },
  {
    match: (p, m) => /^\/api\/comparison\/conversations\/[^/]+$/.test(p) && m === 'GET',
    respond: (p) => {
      const found = conversations.get(p.split('/').pop())
      return found ? ok({ conversation_id: found.id, title: found.title, created_at: found.created_at, updated_at: found.updated_at, turns: found.turns }) : { status: 404, body: { error: { code: 'not_found', message: 'Conversation not found.', details: {} } } }
    },
  },
  {
    match: (p, m) => p === '/api/comparison/ask/stream' && m === 'POST',
    respond: (p, m, body) => {
      asked.push(body)
      let conversation = body.conversation_id ? conversations.get(body.conversation_id) : null
      if (!conversation) {
        const id = `conv${(counter += 1)}`
        conversation = { id, title: body.question.slice(0, 80), created_at: stamp(), updated_at: stamp(), turns: [] }
        conversations.set(id, conversation)
      }
      const turn = {
        turn_id: `turn${(counter += 1)}`, conversation_id: conversation.id, seq: conversation.turns.length + 1, question: body.question, created_at: stamp(),
        knowledge_base: result('knowledge_base', scenario.kb, body.question), aws_context: result('aws_context', scenario.ctx, body.question),
      }
      turn.knowledge_base.history_turns_sent = conversation.turns.length
      turn.aws_context.history_turns_sent = conversation.turns.length
      conversation.turns.push(turn)
      conversation.updated_at = stamp()
      const events = [
        { event: 'turn', turn_id: turn.turn_id, conversation_id: conversation.id, seq: turn.seq, question: turn.question },
        { event: 'result', pipeline: 'knowledge_base', result: turn.knowledge_base },
        { event: 'result', pipeline: 'aws_context', result: turn.aws_context },
        { event: 'complete', turn },
      ]
      return { status: 200, raw: events.map((e) => JSON.stringify(e)).join('\n') + '\n', contentType: 'application/x-ndjson', delayMs: 250 }
    },
  },
]

const browser = await launch({ width: 1500, height: 950 })
const mock = await installMock(browser, routes)

const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.replace(/\\s+/g, ' ').trim() : null)
    const rect = (el) => { if (!el) return null; const r = el.getBoundingClientRect(); return { left: Math.round(r.left), right: Math.round(r.right), top: Math.round(r.top), bottom: Math.round(r.bottom), width: Math.round(r.width) } }
    const cards = [...document.querySelectorAll('.result-card')]
    const rects = cards.map((c) => c.getBoundingClientRect())
    const scroll = document.querySelector('.chat-scroll')
    const dock = document.querySelector('.chat-dock')
    return {
      path: location.pathname + location.search,
      title: document.title,
      h1: text(document.querySelector('h1')),
      subtitle: text(document.querySelector('.page-header p')),
      nav: [...document.querySelectorAll('.nav-link')].map((a) => text(a)),
      welcome: !!document.querySelector('.chat-welcome'),
      chips: document.querySelectorAll('.chat-welcome .chip').length,
      textareas: document.querySelectorAll('textarea').length,
      turns: [...document.querySelectorAll('.exchange')].map((t) => ({
        question: text(t.querySelector('.bubble-user')),
        bubble: rect(t.querySelector('.bubble-user')),
        cards: [...t.querySelectorAll('.result-card')].map((c) => ({
          label: text(c.querySelector('.result-label')),
          labelColour: getComputedStyle(c.querySelector('.result-label')).color,
          accent: getComputedStyle(c).borderTopColor,
          headBg: getComputedStyle(c.querySelector('.result-head')).backgroundColor,
          badge: text(c.querySelector('.badge')),
          time: text(c.querySelector('.result-time')),
          answer: text(c.querySelector('.md')),
          danger: text(c.querySelector('.banner-danger')),
          pending: !!c.querySelector('.result-pending'),
          sections: [...c.querySelectorAll('.result-details')].map((d) => ({ title: text(d.querySelector('summary')), open: d.open })),
          sourceNames: [...c.querySelectorAll('.source-name')].map((s) => text(s)),
          sourceLink: c.querySelector('.source-chip')?.getAttribute('href') ?? null,
          scripts: c.querySelectorAll('script').length,
          images: c.querySelectorAll('img').length,
          anchors: [...c.querySelectorAll('.md a')].map((a) => ({ href: a.getAttribute('href'), rel: a.rel })),
          overflow: c.scrollWidth - c.clientWidth,
          rect: rect(c),
        })),
      })),
      cardCount: cards.length,
      widths: rects.map((r) => Math.round(r.width)),
      sideBySide: cards.length >= 2 && rects[1].left > rects[0].right - 1 && Math.abs(rects[0].top - rects[1].top) < 4,
      stacked: cards.length >= 2 && Math.abs(rects[0].left - rects[1].left) < 4 && rects[1].top > rects[0].top,
      composerDisabled: document.querySelector('.compare-send').disabled,
      sendLabel: text(document.querySelector('.compare-send')),
      textareaValue: document.querySelector('#compare-question').value,
      pickerOptions: [...document.querySelectorAll('.compare-picker option')].map((o) => text(o)),
      newButton: (() => { const b = [...document.querySelectorAll('.page-actions .btn')].find((x) => /New conversation/.test(x.textContent)); return b ? { disabled: b.disabled, ...rect(b) } : null })(),
      actions: rect(document.querySelector('.page-actions')),
      header: rect(document.querySelector('.page-header')),
      stats: text(document.querySelector('.run-stats')),
      pwned: window.__pwned ?? null,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
      scroll: scroll ? { scrollHeight: scroll.scrollHeight, clientHeight: scroll.clientHeight, scrollTop: Math.round(scroll.scrollTop), scrollWidth: scroll.scrollWidth, clientWidth: scroll.clientWidth, rect: rect(scroll) } : null,
      dock: rect(dock),
      dockPosition: dock ? getComputedStyle(dock).position : null,
      viewport: { w: window.innerWidth, h: window.innerHeight },
      body: document.body.innerText,
    }
  })()`)

const ask = async (question) => {
  await browser.type('#compare-question', question)
  await browser.click('.compare-send')
}
const waitTurns = (n) => browser.waitFor(`document.querySelectorAll('.exchange').length === ${n} && !document.querySelector('.result-pending')`, { timeout: 15_000, label: `${n} turn(s)` })
const RATING_WORDS = /rate this|rating|ratings|rated|preferred answer|your preference|which answer do you prefer|stars?\b|winner|score/i

try {
  // ---------------------------------------------------------------- first visit
  await browser.goto(`${APP}/assistant`)
  await browser.waitFor(`!!document.querySelector('.chat-welcome')`, { label: 'empty assistant' })
  let ui = await read()
  report.check('the screen is titled AI Assistant, in the heading and the browser tab', ui.h1 === 'AI Assistant' && ui.title.startsWith('AI Assistant'), `${ui.h1} / ${ui.title}`)
  report.check('the subtitle says one question is compared across both systems', ui.subtitle === 'Ask one question and compare responses from AWS Knowledge Base and AWS Context.', ui.subtitle)
  report.check('the sidebar has four entries and no separate Retrieval Comparison', JSON.stringify(ui.nav) === JSON.stringify(['Overview', 'Documents', 'AI Assistant', 'Knowledge Graph']), JSON.stringify(ui.nav))
  report.check('New conversation is the rightmost control in the top-right of the page header', ui.newButton && ui.actions && ui.newButton.right >= ui.actions.right - 2 && ui.newButton.right > ui.header.left + ui.header.width * 0.6, JSON.stringify([ui.newButton, ui.header]))
  report.check('New conversation is disabled while nothing has been asked', ui.newButton?.disabled === true)
  report.check('the empty screen offers the five starter questions and one question box', ui.chips === 5 && ui.textareas === 1, String(ui.chips))
  report.check('Send to Both is disabled until something is typed', ui.composerDisabled && ui.sendLabel === 'Send to Both', ui.sendLabel)
  report.check('the question box is at the bottom of the chat and does not scroll away (sticky)', ui.dockPosition === 'sticky' && ui.dock.bottom <= ui.viewport.h && ui.dock.top > ui.scroll.rect.top, JSON.stringify([ui.dockPosition, ui.dock]))
  report.check('no rating, preference, score or winner wording anywhere on the empty screen', !RATING_WORDS.test(ui.body), '')
  await browser.screenshot('assistant_empty')

  // ---------------------------------------------------------------- keyboard: Enter sends, Shift+Enter adds a line
  await browser.type('#compare-question', 'first line')
  await browser.eval(`document.querySelector('#compare-question').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true }))`)
  await sleep(400)
  report.check('Shift+Enter does not send the question', asked.length === 0, String(asked.length))
  await browser.eval(`(() => { const t = document.querySelector('#compare-question'); const set = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set; set.call(t, 'first line\\nWhat is invoice INV-001?'); t.dispatchEvent(new Event('input', { bubbles: true })) })()`)
  await sleep(200)
  report.check('a question may have several lines', (await read()).textareaValue.includes('\n'))
  await browser.eval(`document.querySelector('#compare-question').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))`)
  await browser.waitFor(`document.querySelectorAll('.result-pending').length > 0`, { timeout: 5000, label: 'loading indicators' })
  ui = await read()
  report.check('Enter sends the question to the one comparison endpoint, as a new conversation', asked.length === 1 && asked[0].question === 'first line\nWhat is invoice INV-001?' && asked[0].conversation_id === null, JSON.stringify(asked))
  report.check('while waiting, each panel shows its own loading indicator', ui.turns.length === 1 && ui.turns[0].cards.length === 2 && ui.turns[0].cards.every((c) => c.pending), JSON.stringify(ui.turns[0]?.cards.map((c) => c.pending)))
  report.check('sending is disabled while the request is processed, and New conversation too', ui.composerDisabled && ui.newButton.disabled, `${ui.composerDisabled} ${ui.newButton?.disabled}`)
  await waitTurns(1)
  ui = await read()
  const [kb, ctx] = ui.turns[0].cards

  // ---------------------------------------------------------------- the exchange
  report.check('the question is a bubble on the right side of the chat', ui.turns[0].bubble.right >= ui.scroll.rect.right - 60 && ui.turns[0].bubble.left > ui.scroll.rect.left + ui.scroll.rect.width * 0.3, JSON.stringify([ui.turns[0].bubble, ui.scroll.rect]))
  report.check('the two answers sit below it in two panels of equal width', ui.sideBySide && Math.abs(ui.widths[0] - ui.widths[1]) <= 2 && ui.turns[0].cards[0].rect.top > ui.turns[0].bubble.bottom, JSON.stringify(ui.widths))
  report.check('left panel is the Knowledge Base answer, right panel is the AWS Context answer', kb.label === 'AWS Knowledge Base' && ctx.label === 'AWS Context' && /KB answer to: first line\s*What is invoice INV-001\?/.test(kb.answer) && /Context answer to: first line\s*What is invoice INV-001\?/.test(ctx.answer), JSON.stringify([kb.label, ctx.label]))
  report.check('Knowledge Base is blue and AWS Context is teal, in the panel border, header and label', kb.accent === 'rgb(37, 99, 235)' && ctx.accent === 'rgb(15, 118, 110)' && kb.labelColour !== ctx.labelColour && kb.headBg !== ctx.headBg, JSON.stringify([kb.accent, ctx.accent, kb.headBg, ctx.headBg]))
  report.check('each panel header shows the status and the response time in milliseconds', kb.badge === 'Answered with citations' && kb.time === '1,840 ms' && ctx.time === '5,230 ms', JSON.stringify([kb.time, ctx.time]))
  report.check('source documents and citations are collapsible and closed by default, with counts', kb.sections.some((s) => /^Source documents\s*1$/.test(s.title) && !s.open) && kb.sections.some((s) => /^Citations\s*1$/.test(s.title) && !s.open), JSON.stringify(kb.sections))
  report.check('retrieved context, the graph and the trace are hidden by default, with an option to expand', kb.sections.some((s) => /^Retrieved context/.test(s.title) && !s.open) && kb.sections.some((s) => /^Retrieval trace/.test(s.title) && !s.open) && ctx.sections.some((s) => /^Graph: 2 nodes, 1 relationship, 1 document/.test(s.title) && !s.open) && [...kb.sections, ...ctx.sections].every((s) => !s.open), JSON.stringify([kb.sections, ctx.sections]))
  report.check('source names are not shown until the section is opened', kb.sourceNames.length === 1 && (await browser.eval(`(() => { const d = document.querySelector('.result-details'); return d.open === false && d.querySelector('.source-chip').checkVisibility() === false })()`)))
  await browser.eval(`document.querySelector('.result-details > summary').click()`)
  await sleep(200)
  report.check('opening Source documents shows the document, which links to the Documents screen', (await browser.eval(`document.querySelector('.result-details[open] .source-chip')?.checkVisibility() === true`)) && /^\/documents\?doc=/.test((await read()).turns[0].cards[0].sourceLink ?? ''))
  await browser.eval(`[...document.querySelectorAll('.result-details')].find((d) => /^Retrieved context/.test(d.querySelector('summary').textContent.trim())).querySelector('summary').click()`)
  await sleep(200)
  report.check('retrieved context can be expanded', (await browser.eval(`!!document.querySelector('.retrieved-list')?.getBoundingClientRect().height`)))
  report.check('the conversation list and New conversation sit side by side in the header without overlapping', await browser.eval(`(() => { const s = document.querySelector('.compare-picker').getBoundingClientRect(), b = [...document.querySelectorAll('.page-actions .btn')].find((x) => /New conversation/.test(x.textContent)).getBoundingClientRect(); return s.right <= b.left + 1 && Math.abs(s.top - b.top) < 40 })()`))
  report.check('the URL now names the conversation, so a reload can find it', /^\/assistant\?c=conv\d+$/.test(ui.path), ui.path)
  report.check('a compact technical summary shows questions, successful and failed calls and the average time per system', /1 question/.test(ui.stats) && /AWS Knowledge Base 1 successful 0 failed avg 1,840 ms/.test(ui.stats) && /AWS Context 1 successful 0 failed avg 5,230 ms/.test(ui.stats), ui.stats)
  report.check('the summary scores nothing and names no winner', !/winner|score|better|best|rating|prefer/i.test(ui.stats))
  await browser.screenshot('assistant_answer')
  const conversationUrl = ui.path
  const firstId = conversationUrl.split('=')[1]

  // ---------------------------------------------------------------- no rating feature anywhere
  report.check('there is no rating, preference, score or winner wording anywhere in the chat', !RATING_WORDS.test(ui.body), '')
  report.check('there are no rating controls: no select, no rating form, no "Rate" or "Save ratings" button', await browser.eval(`document.querySelectorAll('.evaluation, .evaluation-table, .compare-summary, .chat-shell select').length === 0 && ![...document.querySelectorAll('button, summary')].some((b) => /rate|rating|prefer|save ratings/i.test(b.textContent))`))

  // ---------------------------------------------------------------- one system failing
  scenario = { kb: 'answer', ctx: 'fail' }
  await ask('Which supplier does it belong to?')
  await waitTurns(2)
  ui = await read()
  const [kb2, ctx2] = ui.turns[1].cards
  report.check('the follow-up goes to the same conversation', asked.length === 2 && asked[1].conversation_id === firstId, JSON.stringify(asked[1]))
  report.check('when AWS Context fails, its panel explains why', Boolean(ctx2.danger) && /timed out/.test(ctx2.danger) && ctx2.badge === 'Failed' && ctx2.answer === null, String(ctx2.danger))
  report.check('and the Knowledge Base panel still shows its answer, untouched', kb2.answer === 'KB answer to: Which supplier does it belong to?' && !kb2.danger && kb2.badge === 'Answered with citations')
  report.check('the technical summary counts the failure and leaves the failed 140 s call out of the average', /AWS Context 1 successful 1 failed avg 5,230 ms/.test(ui.stats) && /AWS Knowledge Base 2 successful 0 failed avg 1,840 ms/.test(ui.stats), ui.stats)
  await browser.screenshot('assistant_one_failed')
  scenario = { kb: 'fail', ctx: 'answer' }
  await ask('And the other way round?')
  await waitTurns(3)
  ui = await read()
  report.check('when the Knowledge Base fails, the AWS Context answer is still shown', Boolean(ui.turns[2].cards[0].danger) && ui.turns[2].cards[1].answer === 'Context answer to: And the other way round?')
  scenario = { kb: 'answer', ctx: 'answer' }

  // ---------------------------------------------------------------- hostile answer text
  await ask('hostile')
  await waitTurns(4)
  ui = await read()
  const hostile = ui.turns[3].cards[0]
  report.check('markup in an answer is drawn as text: no script, no image, nothing runs', hostile.scripts === 0 && hostile.images === 0 && ui.pwned === null, `${hostile.scripts}/${hostile.images}/${ui.pwned}`)
  report.check('a javascript: link is not a link, and an ordinary link opens safely', !hostile.anchors.some((a) => /^javascript:/i.test(a.href ?? '')) && hostile.anchors.every((a) => /noopener/.test(a.rel)), JSON.stringify(hostile.anchors))

  // ---------------------------------------------------------------- a long answer: tables, paragraphs, a very long word
  await ask('long')
  await waitTurns(5)
  await sleep(500)
  ui = await read()
  const long = ui.turns[4].cards
  const longCheck = await browser.eval(`(() => {
    const exchange = [...document.querySelectorAll('.exchange')].pop()
    const cards = [...exchange.querySelectorAll('.result-card')]
    const wrap = cards[0].querySelector('.md-table-wrap')
    return {
      table: !!wrap, tableScrollsInside: wrap ? wrap.scrollWidth > wrap.clientWidth : null,
      cardsOverflow: cards.map((c) => c.scrollWidth - c.clientWidth),
      tokenInside: (() => { const el = [...cards[0].querySelectorAll('.md p')].find((p) => p.textContent.includes('LONGTOKEN')); if (!el) return null; const r = el.getBoundingClientRect(), c = cards[0].getBoundingClientRect(); return el.scrollWidth <= el.clientWidth + 1 && r.right <= c.right + 1 })(),
      lists: cards[0].querySelectorAll('.md ul li').length,
      headings: cards[0].querySelectorAll('.md h3, .md h4, .md h5').length,
    }
  })()`)
  report.check('a long answer renders its heading, paragraphs, table and list', longCheck.table && longCheck.lists === 8 && longCheck.headings >= 1 && /Paragraph 12/.test(long[0].answer))
  report.check('a wide table scrolls inside its own box instead of widening the page or the panel', longCheck.tableScrollsInside === true && longCheck.cardsOverflow.every((o) => o <= 1) && ui.overflow <= 0, JSON.stringify(longCheck))
  report.check('a 230-character word wraps inside the panel', longCheck.tokenInside === true, JSON.stringify(longCheck.tokenInside))
  report.check('the conversation area scrolls (not the page), and the newest answer is in view', ui.scroll.scrollHeight > ui.scroll.clientHeight + 200 && ui.scroll.scrollTop > 0 && ui.scroll.scrollWidth <= ui.scroll.clientWidth + 1, JSON.stringify(ui.scroll))
  const before = (await read()).dock
  await browser.eval(`document.querySelector('.chat-scroll').scrollTop = 0`)
  await sleep(300)
  const after = (await read()).dock
  report.check('the question box stays in the same place while the conversation scrolls', before.top === after.top && before.bottom === after.bottom && after.bottom <= ui.viewport.h, JSON.stringify([before, after]))
  report.check('the two panels stay equal in width with a long answer in one of them', Math.abs(long[0].rect.width - long[1].rect.width) <= 2, JSON.stringify([long[0].rect.width, long[1].rect.width]))
  await browser.screenshot('assistant_long')
  await browser.eval(`document.querySelector('.chat-scroll').scrollTop = document.querySelector('.chat-scroll').scrollHeight`)

  // ---------------------------------------------------------------- reload restores everything
  await browser.goto(`${APP}${conversationUrl}`)
  await waitTurns(5)
  ui = await read()
  report.check('after a reload every question and both panels are restored from the saved conversation', ui.turns.length === 5 && /KB answer to: first line\s*What is invoice INV-001\?/.test(ui.turns[0].cards[0].answer) && /Context answer to: first line\s*What is invoice INV-001\?/.test(ui.turns[0].cards[1].answer) && Boolean(ui.turns[1].cards[1].danger) && Boolean(ui.turns[2].cards[0].danger))
  report.check('the technical summary is rebuilt from the saved conversation', /5 questions/.test(ui.stats) && /AWS Context 4 successful 1 failed/.test(ui.stats) && /AWS Knowledge Base 4 successful 1 failed/.test(ui.stats), ui.stats)
  report.check('opening the screen without an address restores the most recent conversation', await (async () => {
    await browser.goto(`${APP}/assistant`)
    await waitTurns(5)
    return (await read()).path.endsWith(`?c=${firstId}`)
  })())
  await ask('A follow-up after the reload')
  await waitTurns(6)
  report.check('the conversation continues after a reload with the same conversation id', asked[asked.length - 1].conversation_id === firstId, JSON.stringify(asked[asked.length - 1]))

  // ---------------------------------------------------------------- new conversation, conversation list
  await browser.eval(`[...document.querySelectorAll('.page-actions .btn')].find((b) => /New conversation/.test(b.textContent)).click()`)
  await browser.waitFor(`!!document.querySelector('.chat-welcome')`, { timeout: 8000, label: 'empty new conversation' })
  ui = await read()
  report.check('New conversation clears the chat and the summary and starts empty', ui.turns.length === 0 && ui.path === '/assistant?new=1' && ui.stats === null, ui.path)
  await ask('A brand new topic')
  await waitTurns(1)
  report.check('the first question of a new conversation carries no conversation id', asked[asked.length - 1].conversation_id === null, JSON.stringify(asked[asked.length - 1]))
  ui = await read()
  report.check('both conversations are listed, newest first', ui.pickerOptions.length === 2 && /A brand new topic/.test(ui.pickerOptions[0]) && /first line/.test(ui.pickerOptions[1]), JSON.stringify(ui.pickerOptions))
  await browser.eval(`(() => { const s = document.querySelector('.compare-picker select'); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(s, ${JSON.stringify(firstId)}); s.dispatchEvent(new Event('change', { bubbles: true })) })()`)
  await waitTurns(6)
  ui = await read()
  report.check('choosing an earlier conversation reopens all of its turns, with each system keeping its own answers', ui.turns.length === 6 && ui.path === `/assistant?c=${firstId}` && ui.turns[5].cards[0].answer === 'KB answer to: A follow-up after the reload' && ui.turns[5].cards[1].answer === 'Context answer to: A follow-up after the reload', ui.path)

  // ---------------------------------------------------------------- the old address
  await browser.goto(`${APP}/compare?c=${firstId}`)
  await waitTurns(6)
  ui = await read()
  report.check('the old /compare?c=... address redirects to the assistant and keeps the conversation', ui.path === `/assistant?c=${firstId}` && ui.turns.length === 6, ui.path)
  await browser.goto(`${APP}/assistant?c=unknown-id`)
  await browser.waitFor(`!!document.querySelector('.state-error')`, { timeout: 8000, label: 'unknown conversation' })
  report.check('an unknown conversation id says so instead of showing an empty chat', /no longer exists/.test(await browser.eval(`document.querySelector('.state-error').innerText`)))

  // ---------------------------------------------------------------- narrower screens
  await browser.viewport(820, 900, false)
  await browser.goto(`${APP}/assistant?c=${firstId}`)
  await waitTurns(6)
  ui = await read()
  report.check('on a tablet the panels are stacked, each still equal to the page width', ui.stacked && Math.abs(ui.widths[0] - ui.widths[1]) <= 2 && ui.overflow <= 0, JSON.stringify(ui.widths))
  report.check('the page header keeps the conversation list and New conversation apart on a tablet', await browser.eval(`(() => { const s = document.querySelector('.compare-picker').getBoundingClientRect(), b = [...document.querySelectorAll('.page-actions .btn')].find((x) => /New conversation/.test(x.textContent)).getBoundingClientRect(); return s.right <= b.left + 1 || s.bottom <= b.top + 1 })()`))
  await browser.viewport(390, 844, true)
  await browser.goto(`${APP}/assistant?c=${firstId}`)
  await waitTurns(6)
  ui = await read()
  report.check('on a phone there is no horizontal overflow', ui.overflow <= 0 && ui.scroll.scrollWidth <= ui.scroll.clientWidth + 1, String(ui.overflow))
  report.check('on a phone the two answers are stacked, each with its own header naming the system and the time', ui.stacked && ui.turns[0].cards.every((c) => c.label && c.time) && ui.turns[0].cards[0].label === 'AWS Knowledge Base', JSON.stringify(ui.turns[0].cards.map((c) => c.label)))
  report.check('on a phone every panel sits fully inside the screen, with a margin on both sides', ui.turns.every((t) => t.cards.every((c) => c.rect.left >= 4 && c.rect.right <= ui.viewport.w - 4)), JSON.stringify(ui.turns[0].cards.map((c) => c.rect)))
  await browser.eval(`window.scrollTo(0, 0)`)
  await sleep(300)
  const top = await read()
  await browser.eval(`window.scrollTo(0, document.documentElement.scrollHeight / 2)`)
  await sleep(300)
  const middle = await read()
  report.check('on a phone the question box is fixed to the bottom of the screen whether the page is at the top or in the middle', top.dockPosition === 'sticky' && top.dock.bottom <= top.viewport.h + 1 && top.dock.top > top.viewport.h * 0.6 && middle.dock.bottom <= middle.viewport.h + 1 && middle.dock.top > middle.viewport.h * 0.6, JSON.stringify([top.dock, middle.dock]))
  report.check('on a phone the question box is compact: a short placeholder and a single-line box', (await browser.eval(`document.querySelector('#compare-question').placeholder`)) === 'Ask a question' && middle.dock.bottom - middle.dock.top < 150, JSON.stringify(middle.dock))
  await browser.screenshot('assistant_390')

  report.check('no console errors from the app itself', browser.events.console.filter((c) => c.type === 'error').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'error')).slice(0, 400))
  report.check('no console warnings', browser.events.console.filter((c) => c.type === 'warning').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'warning')).slice(0, 400))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 400))
  report.check('the screen made no rating request and no call to the old single-answer endpoint, and every call was expected', mock.unmatched.length === 0 && !mock.seen.some((s) => /evaluation|assistant\/ask/.test(s)), JSON.stringify([mock.unmatched, mock.seen.filter((s) => /evaluation/.test(s))]))
} catch (e) {
  report.caught(e)
}
const failed = report.finish()
await browser.close()
process.exit(failed ? 1 : 0)
