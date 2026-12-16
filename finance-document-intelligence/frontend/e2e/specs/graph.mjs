// The Knowledge Graph screen: a force-directed network of circles, drawn from what GET /api/graph returned.
//
// The answer is the recorded answer of the live API for the current Agent Context (fixtures/graph.json). The variations below (an
// incomplete graph, an empty one, an error, one extra entity, one directional relationship) are TEST-ONLY copies of it: they exist
// only in this file and show how the screen reacts. Nothing in the application contains graph data.
//
// What is checked, in short: every entity and relationship on the canvas is one the API returned and nothing else; each line runs from
// the border of its source circle to the border of its target circle; colours follow the entity type; circles grow with their number of
// connections; names sit beside their circle without overlapping; the legend, search, filter, selection details, zoom, pan, dragging, fit,
// reset and refresh all work; and an empty graph, an incomplete one and a failed request are explained.
import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { error, healthBody, installMock, ok, recorded } from '../lib/mock.mjs'
import { APP } from '../lib/env.mjs'

const report = reporter('graph')
const graph = recorded('graph.json')
let graphAnswer = () => ok(graph, 1000)
const graphCalls = []

const browser = await launch({ width: 1600, height: 950 })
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

// ---- what the test expects, worked out from the recorded answer (never typed in) --------------------------------------------
const degree = new Map(graph.nodes.map((n) => [n.id, 0]))
for (const e of graph.edges) {
  degree.set(e.source, degree.get(e.source) + 1)
  degree.set(e.target, degree.get(e.target) + 1)
}
const typeCounts = {}
for (const n of graph.nodes) typeCounts[n.type_label] = (typeCounts[n.type_label] ?? 0) + 1
const nodeById = new Map(graph.nodes.map((n) => [n.id, n]))
const named = graph.nodes.filter((n) => n.name)
const unnamed = graph.nodes.filter((n) => !n.name)
const hub = [...graph.nodes].sort((a, b) => degree.get(b.id) - degree.get(a.id) || a.id.localeCompare(b.id))[0]
const hubEdges = graph.edges.filter((e) => e.source === hub.id || e.target === hub.id)
// The design's colours for the five main types (CSS computed colour format).
const RGB = { Document: 'rgb(139, 92, 246)', Organization: 'rgb(22, 163, 74)', Project: 'rgb(59, 130, 246)', Service: 'rgb(20, 184, 166)', Decision: 'rgb(245, 158, 11)' }

const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.trim().replace(/\\s+/g, ' ') : null)
    const rect = (el) => { const r = el.getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height, r: r.right, b: r.bottom } }
    const canvasEl = document.querySelector('.graph-canvas')
    const canvas = canvasEl ? rect(canvasEl) : null
    const viewport = document.querySelector('.react-flow__viewport')
    const nodes = [...document.querySelectorAll('.react-flow__node')].map((n) => {
      const c = n.querySelector('.entity-circle').getBoundingClientRect()
      const label = n.querySelector('.entity-name')
      const l = label.getBoundingClientRect()
      return {
        id: n.dataset.id, cls: n.className, name: text(label), title: n.querySelector('.entity-node').title, derived: label.classList.contains('is-derived'),
        colour: getComputedStyle(n.querySelector('.entity-circle')).backgroundColor, cx: c.x + c.width / 2, cy: c.y + c.height / 2, r: c.width / 2,
        labelLeft: l.left, labelCy: l.y + l.height / 2, labelFont: parseFloat(getComputedStyle(label).fontSize),
        box: { l: Math.min(c.left, l.left), r: Math.max(c.right, l.right), t: Math.min(c.top, l.top), b: Math.max(c.bottom, l.bottom) },
      }
    })
    const centre = new Map(nodes.map((n) => [n.id, n]))
    const edges = [...document.querySelectorAll('.react-flow__edge')].map((e) => {
      const path = e.querySelector('path.react-flow__edge-path')
      const total = path.getTotalLength()
      const m = path.getScreenCTM()
      const at = (len) => { const p = path.getPointAtLength(len); const q = new DOMPoint(p.x, p.y).matrixTransform(m); return { x: q.x, y: q.y } }
      return { id: e.dataset.id, start: at(0), end: at(total), mid: at(total / 2), arrow: path.hasAttribute('marker-end'), stroke: getComputedStyle(path).stroke, opacity: parseFloat(getComputedStyle(path).opacity), width: parseFloat(getComputedStyle(path).strokeWidth) }
    })
    let overlaps = 0
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) { const a = nodes[i].box, b = nodes[j].box; if (a.l < b.r - 1 && b.l < a.r - 1 && a.t < b.b - 1 && b.t < a.b - 1) overlaps++ }
    const legendEl = document.querySelector('.graph-legend')
    const legendStyle = legendEl ? getComputedStyle(legendEl) : null
    return {
      title: document.title,
      description: text(document.querySelector('.page-header p')),
      loading: text(document.querySelector('.state-loading')),
      errorTitle: text(document.querySelector('.state-error h2')),
      errorHasRetry: !!document.querySelector('.state-error .btn'),
      empty: text([...document.querySelectorAll('.graph-page .card')].find((c) => /No entities found/.test(c.textContent))),
      banners: [...document.querySelectorAll('.banner')].map((b) => ({ tone: [...b.classList].find((c) => c.startsWith('banner-')), text: text(b) })),
      notes: [...document.querySelectorAll('.graph-notes p')].map((p) => text(p)),
      nodes, edges, overlaps, canvas,
      edgeLabels: [...document.querySelectorAll('.react-flow__edge-textwrapper text, .react-flow__edge-text')].map((t) => text(t)),
      legend: [...document.querySelectorAll('.legend-toggle')].map((b) => ({ text: text(b), on: b.getAttribute('aria-pressed') === 'true', colour: getComputedStyle(b.querySelector('.legend-dot')).backgroundColor })),
      legendBox: legendEl ? rect(legendEl) : null,
      legendBg: legendStyle?.backgroundColor ?? null,
      legendShadow: legendStyle?.boxShadow ?? null,
      canvasBg: canvasEl ? getComputedStyle(canvasEl).backgroundColor : null,
      controls: [...document.querySelectorAll('.react-flow__controls button')].map((b) => b.getAttribute('aria-label') || b.title),
      minimap: !!document.querySelector('.react-flow__minimap'),
      canvasButtons: [...document.querySelectorAll('.canvas-buttons .btn')].map((b) => text(b)),
      toolbarButtons: [...document.querySelectorAll('.graph-toolbar .btn')].map((b) => text(b)),
      layoutSelect: !!document.querySelector('select[aria-label="Layout"]'),
      allInside: nodes.length > 0 && nodes.every((n) => n.box.l >= canvas.x - 1 && n.box.r <= canvas.r + 1 && n.box.t >= canvas.y - 1 && n.box.b <= canvas.b + 1),
      panelTitle: text(document.querySelector('.graph-panel .panel-title')),
      panelHeading: text(document.querySelector('.graph-panel h2')),
      panelText: document.querySelector('.graph-panel')?.innerText ?? '',
      kv: Object.fromEntries([...document.querySelectorAll('.graph-panel .kv dt')].map((dt) => [text(dt), text(dt.nextElementSibling)])),
      connections: [...document.querySelectorAll('.connection-list li')].map((li) => ({ text: text(li), arrow: !!li.querySelector('.connection-arrow svg') })),
      connected: [...document.querySelectorAll('.panel-section')].find((s) => /Connected entities/.test(s.textContent))?.querySelectorAll('.entity-list-item').length ?? 0,
      props: [...document.querySelectorAll('.props .prop')].map((p) => text(p.querySelector('dt'))),
      entityList: document.querySelectorAll('.entity-list-item').length,
      transform: viewport?.style.transform ?? null,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    }
  })()`)
const readTransform = () =>
  browser.eval(`(() => { const m = new DOMMatrixReadOnly(getComputedStyle(document.querySelector('.react-flow__viewport')).transform); return { x: Math.round(m.e), y: Math.round(m.f), scale: +m.a.toFixed(3) } })()`)
const clickNodeById = (id) => browser.eval(`document.querySelector('.react-flow__node[data-id=${JSON.stringify(id)}]').click()`)
const mouse = (type, x, y, extra = {}) => browser.page('Input.dispatchMouseEvent', { type, x, y, button: 'left', buttons: type === 'mouseReleased' || type === 'mouseMoved' ? (extra.buttons ?? 0) : 1, clickCount: 1, ...extra })
const loadGraph = async () => {
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length > 0`, { timeout: 30_000, label: 'nodes' })
  await sleep(900) // fit view and edge measuring settle
}
const near = (a, b, tolerance) => Math.abs(a - b) <= tolerance
// The label of an entity AWS gave no name: its type and the first 8 characters of the last part of its ID.
const derivedLabel = (n) => `${n.type_label} ${n.id.split(':').pop().slice(0, 8)}`
/** Wait until the entities have stopped moving (the layout settles for a moment after a drag). */
const settled = async () => {
  let last = null
  for (let i = 0; i < 40; i += 1) {
    await sleep(250)
    const now = (await read()).nodes.map((n) => [n.cx, n.cy])
    if (last && now.length === last.length && now.every(([x, y], k) => Math.abs(x - last[k][0]) < 0.4 && Math.abs(y - last[k][1]) < 0.4)) return i
    last = now
  }
  return -1
}

try {
  // ============ 1. loading, then the graph ====================================================================================
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`document.querySelector('.state-loading')?.textContent.includes('about 30 seconds')`, { timeout: 5000, label: 'loading message' })
  let ui = await read()
  report.check('while AWS Context is read, a loading message explains the wait', /about 30 seconds/.test(ui.loading ?? ''), ui.loading)
  report.check('the title is set while loading', ui.title.startsWith('Knowledge Graph'))
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length > 0`, { timeout: 20_000, label: 'nodes' })
  await sleep(900)
  ui = await read()

  // ============ 2. only what the API returned ================================================================================
  const firstLayout = ui.nodes
  report.check('draws one circle for every entity the API returned', ui.nodes.length === graph.nodes.length, `${ui.nodes.length} of ${graph.nodes.length}`)
  report.check('the circles are exactly the entities of the API: no id missing, none added', JSON.stringify(ui.nodes.map((n) => n.id).sort()) === JSON.stringify(graph.nodes.map((n) => n.id).sort()))
  report.check('draws one line for every relationship the API returned', ui.edges.length === graph.edges.length, `${ui.edges.length} of ${graph.edges.length}`)
  report.check('the lines are exactly the relationships of the API: no id missing, none added', JSON.stringify(ui.edges.map((e) => e.id).sort()) === JSON.stringify(graph.edges.map((e) => e.id).sort()))
  report.check('the header counts match the data', ui.description === `${graph.nodes.length} entities and ${graph.edges.length} relationships read from AWS Context.`, ui.description)
  report.check('the names on the canvas are the names in the API data, cut only when long', named.every((n) => { const drawn = ui.nodes.find((d) => d.id === n.id); return drawn && drawn.title === `${n.type_label}: ${n.name}` && (drawn.name === n.name || (drawn.name.endsWith('\u2026') && n.name.startsWith(drawn.name.slice(0, -1)))) }))
  report.check('an entity AWS gave no name is labelled from its type and the end of its ID, in italics', unnamed.length > 0 && unnamed.every((n) => { const drawn = ui.nodes.find((d) => d.id === n.id); return drawn.derived && drawn.name === derivedLabel(n) }), JSON.stringify(unnamed.slice(0, 2).map((n) => n.id)))
  report.check('the types are the types of the API: nothing is renamed', ui.nodes.every((n) => n.title.startsWith(`${nodeById.get(n.id).type_label}: `)))

  // each line runs from the border of its source circle to the border of its target circle
  const centreOf = new Map(ui.nodes.map((n) => [n.id, n]))
  const ends = graph.edges.every((api) => {
    const drawn = ui.edges.find((e) => e.id === api.id)
    const a = centreOf.get(api.source)
    const b = centreOf.get(api.target)
    if (!drawn || !a || !b) return false
    const fromA = Math.hypot(drawn.start.x - a.cx, drawn.start.y - a.cy)
    const toB = Math.hypot(drawn.end.x - b.cx, drawn.end.y - b.cy)
    return near(fromA, a.r, 1.5) && near(toB, b.r, 1.5)
  })
  report.check('every line starts on the border of its source entity and ends on the border of its target entity', ends)

  // ============ 3. colours, sizes, names, no overlap ===============================================================================
  report.check('every circle has the colour of its actual type (Document purple, Organization green, Project blue, Service teal, Decision orange)', ui.nodes.every((n) => { const type = nodeById.get(n.id).type_label; return RGB[type] ? n.colour === RGB[type] : true }) && Object.keys(typeCounts).every((t) => RGB[t]), JSON.stringify([...new Set(ui.nodes.map((n) => n.colour))]))
  const coloursByType = new Map()
  for (const n of ui.nodes) coloursByType.set(nodeById.get(n.id).type_label, new Set([...(coloursByType.get(nodeById.get(n.id).type_label) ?? []), n.colour]))
  report.check('every type has one colour, and no two types share it', [...coloursByType.values()].every((s) => s.size === 1) && new Set([...coloursByType.values()].map((s) => [...s][0])).size === coloursByType.size)
  const bySize = [...ui.nodes].sort((a, b) => a.r - b.r)
  report.check('circles are bigger the more connections an entity has', ui.nodes.every((a) => ui.nodes.every((b) => degree.get(a.id) <= degree.get(b.id) || a.r >= b.r - 0.01)), JSON.stringify(bySize.map((n) => [degree.get(n.id), +n.r.toFixed(1)]).slice(0, 4)))
  report.check('the best-connected entity has the biggest circle, and circle sizes really differ', centreOf.get(hub.id).r === Math.max(...ui.nodes.map((n) => n.r)) && new Set(ui.nodes.map((n) => n.r.toFixed(1))).size >= 3)
  report.check('every name is drawn beside its circle, to the right, at the height of its centre', ui.nodes.every((n) => n.labelLeft >= n.cx + n.r - 0.5 && near(n.labelCy, n.cy, 3)))
  report.check('no circle or name overlaps another', ui.overlaps === 0, String(ui.overlaps))
  report.check('every entity is inside the canvas on first load (fit to screen)', ui.allInside, JSON.stringify(ui.canvas))
  report.check('names are readable at the fitted zoom (at least 7 px)', Math.min(...ui.nodes.map((n) => n.labelFont)) * (await readTransform()).scale >= 7, `${(Math.min(...ui.nodes.map((n) => n.labelFont)) * (await readTransform()).scale).toFixed(1)} px`)
  // connected entities are nearer than unconnected ones
  const edgeKeys = new Set(graph.edges.map((e) => [e.source, e.target].sort().join('|')))
  const linkedDistances = []
  const otherDistances = []
  for (let i = 0; i < ui.nodes.length; i++) for (let j = i + 1; j < ui.nodes.length; j++) (edgeKeys.has([ui.nodes[i].id, ui.nodes[j].id].sort().join('|')) ? linkedDistances : otherDistances).push(Math.hypot(ui.nodes[i].cx - ui.nodes[j].cx, ui.nodes[i].cy - ui.nodes[j].cy))
  const mean = (list) => list.reduce((s, v) => s + v, 0) / list.length
  report.check('connected entities sit close together, unconnected ones are spread apart', mean(otherDistances) > mean(linkedDistances) * 2, `${mean(otherDistances).toFixed(0)} px apart vs ${mean(linkedDistances).toFixed(0)} px when connected`)
  report.check('the drawing is not a left-to-right flowchart: entities spread over both directions', new Set(ui.nodes.map((n) => Math.round(n.cx / 60))).size > 6 && new Set(ui.nodes.map((n) => Math.round(n.cy / 60))).size > 6)

  // ============ 4. lines: thin, grey, no arrows for undirected relationships ====================================================
  report.check('lines are thin and light grey', ui.edges.every((e) => e.width <= 1.5 && e.stroke === 'rgb(180, 185, 194)'), JSON.stringify(ui.edges.slice(0, 1)))
  report.check('no arrow is drawn: Related To and Same As have no direction', ui.edges.every((e) => !e.arrow) && graph.edges.every((e) => /RELATED_TO|SAME_AS/.test(e.type)), JSON.stringify(graph.edges.map((e) => e.type).filter((t, i, a) => a.indexOf(t) === i)))
  report.check('relationship names stay hidden until a line is hovered or an entity is selected', ui.edgeLabels.length === 0, JSON.stringify(ui.edgeLabels))
  report.check('no relationship appears twice', new Set(ui.edges.map((e) => e.id)).size === ui.edges.length)

  // ============ 5. the canvas and its furniture ===================================================================================
  report.check('the canvas background is the light AWS-like grey (#F5F5F3)', ui.canvasBg === 'rgb(245, 245, 243)', ui.canvasBg)
  report.check('the legend is a white card with a soft shadow in the bottom-left corner of the canvas', ui.legendBg === 'rgb(255, 255, 255)' && ui.legendShadow && ui.legendShadow !== 'none' && ui.legendBox.x - ui.canvas.x < 40 && ui.canvas.b - ui.legendBox.b < 40 && ui.legendBox.y > ui.canvas.y + ui.canvas.h / 2, JSON.stringify(ui.legendBox))
  report.check('the legend lists every type with its number of entities, from the data', Object.entries(typeCounts).every(([type, count]) => ui.legend.some((l) => l.text === `${type}: ${count}`)) && ui.legend.length === Object.keys(typeCounts).length, JSON.stringify(ui.legend.map((l) => l.text)))
  report.check('each legend dot has the colour of the circles of its type', ui.legend.every((l) => { const type = l.text.split(':')[0]; return !RGB[type] || l.colour === RGB[type] }))
  report.check('the biggest type is listed first', ui.legend[0].text.startsWith(Object.entries(typeCounts).sort((a, b) => b[1] - a[1])[0][0] + ':'), ui.legend[0].text)
  report.check('zoom in, zoom out and fit controls exist, and so do "Fit to screen" and "Reset layout"', ['Zoom In', 'Zoom Out', 'Fit View'].every((t) => ui.controls.some((c) => new RegExp(t, 'i').test(c))) && ui.canvasButtons.some((b) => /Fit to screen/.test(b)) && ui.canvasButtons.some((b) => /Reset layout/.test(b)), JSON.stringify([ui.controls, ui.canvasButtons]))
  report.check('there is no layout choice any more, and no minimap', !ui.layoutSelect && !ui.minimap)
  report.check('the backend notes are in a quiet "About this graph" block, not in a warning', ui.banners.length === 0 && ui.notes.length === graph.notes.length && graph.notes.every((n) => ui.notes.includes(n)), JSON.stringify(ui.notes).slice(0, 160))
  report.check('the right panel lists all entities until one is selected', ui.entityList === graph.nodes.length && ui.panelHeading === `Entities (${graph.nodes.length})`, ui.panelHeading)
  await browser.screenshot('graph_overview')

  // ============ 6. selecting an entity ===============================================================================================
  const hubApi = hub
  await clickNodeById(hubApi.id)
  await sleep(500)
  ui = await read()
  const hubDrawn = ui.nodes.find((n) => n.id === hubApi.id)
  report.check('clicking an entity opens its details: name, type and ID', ui.panelTitle === (hubApi.name ?? hubDrawn.name) && /Organization|Project|Service|Document|Decision/.test(ui.panelText) && ui.kv.Type === hubApi.type_label && ui.kv.ID === hubApi.id, JSON.stringify(ui.kv))
  report.check('the details name the ontology of the Agent Context, as the API reported it', graph.ontologies.length > 0 && ui.kv.Ontology === graph.ontologies.map((o) => o.id).join(', '), JSON.stringify([ui.kv.Ontology, graph.ontologies]))
  report.check('the selected circle has a clear blue outline, and only it', ui.nodes.filter((n) => /is-selected-node/.test(n.cls)).length === 1 && hubDrawn.cls.includes('is-selected-node'))
  const neighbourIds = new Set(hubEdges.flatMap((e) => [e.source, e.target]).filter((id) => id !== hubApi.id))
  report.check('its neighbours stay clear and every other entity fades', ui.nodes.every((n) => n.id === hubApi.id || (neighbourIds.has(n.id) ? /is-neighbour/.test(n.cls) && !/is-dim/.test(n.cls) : /is-dim/.test(n.cls))))
  const active = ui.edges.filter((e) => e.stroke === 'rgb(37, 99, 235)')
  report.check('its relationships are highlighted in blue and the others fade', active.length === hubEdges.length && ui.edges.filter((e) => e.stroke !== 'rgb(37, 99, 235)').every((e) => e.opacity < 0.3), `${active.length} of ${hubEdges.length}`)
  report.check('the names of its relationships are shown on its lines', ui.edgeLabels.length === hubEdges.length && ui.edgeLabels.every((l) => hubEdges.some((e) => e.type_label === l)), JSON.stringify(ui.edgeLabels))
  report.check('the details list every relationship, with its name and the entity at the other end', ui.connections.length === hubEdges.length && hubEdges.every((e) => { const otherId = e.source === hubApi.id ? e.target : e.source; const other = nodeById.get(otherId); return ui.connections.some((c) => c.text.includes(e.type_label) && c.text.includes(other.name ?? other.type_label)) }), JSON.stringify(ui.connections.slice(0, 2)))
  report.check('the details show the connected entities', ui.connected === neighbourIds.size, `${ui.connected} of ${neighbourIds.size}`)
  report.check('no arrow is shown in the details for a relationship without a direction', ui.connections.every((c) => !c.arrow))
  const hubProps = Object.keys(hubApi.properties).filter((k) => k !== 'nodeType' && hubApi.properties[k] !== '' && hubApi.properties[k] != null)
  report.check('the details list every property AWS returned, except the type already shown', hubProps.every((k) => ui.props.includes(k)) && ui.props.length === hubProps.length, JSON.stringify([ui.props, hubProps]))
  await browser.screenshot('graph_selected')
  // a document entity has many properties; an unnamed one says so
  const doc = graph.nodes.find((n) => n.type_label === 'Document')
  await clickNodeById(doc.id)
  await sleep(400)
  ui = await read()
  report.check('a document shows its many properties without breaking the panel', ui.props.length >= 15 && ui.overflow <= 0 && ui.kv.Type === 'Document', `${ui.props.length} properties`)
  await clickNodeById(unnamed[0].id)
  await sleep(400)
  ui = await read()
  report.check('an entity AWS gave no name says so, and says what its canonical ID means', /returned no name/.test(ui.panelText) && /canonical:/.test(ui.panelText), ui.panelText.slice(0, 160))
  // choosing a connection selects the entity at the other end
  const firstEdge = graph.edges.find((e) => e.source === hub.id || e.target === hub.id)
  await clickNodeById(hub.id)
  await sleep(300)
  const otherEnd = nodeById.get(firstEdge.source === hub.id ? firstEdge.target : firstEdge.source)
  await browser.eval(`[...document.querySelectorAll('.connection-list .link-button')].find((b) => b.textContent.trim() === ${JSON.stringify(otherEnd.name ?? derivedLabel(otherEnd))})?.click()`)
  await sleep(500)
  ui = await read()
  report.check('choosing a connected entity in the details selects it on the canvas', ui.nodes.filter((n) => /is-selected-node/.test(n.cls)).length === 1 && ui.nodes.find((n) => /is-selected-node/.test(n.cls)).id === otherEnd.id)
  await browser.eval(`document.querySelector('.react-flow__pane').click()`)
  await sleep(300)
  ui = await read()
  report.check('clicking the empty canvas clears the selection and lists all entities again', ui.nodes.every((n) => !/is-selected-node|is-dim/.test(n.cls)) && ui.entityList === graph.nodes.length)
  // a relationship can be selected too
  const sampleEdge = ui.edges[0]
  await mouse('mouseMoved', sampleEdge.mid.x, sampleEdge.mid.y)
  await sleep(300)
  ui = await read()
  report.check('hovering a line shows the name of its relationship', ui.edgeLabels.length === 1, JSON.stringify(ui.edgeLabels))
  await mouse('mousePressed', sampleEdge.mid.x, sampleEdge.mid.y)
  await mouse('mouseReleased', sampleEdge.mid.x, sampleEdge.mid.y)
  await sleep(400)
  ui = await read()
  const apiEdge = graph.edges.find((e) => e.id === sampleEdge.id)
  report.check('clicking a line shows its relationship: type, both ends and that it has no direction', ui.panelTitle === apiEdge.type_label && /relationship/i.test(ui.panelText) && /not directional/i.test(ui.panelText) && ui.panelText.includes(apiEdge.source) && ui.panelText.includes(apiEdge.target), ui.panelText.slice(0, 200))
  await browser.eval(`document.querySelector('.react-flow__pane').click()`)

  // ============ 7. search and filters ==================================================================================================
  const term = (named.find((n) => n.type_label === 'Organization')?.name ?? named[0].name).split(' ')[0].toLowerCase()
  const expectedMatches = graph.nodes.filter((n) => (n.name ?? '').toLowerCase().includes(term))
  await browser.type('.graph-toolbar input[type=search]', term)
  await sleep(700)
  ui = await read()
  report.check('searching by name highlights the matching entities and fades the others', ui.nodes.filter((n) => /is-match/.test(n.cls)).length === expectedMatches.length && ui.nodes.filter((n) => /is-faint/.test(n.cls)).length === graph.nodes.length - expectedMatches.length, `${ui.nodes.filter((n) => /is-match/.test(n.cls)).length} of ${expectedMatches.length}`)
  report.check('the search results list the same entities', (await browser.eval(`document.querySelectorAll('.search-result').length`)) === Math.min(expectedMatches.length, 8))
  await browser.key('Enter')
  await sleep(700)
  ui = await read()
  report.check('pressing Enter in the search selects the best match and opens its details', ui.nodes.some((n) => /is-selected-node/.test(n.cls)) && expectedMatches.some((n) => n.name === ui.panelTitle), ui.panelTitle)
  await browser.eval(`document.querySelector('.graph-toolbar input[type=search]').focus()`)
  for (let i = 0; i < term.length + 2; i += 1) await browser.key('Backspace')
  await browser.key('Escape')
  await browser.eval(`document.querySelector('.react-flow__pane').click()`)
  await sleep(500)
  // filter by entity type
  const pickType = (value) => browser.eval(`(() => { const el = document.querySelector('select[aria-label="Entity type filter"]'); const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set; set.call(el, ${JSON.stringify(value)}); el.dispatchEvent(new Event('change', { bubbles: true })) })()`)
  await pickType('Document')
  await sleep(1200)
  ui = await read()
  report.check('filtering by entity type draws only that type, with the relationships between them', ui.nodes.length === typeCounts.Document && ui.nodes.every((n) => nodeById.get(n.id).type_label === 'Document') && ui.edges.length === graph.edges.filter((e) => nodeById.get(e.source).type_label === 'Document' && nodeById.get(e.target).type_label === 'Document').length, `${ui.nodes.length} circles, ${ui.edges.length} lines`)
  report.check('the toolbar says how much of the graph is drawn', (await browser.eval(`document.querySelector('.toolbar-counts').textContent.replace(/\\s+/g, ' ')`)).includes(`${typeCounts.Document} of ${graph.nodes.length} entities`))
  await pickType('all')
  await sleep(1200)
  ui = await read()
  report.check('choosing "All types" brings everything back', ui.nodes.length === graph.nodes.length && ui.edges.length === graph.edges.length)
  // legend toggle
  await browser.eval(`[...document.querySelectorAll('.legend-toggle')].find((b) => b.textContent.trim().startsWith('Organization')).click()`)
  await sleep(1200)
  ui = await read()
  report.check('turning a type off in the legend hides its circles and the lines that touch them, and the legend shows it off', ui.nodes.length === graph.nodes.length - typeCounts.Organization && ui.nodes.every((n) => nodeById.get(n.id).type_label !== 'Organization') && ui.legend.find((l) => l.text.startsWith('Organization')).on === false)
  await browser.eval(`[...document.querySelectorAll('.legend-toggle')].find((b) => b.textContent.trim().startsWith('Organization')).click()`)
  await sleep(1200)
  ui = await read()
  report.check('turning it on again restores them', ui.nodes.length === graph.nodes.length && ui.edges.length === graph.edges.length)

  // ============ 8. zoom, pan, fit ======================================================================================================
  const fitted = await readTransform()
  await browser.click('.react-flow__controls-zoomin')
  await sleep(500)
  const zoomed = await readTransform()
  report.check('zoom in makes the graph bigger', zoomed.scale > fitted.scale, `${fitted.scale} -> ${zoomed.scale}`)
  await browser.click('.react-flow__controls-zoomout')
  await browser.click('.react-flow__controls-zoomout')
  await sleep(500)
  const zoomedOut = await readTransform()
  report.check('zoom out makes it smaller', zoomedOut.scale < zoomed.scale, `${zoomed.scale} -> ${zoomedOut.scale}`)
  await browser.eval(`[...document.querySelectorAll('.canvas-buttons .btn')].find((b) => /Fit to screen/.test(b.textContent)).click()`)
  await sleep(700)
  ui = await read()
  report.check('"Fit to screen" brings every entity back inside the canvas', ui.allInside && near((await readTransform()).scale, fitted.scale, 0.02), JSON.stringify(await readTransform()))
  const emptySpot = await browser.eval(`(() => { const c = document.querySelector('.graph-canvas').getBoundingClientRect(); const hits = [...document.querySelectorAll('.react-flow__node, .react-flow__edge, .legend-panel, .canvas-buttons, .react-flow__controls')]; for (let y = c.top + 6; y < c.bottom - 6; y += 10) for (let x = c.left + 6; x < c.right - 6; x += 14) { const el = document.elementFromPoint(x, y); if (el && el.closest('.react-flow__pane') && !el.closest('.react-flow__node, .react-flow__edge, .legend-panel, .canvas-buttons, .react-flow__controls')) return { x, y } } return null })()`)
  const from = await readTransform()
  await mouse('mousePressed', emptySpot.x, emptySpot.y)
  for (let step = 1; step <= 6; step += 1) await mouse('mouseMoved', emptySpot.x + step * 20, emptySpot.y + step * 10, { buttons: 1 })
  await mouse('mouseReleased', emptySpot.x + 120, emptySpot.y + 60)
  await sleep(300)
  const panned = await readTransform()
  report.check('dragging the background pans the view by the distance dragged, without changing the zoom', near(panned.x - from.x, 120, 4) && near(panned.y - from.y, 60, 4) && panned.scale === from.scale, JSON.stringify([from, panned]))
  await mouse('mouseWheel', emptySpot.x + 200, emptySpot.y + 120, { deltaX: 0, deltaY: -240 })
  await sleep(500)
  const wheel = await readTransform()
  report.check('the mouse wheel zooms in', wheel.scale > panned.scale, `${panned.scale} -> ${wheel.scale}`)
  await browser.click('.react-flow__controls-fitview')
  await sleep(700)
  ui = await read()
  report.check('fit view recovers after panning and zooming with the mouse', ui.allInside)

  // ============ 9. dragging an entity ====================================================================================================
  const before = (await read()).nodes
  const mover = before.find((n) => n.id === hub.id)
  const moverEdges = graph.edges.filter((e) => e.source === hub.id || e.target === hub.id)
  const scale = (await readTransform()).scale
  await mouse('mouseMoved', mover.cx, mover.cy, { button: 'none', buttons: 0 })
  await mouse('mousePressed', mover.cx, mover.cy)
  await mouse('mouseMoved', mover.cx + 4, mover.cy + 2, { buttons: 1 }) // a few pixels first, as a hand does: the drag starts after the threshold
  for (let step = 1; step <= 8; step += 1) await mouse('mouseMoved', mover.cx + 4 + step * 13.5, mover.cy + 2 + step * 5.75, { buttons: 1 })
  await mouse('mouseReleased', mover.cx + 112, mover.cy + 48)
  const settledAfter = await settled()
  ui = await read()
  const moved = ui.nodes.find((n) => n.id === hub.id)
  const stillScale = (await readTransform()).scale
  report.check('dragging an entity moves it with the pointer', near(moved.cx - mover.cx, 112, 8) && near(moved.cy - mover.cy, 48, 8), `${(moved.cx - mover.cx).toFixed(0)}, ${(moved.cy - mover.cy).toFixed(0)}`)
  report.check('dragging an entity does not pan or zoom the view', stillScale === scale)
  report.check('the dragged entity stays where it was dropped, also after the others have settled', near(moved.cx, mover.cx + 112, 8) && settledAfter >= 0, `settled after ${settledAfter} checks`)
  report.check('the others react: at least one other entity moved to make room or follow', ui.nodes.some((n) => n.id !== hub.id && Math.hypot(n.cx - before.find((b) => b.id === n.id).cx, n.cy - before.find((b) => b.id === n.id).cy) > 2))
  const centreAfter = new Map(ui.nodes.map((n) => [n.id, n]))
  report.check('after a drag the lines still run from border to border of the right entities', moverEdges.every((api) => { const drawn = ui.edges.find((e) => e.id === api.id); const a = centreAfter.get(api.source); const b = centreAfter.get(api.target); return near(Math.hypot(drawn.start.x - a.cx, drawn.start.y - a.cy), a.r, 1.5) && near(Math.hypot(drawn.end.x - b.cx, drawn.end.y - b.cy), b.r, 1.5) }))
  report.check('once the others have settled, nothing overlaps', ui.overlaps === 0, String(ui.overlaps))
  report.check('dragging added no entity and no relationship', ui.nodes.length === graph.nodes.length && ui.edges.length === graph.edges.length)
  await browser.screenshot('graph_dragged')
  await browser.eval(`[...document.querySelectorAll('.canvas-buttons .btn')].find((b) => /Reset layout/.test(b.textContent)).click()`)
  await sleep(1200)
  ui = await read()
  const reset = ui.nodes.find((n) => n.id === hub.id)
  const first = firstLayout.find((n) => n.id === hub.id)
  report.check('"Reset layout" puts the dragged entity back where the layout placed it', near(reset.cx, first.cx, 3) && near(reset.cy, first.cy, 3), `${(reset.cx - first.cx).toFixed(1)}, ${(reset.cy - first.cy).toFixed(1)}`)
  report.check('the layout is the same every time: after a reset every entity is where it was on first load', ui.nodes.every((n) => { const b = firstLayout.find((x) => x.id === n.id); return near(n.cx, b.cx, 3) && near(n.cy, b.cy, 3) }))

  // ============ 10. refresh loads updated data ===============================================================================================
  const callsBefore = graphCalls.length
  const extra = { id: 'organization:test-only-new-entity', name: 'Test-only New Supplier', type: 'AWS::BEDROCK_KNOWLEDGE_BASE::ORGANIZATION', type_label: 'Organization', properties: { name: 'Test-only New Supplier' } }
  graphAnswer = () => ok({ ...graph, nodes: [...graph.nodes, extra], edges: [...graph.edges, { id: 'x1', source: extra.id, target: doc.id, type: 'AWS::CONTEXT::RELATED_TO', type_label: 'Related To', properties: {} }] }, 100)
  await browser.eval(`[...document.querySelectorAll('.graph-toolbar .btn')].find((b) => /Refresh graph/.test(b.textContent)).click()`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length === ${graph.nodes.length + 1}`, { timeout: 15_000, label: 'refreshed graph' })
  await sleep(900)
  ui = await read()
  report.check('"Refresh graph" asks the backend to skip its cache', graphCalls.length > callsBefore && graphCalls[graphCalls.length - 1].includes('refresh=true'), JSON.stringify(graphCalls.slice(-2)))
  report.check('the new graph is drawn: the extra entity appears, with its relationship', ui.nodes.some((n) => n.name === extra.name) && ui.edges.length === graph.edges.length + 1 && /entities and/.test(ui.description) && ui.description.startsWith(`${graph.nodes.length + 1} entities`), ui.description)
  report.check('the refreshed drawing has no overlap and fits the canvas', ui.overlaps === 0 && ui.allInside)

  // ============ 11. a relationship in another type has an arrow ==================================================================================
  const directed = { ...graph.edges[0], type: 'AWS::CONTEXT::WORKS_FOR', type_label: 'Works For', id: 'directed-test' }
  graphAnswer = () => ok({ ...graph, edges: [directed, ...graph.edges.slice(1)] }, 100)
  await browser.eval(`[...document.querySelectorAll('.graph-toolbar .btn')].find((b) => /Refresh graph/.test(b.textContent)).click()`)
  await browser.waitFor(`!!document.querySelector('.react-flow__edge[data-id="directed-test"] path[marker-end]')`, { timeout: 15_000, label: 'arrow' })
  ui = await read()
  report.check('a relationship type that has a direction gets an arrow, and only that one', ui.edges.filter((e) => e.arrow).length === 1 && ui.edges.find((e) => e.id === 'directed-test').arrow)
  await clickNodeById(directed.source)
  await sleep(400)
  ui = await read()
  report.check('in the details, a directional relationship shows an arrow and a relationship without a direction does not', ui.connections.some((c) => c.arrow && /Works For/.test(c.text)) && ui.connections.filter((c) => !c.arrow).every((c) => !/Works For/.test(c.text)))

  // ============ 12. incomplete, dropped relationship, empty, errors ======================================================================
  graphAnswer = () => ok({ ...graph, complete: false, notes: ['These node types could not be searched: Product.', ...graph.notes] }, 100)
  await loadGraph()
  ui = await read()
  report.check('an incomplete graph is flagged with the reasons', ui.banners.some((b) => b.tone === 'banner-warning' && /may be incomplete/.test(b.text) && /Product/.test(b.text)), JSON.stringify(ui.banners))
  report.check('the data that did arrive is still drawn', ui.nodes.length === graph.nodes.length)
  graphAnswer = () => ok({ ...graph, edges: [...graph.edges, { id: 'x|ghost|R', source: graph.nodes[0].id, target: 'ghost', type: 'T::R', type_label: 'Related To', properties: {} }] }, 100)
  await loadGraph()
  ui = await read()
  report.check('a relationship to an entity AWS did not return is not drawn, and the page says so', ui.edges.length === graph.edges.length && ui.notes.some((n) => /1 relationship point to entities that AWS Context did not return/.test(n)), JSON.stringify(ui.notes))
  graphAnswer = () => ok({ ...graph, nodes: [], edges: [], node_type_counts: {}, ontologies: [], notes: ['The agent context returned no nodes.'] }, 100)
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`/No entities found/.test(document.querySelector('.graph-page')?.textContent ?? '')`, { timeout: 15_000, label: 'empty state' })
  ui = await read()
  report.check('an empty graph shows an empty state with a reload button, and draws no entity', /No entities found/.test(ui.empty ?? '') && ui.nodes.length === 0 && (await browser.eval(`!![...document.querySelectorAll('.graph-page .btn')].find((b) => /Reload from AWS/.test(b.textContent))`)))
  graphAnswer = () => error(503, 'aws_credentials_unavailable', "AWS credentials are invalid or have expired. Run 'aws login' (or 'aws sso login') and retry.")
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`!!document.querySelector('.state-error')`, { timeout: 15_000, label: 'error state' })
  ui = await read()
  report.check('expired credentials are explained and can be retried, and no entity is drawn', ui.errorTitle === 'AWS credentials are not available' && ui.errorHasRetry && ui.nodes.length === 0, ui.errorTitle)
  graphAnswer = () => ({ networkError: true })
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`!!document.querySelector('.state-error')`, { timeout: 15_000, label: 'network error' })
  ui = await read()
  report.check('an unreachable backend is named', /backend|reach|connect/i.test((await browser.eval(`document.querySelector('.state-error')?.textContent ?? ''`))) && ui.nodes.length === 0)
  graphAnswer = () => ok(graph, 100)
  await browser.eval(`document.querySelector('.state-error .btn').click()`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length === ${graph.nodes.length}`, { timeout: 20_000, label: 'recovered' })
  report.check('Try again recovers when the backend answers', true)

  // ============ 13. a phone ===============================================================================================================
  await browser.viewport(390, 844, true)
  await loadGraph()
  ui = await read()
  report.check('no horizontal overflow at 390 px', ui.overflow <= 0, String(ui.overflow))
  report.check('on a phone the details panel sits below the canvas', await browser.eval(`document.querySelector('.graph-panel').getBoundingClientRect().top >= document.querySelector('.graph-canvas').getBoundingClientRect().bottom - 2`))
  const outside = ui.nodes.filter((n) => !(n.box.l >= ui.canvas.x - 1 && n.box.r <= ui.canvas.r + 1 && n.box.t >= ui.canvas.y - 1 && n.box.b <= ui.canvas.b + 1)).map((n) => [n.name, Math.round(n.box.l), Math.round(n.box.r), Math.round(n.box.t), Math.round(n.box.b)])
  report.check('on a phone every entity is inside the canvas and nothing overlaps', ui.allInside && ui.overlaps === 0, JSON.stringify({ canvas: ui.canvas, overlaps: ui.overlaps, outside: outside.slice(0, 4) }))
  await browser.screenshot('graph_390')

  report.check('no console errors from the app itself', browser.events.console.filter((c) => c.type === 'error' && !/Failed to load resource|ERR_|status of/.test(JSON.stringify(c))).length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'error')).slice(0, 500))
  report.check('no console warnings', browser.events.console.filter((c) => c.type === 'warning').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'warning').map((c) => c.text.slice(0, 220))))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 400))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
} catch (e) {
  report.caught(e)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
