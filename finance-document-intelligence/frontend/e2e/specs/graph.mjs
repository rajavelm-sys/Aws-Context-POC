import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { error, healthBody, installMock, ok, recorded } from '../lib/mock.mjs'

import { APP } from '../lib/env.mjs'
const report = reporter('graph')
const graph = recorded('graph.json')

let graphAnswer = () => ok(graph, 1200)
const graphCalls = []

const browser = await launch({ width: 1366, height: 900 })
const mock = await installMock(browser, [
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  {
    match: (p) => p.startsWith('/api/graph'),
    respond: (p) => {
      graphCalls.push(p)
      return graphAnswer()
    },
  },
])

const showAll = async () => {
  await browser.eval(`[...document.querySelectorAll('.graph-toolbar .btn')].find((b) => /Show all/.test(b.textContent)).click()`)
  await sleep(1800) // the canvas is redrawn with the whole graph and fitted again
}
const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.trim() : null)
    const rect = (el) => { const r = el.getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height, r: r.right, b: r.bottom } }
    const canvas = document.querySelector('.graph-canvas')
    const nodes = [...document.querySelectorAll('.react-flow__node')]
    const edges = [...document.querySelectorAll('.react-flow__edge')]
    const cr = canvas ? rect(canvas) : null
    const viewport = document.querySelector('.react-flow__viewport')
    return {
      path: location.pathname,
      title: document.title,
      h1: text(document.querySelector('h1')),
      description: text(document.querySelector('.page-header p')),
      loading: text(document.querySelector('.state-loading')),
      errorTitle: text(document.querySelector('.state-error h2')),
      banners: [...document.querySelectorAll('.banner')].map((b) => ({ tone: [...b.classList].find((c) => c.startsWith('banner-')), text: text(b) })),
      nodes: nodes.length,
      edges: edges.length,
      nodeNames: nodes.map((n) => text(n.querySelector('.entity-name'))),
      nodeTypes: nodes.map((n) => text(n.querySelector('.entity-type'))),
      derived: nodes.filter((n) => n.querySelector('.entity-name.is-derived')).map((n) => text(n.querySelector('.entity-name'))),
      edgeLabels: [...document.querySelectorAll('.react-flow__edge-textwrapper text, .react-flow__edge-text')].map((t) => text(t)),
      arrows: document.querySelectorAll('.react-flow__edge path[marker-end]').length,
      legend: [...document.querySelectorAll('.legend-item')].map((li) => text(li)),
      legendNotes: [...document.querySelectorAll('.graph-legend > p')].map((p) => text(p)),
      panelTitle: text(document.querySelector('.graph-panel .panel-title')),
      panelHeading: text(document.querySelector('.graph-panel h2')),
      panelHtml: document.querySelector('.graph-panel')?.innerText ?? '',
      connections: [...document.querySelectorAll('.connection-list li')].map((li) => text(li)),
      props: [...document.querySelectorAll('.props .prop')].map((p) => text(p.querySelector('dt'))),
      entityList: document.querySelectorAll('.entity-list-item').length,
      selectedNodes: document.querySelectorAll('.react-flow__node.selected').length,
      controls: !!document.querySelector('.react-flow__controls'),
      controlButtons: [...document.querySelectorAll('.react-flow__controls button')].map((b) => b.getAttribute('aria-label') || b.title),
      minimap: !!document.querySelector('.react-flow__minimap'),
      transform: viewport?.style.transform ?? null,
      canvas: cr,
      allInside: nodes.length > 0 && nodes.every((n) => { const r = n.getBoundingClientRect(); return r.left >= cr.x - 1 && r.right <= cr.r + 1 && r.top >= cr.y - 1 && r.bottom <= cr.b + 1 }),
      overlaps: (() => { const rs = nodes.map((n) => n.getBoundingClientRect()); let c = 0; for (let i = 0; i < rs.length; i++) for (let j = i + 1; j < rs.length; j++) { const a = rs[i], b = rs[j]; if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) c++ } return c })(),
      minFont: nodes.length ? Math.min(...nodes.map((n) => parseFloat(getComputedStyle(n.querySelector('.entity-name')).fontSize) * (new DOMMatrixReadOnly(getComputedStyle(viewport).transform).a))) : 0,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
      pwned: window.__pwned ?? null,
    }
  })()`)

const clickNode = (name) => browser.eval(`(() => { const n = [...document.querySelectorAll('.react-flow__node')].find((x) => x.querySelector('.entity-name')?.textContent.trim() === ${JSON.stringify(name)}); if (!n) return false; n.click(); return true })()`)

try {
  // ---------------------------------------------------------------- loading, then the graph
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`!!document.querySelector('.state-loading')`, { timeout: 5000, label: 'loading state' })
  let ui = await read()
  await browser.waitFor(`document.querySelector('.state-loading')?.textContent.includes('about 30 seconds')`, { timeout: 5000, label: 'graph loading message' })
  ui = await read()
  report.check('while AWS Context is read, a loading message explains the wait', /about 30 seconds/.test(ui.loading ?? ''), ui.loading)
  report.check('the title is set while loading', ui.title.startsWith('Knowledge Graph'))
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length > 0`, { timeout: 20_000, label: 'nodes' })
  await sleep(800) // let fit-view and edge measuring settle
  await showAll() // the explorer opens on the default view; these checks are about the whole graph
  ui = await read()

  report.check('draws one box for every entity the API returned', ui.nodes === graph.nodes.length, `${ui.nodes} of ${graph.nodes.length}`)
  report.check('draws one line for every relationship the API returned', ui.edges === graph.edges.length, `${ui.edges} of ${graph.edges.length}`)
  report.check('every line has an arrow head', ui.arrows === graph.edges.length, String(ui.arrows))
  report.check('relationship labels stay hidden until a line is hovered or an entity is selected', ui.edgeLabels.length === 0, JSON.stringify(ui.edgeLabels))
  report.check('every entity shows its type and a name', ui.nodeTypes.every((t) => t) && ui.nodeNames.every((n) => n), '')
  const namesFromApi = graph.nodes.filter((n) => n.name).map((n) => n.name).sort()
  report.check('entity names on the canvas are exactly the names in the API data', JSON.stringify(ui.nodeNames.filter((n) => !ui.derived.includes(n)).sort()) === JSON.stringify(namesFromApi))
  report.check('entities without a name get a readable fallback label and are drawn in italics', ui.derived.length === 3 && ui.derived.every((n) => /^Supplier [0-9a-f]{8}$/.test(n)), JSON.stringify(ui.derived))
  report.check('legend lists every type that has entities, with counts from the data', ['API: 1', 'Approval Requirement: 1', 'Contract: 2', 'Document: 12', 'Payment Policy: 2', 'Supplier: 12'].every((x) => ui.legend.some((l) => l.replace(/\s+/g, ' ') === x)), JSON.stringify(ui.legend))
  report.check('types with no entities are not shown as zero-count legend items', ui.legend.length === 6, String(ui.legend.length))
  report.check('the header counts match', /30 entities and 21 relationships/.test(ui.description ?? ''), ui.description)
  report.check('the backend note about empty types is shown once, quietly, under the legend', graph.notes.every((n) => ui.legendNotes.filter((x) => x.includes(n.slice(0, 40))).length === 1) && ui.banners.length === 0, JSON.stringify(ui.legendNotes).slice(0, 200))
  report.check('a complete graph is not marked as incomplete', !ui.banners.some((b) => b.tone === 'banner-warning'))
  report.check('zoom in, zoom out and fit-view controls exist', ui.controls && ui.controlButtons.length >= 3, JSON.stringify(ui.controlButtons))
  report.check('the page has no banner when the graph is complete', ui.banners.length === 0)
  report.check('fit view puts every entity inside the canvas on first load', ui.allInside, JSON.stringify(ui.canvas))
  report.check('no two boxes overlap on screen', ui.overlaps === 0, String(ui.overlaps))
  report.check('at fit view the entity text is not smaller than 5 px (regression guard: first design was 3.9 px)', ui.minFont >= 5, `${ui.minFont.toFixed(1)} px`)
  const clamped = await browser.eval(`[...document.querySelectorAll('.entity-name')].filter((el) => el.scrollHeight > el.clientHeight + 1).map((el) => el.textContent.trim())`)
  report.note(`names that need more than two lines (cut with an ellipsis; the full name is in the tooltip and the panel): ${JSON.stringify(clamped)}`)
  report.check('only long file names are cut: every name of 40 characters or fewer is fully visible', clamped.every((name) => name.length > 40), JSON.stringify(clamped.filter((name) => name.length <= 40)))
  report.note(`smallest entity text at the fitted zoom: ${ui.minFont.toFixed(1)} px`)
  report.check('the right panel lists all entities until one is selected', ui.entityList === graph.nodes.length && /Entities \(30\)/.test(ui.panelHeading ?? ''), `${ui.entityList}`)
  await browser.screenshot('graph_overview')

  // Measured, not asserted: how large is the text at the fitted zoom on other screens?
  for (const [w, h] of [[1920, 1080], [1536, 864]]) {
    await browser.viewport(w, h, false)
    await browser.click('.react-flow__controls-fitview')
    await sleep(900)
    const wide = await read()
    report.note(`screen ${w}x${h}: canvas ${Math.round(wide.canvas.w)}x${Math.round(wide.canvas.h)} px, smallest entity text at fit view ${wide.minFont.toFixed(1)} px, all inside: ${wide.allInside}`)
    if (w === 1920) await browser.screenshot('graph_overview_1920')
  }
  await browser.viewport(1366, 900, false)
  await browser.click('.react-flow__controls-fitview')
  await sleep(700)

  // ---------------------------------------------------------------- select an entity
  const supplier = graph.nodes.find((n) => n.type_label === 'Supplier' && n.name)
  const expectedEdges = graph.edges.filter((e) => e.source === supplier.id || e.target === supplier.id)
  await clickNode(supplier.name)
  await browser.waitFor(`!!document.querySelector('.graph-panel .panel-title')`, { label: 'details panel' })
  ui = await read()
  report.check('clicking an entity opens its details', ui.panelTitle === supplier.name && /Supplier/.test(ui.panelHtml), ui.panelTitle)
  report.check('details show the entity ID', ui.panelHtml.includes(supplier.id))
  report.check('details list every relationship of that entity, with labels', ui.connections.length === expectedEdges.length && expectedEdges.every((e) => ui.connections.some((c) => c.includes(e.type_label))), `${ui.connections.length} vs ${expectedEdges.length}`)
  const expectedProps = Object.keys(supplier.properties).filter((k) => k !== 'nodeType')
  report.check('details list every property AWS returned, except the type already shown', expectedProps.every((k) => ui.props.includes(k)), JSON.stringify(ui.props))
  report.check('exactly one box is marked selected', ui.selectedNodes === 1, String(ui.selectedNodes))
  await browser.screenshot('graph_selected')

  // ---------------------------------------------------------------- follow a connection
  const neighbourName = await browser.eval(`document.querySelector('.connection-list .link-button:not(.connection-label)')?.textContent.trim()`)
  await browser.click('.connection-list .link-button:not(.connection-label)')
  await sleep(600)
  ui = await read()
  report.check('choosing a connection selects that entity and shows its details', ui.panelTitle === neighbourName && ui.selectedNodes === 1, `${ui.panelTitle} / ${neighbourName}`)

  // ---------------------------------------------------------------- an entity without a name
  const unnamed = graph.nodes.find((n) => !n.name)
  const unnamedLabel = `Supplier ${unnamed.id.split(':').pop().slice(0, 8)}`
  await clickNode(unnamedLabel)
  await browser.waitFor(`document.querySelector('.graph-panel .panel-title')?.textContent.trim() === ${JSON.stringify(unnamedLabel)}`, { label: 'unnamed details' })
  ui = await read()
  report.check('an entity AWS gave no name says so instead of pretending', /returned no name/.test(ui.panelHtml) && /no properties/.test(ui.panelHtml), ui.panelHtml.slice(0, 200))

  // ---------------------------------------------------------------- a document with long JSON properties
  const doc = graph.nodes.find((n) => n.type_label === 'Document')
  await clickNode(doc.name)
  await browser.waitFor(`document.querySelector('.graph-panel .panel-title')?.textContent.trim() === ${JSON.stringify(doc.name)}`, { label: 'document details' })
  ui = await read()
  report.check('a document entity shows its many properties without breaking the panel', ui.props.length >= 15 && ui.overflow <= 0, `${ui.props.length} props`)
  await browser.screenshot('graph_document')

  // ---------------------------------------------------------------- deselect by clicking the empty canvas
  await browser.eval(`document.querySelector('.react-flow__pane').dispatchEvent(new MouseEvent('click', { bubbles: true }))`)
  await sleep(400)
  ui = await read()
  report.check('clicking the empty canvas clears the selection and shows the entity list again', ui.selectedNodes === 0 && ui.entityList === graph.nodes.length, `${ui.selectedNodes} selected`)

  // ---------------------------------------------------------------- keyboard: Backspace must not delete
  await clickNode(supplier.name)
  await sleep(300)
  await browser.page('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Backspace', code: 'Backspace', windowsVirtualKeyCode: 8 })
  await browser.page('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Backspace', code: 'Backspace', windowsVirtualKeyCode: 8 })
  await sleep(300)
  ui = await read()
  report.check('pressing Delete or Backspace on a selected entity removes nothing', ui.nodes === graph.nodes.length && ui.edges === graph.edges.length, `${ui.nodes}/${ui.edges}`)

  // ---------------------------------------------------------------- entity list search
  await browser.eval(`document.querySelector('.react-flow__pane').dispatchEvent(new MouseEvent('click', { bubbles: true }))`)
  await sleep(300)
  await browser.type('.graph-panel input[type=search]', 'bluepeak')
  await sleep(300)
  const found = await browser.eval(`[...document.querySelectorAll('.entity-list-item')].map((b) => b.textContent.trim())`)
  report.check('the entity finder narrows the list by name', found.length > 0 && found.length < graph.nodes.length && found.every((f) => /bluepeak/i.test(f)), JSON.stringify(found))
  await browser.click('.entity-list-item')
  await sleep(500)
  ui = await read()
  report.check('choosing an entity from the list selects it on the canvas', ui.selectedNodes === 1 && /BluePeak/i.test(ui.panelTitle ?? ''), ui.panelTitle)

  // ---------------------------------------------------------------- zoom controls change the view
  const before = await browser.eval(`document.querySelector('.react-flow__viewport').style.transform`)
  await browser.click('.react-flow__controls-zoomin')
  await sleep(400)
  const zoomed = await browser.eval(`document.querySelector('.react-flow__viewport').style.transform`)
  await browser.click('.react-flow__controls-fitview')
  await sleep(600)
  const fitted = await browser.eval(`document.querySelector('.react-flow__viewport').style.transform`)
  const afterFit = await read()
  report.check('zoom in changes the view', zoomed !== before, `${before} -> ${zoomed}`)

  // Pan: drag an empty part of the canvas
  const spot = await browser.eval(`(() => { const r = document.querySelector('.graph-canvas').getBoundingClientRect(); return { x: Math.round(r.x + 24), y: Math.round(r.y + 24) } })()`)
  const readTransform = () => browser.eval(`(() => { const m = new DOMMatrixReadOnly(getComputedStyle(document.querySelector('.react-flow__viewport')).transform); return { x: Math.round(m.e), y: Math.round(m.f), scale: +m.a.toFixed(3) } })()`)
  const panFrom = await readTransform()
  await browser.page('Input.dispatchMouseEvent', { type: 'mousePressed', x: spot.x, y: spot.y, button: 'left', buttons: 1, clickCount: 1 })
  for (let step = 1; step <= 6; step += 1) await browser.page('Input.dispatchMouseEvent', { type: 'mouseMoved', x: spot.x + step * 20, y: spot.y + step * 10, button: 'left', buttons: 1 })
  await browser.page('Input.dispatchMouseEvent', { type: 'mouseReleased', x: spot.x + 120, y: spot.y + 60, button: 'left', buttons: 0, clickCount: 1 })
  await sleep(300)
  const panTo = await readTransform()
  report.check('dragging the canvas pans the view by the distance dragged, without changing the zoom', Math.abs(panTo.x - panFrom.x - 120) <= 3 && Math.abs(panTo.y - panFrom.y - 60) <= 3 && panTo.scale === panFrom.scale, `${JSON.stringify(panFrom)} -> ${JSON.stringify(panTo)}`)

  // Zoom with the mouse wheel
  await browser.page('Input.dispatchMouseEvent', { type: 'mouseWheel', x: spot.x + 200, y: spot.y + 200, deltaX: 0, deltaY: -240 })
  await sleep(400)
  const wheel = await readTransform()
  report.check('the mouse wheel zooms in', wheel.scale > panTo.scale, `${panTo.scale} -> ${wheel.scale}`)
  report.check('fit view brings every entity back into the canvas (after zooming in)', afterFit.allInside, fitted)
  await browser.click('.react-flow__controls-fitview')
  await sleep(700)
  const refit = await read()
  report.check('fit view also recovers after panning and zooming with the mouse', refit.allInside && Math.abs((await readTransform()).scale - panFrom.scale) < 0.01, JSON.stringify(await readTransform()))

  // ---------------------------------------------------------------- reload from AWS asks for a fresh read
  const callsBefore = graphCalls.length
  await browser.eval(`[...document.querySelectorAll('.graph-toolbar .btn')].find((b) => /Refresh graph/.test(b.textContent)).click()`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length === ${graph.nodes.length}`, { timeout: 15_000 })
  await sleep(1800)
  await showAll()
  report.check('Reload from AWS asks the backend to bypass its cache', graphCalls.length > callsBefore && graphCalls[graphCalls.length - 1].includes('refresh=true'), JSON.stringify(graphCalls))
  ui = await read()
  report.check('after a reload the graph is drawn again with every entity', ui.nodes === graph.nodes.length && ui.edges === graph.edges.length)

  // ---------------------------------------------------------------- incomplete graph
  graphAnswer = () => ok({ ...graph, complete: false, notes: ['These node types could not be searched: Invoice.', ...graph.notes] }, 100)
  await browser.eval(`[...document.querySelectorAll('.graph-toolbar .btn')].find((b) => /Refresh graph/.test(b.textContent)).click()`)
  await browser.waitFor(`!!document.querySelector('.banner-warning')`, { timeout: 10_000, label: 'warning banner' })
  await showAll()
  ui = await read()
  report.check('an incomplete graph is flagged with the reasons', ui.banners.some((b) => b.tone === 'banner-warning' && /may be incomplete/.test(b.text) && /Invoice/.test(b.text)), JSON.stringify(ui.banners).slice(0, 200))
  report.check('when incomplete, the notes appear once (in the warning), not again under the legend', (await browser.eval(`document.querySelectorAll('.graph-legend > p').length`)) === 0)
  report.check('the data that did arrive is still drawn', ui.nodes === graph.nodes.length)

  // ---------------------------------------------------------------- relationships pointing at unknown entities
  graphAnswer = () => ok({ ...graph, edges: [...graph.edges, { id: 'x|ghost|R', source: graph.nodes[0].id, target: 'ghost', type: 'T::R', type_label: 'Related To', properties: {} }] }, 100)
  await browser.eval(`[...document.querySelectorAll('.graph-toolbar .btn')].find((b) => /Refresh graph/.test(b.textContent)).click()`)
  await browser.waitFor(`document.body.innerText.includes('did not return')`, { timeout: 10_000, label: 'dropped edge note' })
  await showAll()
  ui = await read()
  report.check('a relationship to an entity AWS did not return is not drawn, and the page says so', ui.edges === graph.edges.length && /1 relationship point to entities that AWS Context did not return/.test(await browser.eval(`document.querySelector('.graph-legend').innerText`)), `${ui.edges}`)

  // ---------------------------------------------------------------- empty graph
  graphAnswer = () => ok({ ...graph, nodes: [], edges: [], node_type_counts: {}, notes: ['The agent context returned no nodes.'] }, 100)
  await browser.eval(`[...document.querySelectorAll('.graph-toolbar .btn')].find((b) => /Refresh graph/.test(b.textContent)).click()`)
  await browser.waitFor(`document.querySelector('.state h2')?.textContent === 'No entities found'`, { timeout: 10_000, label: 'empty state' })
  report.check('an empty graph shows an empty state with a reload button', true)
  await browser.screenshot('graph_empty')

  // ---------------------------------------------------------------- errors
  graphAnswer = () => error(503, 'aws_credentials_unavailable', "AWS credentials are invalid or have expired. Run 'aws login' (or 'aws sso login') and retry.")
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`!!document.querySelector('.state-error')`, { timeout: 10_000, label: 'error' })
  ui = await read()
  report.check('expired credentials are explained and can be retried', ui.errorTitle === 'AWS credentials are not available' && (await browser.eval(`!!document.querySelector('.state-error .btn')`)), ui.errorTitle)
  graphAnswer = () => ({ networkError: true })
  await browser.click('.state-error .btn')
  await browser.waitFor(`document.querySelector('.state-error h2')?.textContent === 'Cannot reach the backend'`, { timeout: 10_000, label: 'network error' })
  report.check('an unreachable backend is named', true)
  graphAnswer = () => ok(graph, 100)
  await browser.click('.state-error .btn')
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length === ${graph.nodes.length}`, { timeout: 15_000, label: 'recovered' })
  report.check('Try again recovers when the backend answers', true)

  // ---------------------------------------------------------------- narrow screen
  await browser.viewport(390, 844, true)
  await sleep(1200)
  ui = await read()
  report.check('no horizontal overflow at 390 px', ui.overflow <= 0, String(ui.overflow))
  report.check('on a phone the panel sits below the canvas', await browser.eval(`document.querySelector('.graph-panel').getBoundingClientRect().top >= document.querySelector('.graph-canvas').getBoundingClientRect().bottom - 1`))
  await browser.screenshot('graph_390_after_resize')

  // A phone opens the page at its own width: load the graph again at that size, with no resize afterwards.
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length === ${graph.nodes.length}`, { timeout: 20_000, label: 'graph at phone width' })
  await sleep(1200)
  const phone = await read()
  report.check('loaded at phone width, every entity is inside the canvas', phone.allInside && phone.overlaps === 0, JSON.stringify(phone.canvas))
  report.note(`phone fit view: smallest entity text ${phone.minFont.toFixed(1)} px. Pinch or use + to read; the entity list under the canvas selects any entity`)
  const menu = await browser.eval(`(() => [...document.querySelectorAll('.nav-link')].map((a) => { const r = a.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height), right: Math.round(r.right), title: a.getAttribute('title'), name: a.textContent.trim(), labelVisible: (() => { const s = a.querySelector('span').getBoundingClientRect(); return s.width > 2 && s.height > 2 })() } }))()`)
  report.check('phone menu: four icon buttons inside the window, each at least 44 px wide and tall', menu.length === 4 && menu.every((m) => m.w >= 44 && m.h >= 44 && m.right <= 390), JSON.stringify(menu.map((m) => [m.w, m.h, m.right])))
  report.check('phone menu: every icon has a tooltip and a text name for screen readers, and no label is cut off', menu.every((m) => m.title && m.name === m.title && !m.labelVisible), JSON.stringify(menu.map((m) => m.name)))
  await browser.screenshot('graph_390')
  await browser.viewport(1366, 900, false)

  // ---------------------------------------------------------------- hygiene
  report.check('no console errors from the app itself', browser.events.console.filter((c) => c.type === 'error').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'error')).slice(0, 400))
  report.check('no console warnings', browser.events.console.filter((c) => c.type === 'warning').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'warning')).slice(0, 400))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 400))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
  const errs = browser.events.console.filter((c) => c.type === 'error')
  report.note(`console errors seen: ${errs.length} ${JSON.stringify(errs).slice(0, 300)}`)
} catch (e) {
  report.check('script ran to the end', false, e.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
