// The Knowledge Graph with everything AWS Context holds: data entities, documents, ontology classes and
// properties, datatype nodes (146 entities, 219 relationships when recorded). Replays a real answer
// recorded from the live API (fixtures/graph_full.json), so it needs no AWS.
// Compares the boxes and lines on screen with the API data by ID, not only by count.
import { launch, reporter, sleep } from '../lib/cdp.mjs'
import { healthBody, installMock, ok, recorded } from '../lib/mock.mjs'
import { APP } from '../lib/env.mjs'
const report = reporter('graph-full')
const graph = recorded('graph_full.json')
const browser = await launch({ width: 1600, height: 950 })
const mock = await installMock(browser, [
  { match: (p) => p.startsWith('/api/health'), respond: () => ok(healthBody('ok')) },
  { match: (p) => p.startsWith('/api/graph'), respond: () => ok(graph, 600) },
])
const same = (a, b) => JSON.stringify([...a].sort()) === JSON.stringify([...b].sort())
const showAll = async () => {
  await browser.eval(`[...document.querySelectorAll('.graph-toolbar .btn')].find((b) => /Show all/.test(b.textContent)).click()`)
  await sleep(1800) // the canvas is redrawn with the whole graph and fitted again
}
const read = () =>
  browser.eval(`(() => {
    const text = (el) => (el ? el.textContent.trim() : null)
    const nodes = [...document.querySelectorAll('.react-flow__node')]
    const edges = [...document.querySelectorAll('.react-flow__edge')]
    const cr = document.querySelector('.graph-canvas').getBoundingClientRect()
    const rects = nodes.map((n) => n.getBoundingClientRect())
    let overlaps = 0
    for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) { const a = rects[i], b = rects[j]; if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) overlaps++ }
    return {
      description: text(document.querySelector('.page-header p')),
      banners: [...document.querySelectorAll('.banner')].map((b) => text(b)),
      nodeIds: nodes.map((n) => n.getAttribute('data-id')),
      edgeIds: edges.map((e) => e.getAttribute('data-id')),
      nodeNames: nodes.map((n) => text(n.querySelector('.entity-name'))),
      derived: nodes.filter((n) => n.querySelector('.entity-name.is-derived')).map((n) => text(n.querySelector('.entity-name'))),
      arrows: document.querySelectorAll('.react-flow__edge path[marker-end]').length,
      labels: document.querySelectorAll('.react-flow__edge-textwrapper').length,
      dim: document.querySelectorAll('.react-flow__node.is-dim').length,
      selected: document.querySelectorAll('.react-flow__node.selected').length,
      legend: [...document.querySelectorAll('.legend-item')].map((li) => text(li).replace(/\\s+/g, ' ')),
      legendColours: [...document.querySelectorAll('.legend-item .legend-dot')].map((d) => getComputedStyle(d).backgroundColor),
      panelType: text(document.querySelector('.graph-panel .panel-type')),
      panelTitle: text(document.querySelector('.graph-panel .panel-title')),
      panelHeading: text(document.querySelector('.graph-panel h2')),
      panelText: document.querySelector('.graph-panel')?.innerText ?? '',
      connections: [...document.querySelectorAll('.connection-list li')].length,
      entityList: document.querySelectorAll('.entity-list-item').length,
      scale: new DOMMatrixReadOnly(getComputedStyle(document.querySelector('.react-flow__viewport')).transform).a,
      allInside: nodes.every((n) => { const r = n.getBoundingClientRect(); return r.left >= cr.x - 1 && r.right <= cr.right + 1 && r.top >= cr.y - 1 && r.bottom <= cr.bottom + 1 }),
      overlaps,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    }
  })()`)

try {
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length > 0`, { timeout: 30_000, label: 'nodes' })
  await sleep(1500)
  await showAll() // the explorer opens on the default view (ontology schema hidden); this check is about everything
  let ui = await read()
  const apiIds = graph.nodes.map((n) => n.id)
  const apiEdgeIds = graph.edges.map((e) => e.id)

  // ------------------------------------------------------------ the data
  report.check('the recorded answer is the full graph: more than 100 entities, more than 200 relationships', graph.nodes.length > 100 && graph.edges.length > 200, `${graph.nodes.length} / ${graph.edges.length}`)
  report.check('the API entity IDs are all different', new Set(apiIds).size === apiIds.length)
  report.check('the API relationship IDs are all different', new Set(apiEdgeIds).size === apiEdgeIds.length)
  report.check('every relationship in the data has both ends in the data', graph.edges.every((e) => apiIds.includes(e.source) && apiIds.includes(e.target)))
  // ------------------------------------------------------------ the drawing equals the data
  report.check('one box for every entity, and the box IDs are exactly the API entity IDs', same(ui.nodeIds, apiIds), `${ui.nodeIds.length} boxes`)
  report.check('one line for every relationship, and the line IDs are exactly the API relationship IDs', same(ui.edgeIds, apiEdgeIds), `${ui.edgeIds.length} lines`)
  const directional = graph.edges.filter((e) => !/(^|::)(RELATED_TO|SAME_AS)$/.test(e.type ?? '') && e.type).length
  report.check('an arrow is drawn exactly on the relationships whose type has a direction (not on Related To or Same As)', ui.arrows === directional, `${ui.arrows} arrows for ${directional} directional relationships`)
  report.check('the header counts match the data', new RegExp(`${graph.nodes.length} entities and ${graph.edges.length} relationships`).test(ui.description ?? ''), ui.description)
  const types = graph.nodes.reduce((acc, n) => ((acc[n.type_label || 'Unknown'] = (acc[n.type_label || 'Unknown'] || 0) + 1), acc), {})
  report.check('the legend counts equal the entities of each type in the data (entities without a type are "Unknown")', same(ui.legend, Object.entries(types).map(([k, v]) => `${k}: ${v}`)), JSON.stringify(ui.legend))
  report.check('ontology classes, ontology properties, documents and data entities are all in the legend', ['Ontology Class', 'Ontology Property', 'Document', 'Supplier', 'Contract'].every((t) => t in types && ui.legend.some((l) => l.startsWith(t + ': '))), JSON.stringify(Object.keys(types)))
  report.check('every type in the legend has its own colour', new Set(ui.legendColours).size === Object.keys(types).length, `${new Set(ui.legendColours).size} colours for ${Object.keys(types).length} types`)
  const named = graph.nodes.filter((n) => n.name).map((n) => n.name)
  const shownMatches = (shown, full) => shown === full || (shown.endsWith('\u2026') && full.startsWith(shown.slice(0, -1)))
  report.check('entity names on the canvas are the names in the data (long ones cut, with the whole name in the tooltip)', ui.nodeIds.every((id, k) => { const api = graph.nodes.find((n) => n.id === id); return !api.name || shownMatches(ui.nodeNames[k], api.name) }) && ui.nodeIds.filter((id) => graph.nodes.find((n) => n.id === id).name).length === named.length)
  report.check('only entities AWS gave no name are drawn with a derived label', ui.derived.length === graph.nodes.filter((n) => !n.name).length, JSON.stringify(ui.derived))
  report.check('a complete graph has no warning banner', ui.banners.length === 0, JSON.stringify(ui.banners))
  const isolated = graph.nodes.filter((n) => !graph.edges.some((e) => e.source === n.id || e.target === n.id)).map((n) => n.id)
  report.check('entities without any relationship are still drawn', isolated.every((id) => ui.nodeIds.includes(id)), `${isolated.length} without relationships`)
  report.check('the right panel lists every entity until one is selected', ui.entityList === graph.nodes.length && new RegExp(`Entities \\(${graph.nodes.length}\\)`).test(ui.panelHeading ?? ''), String(ui.entityList))
  // ------------------------------------------------------------ the view
  report.check('fit view puts every entity inside the canvas', ui.allInside, `scale ${ui.scale.toFixed(3)}`)
  report.check('no two boxes overlap on screen', ui.overlaps === 0, String(ui.overlaps))
  report.check('the whole graph is drawn at a zoom that is not at the minimum, so the canvas is used', ui.scale > 0.1, ui.scale.toFixed(3))
  report.check('with this many relationships the labels are hidden when zoomed out, so they do not cover each other', ui.labels === 0, String(ui.labels))
  await browser.screenshot('graphfull_fit')
  for (let i = 0; i < 8; i += 1) {
    await browser.click('.react-flow__controls-zoomin')
    await sleep(120)
  }
  await sleep(700)
  const zoomed = await read()
  report.check('zooming in alone does not add labels: they show for the selected entity or a hovered line', zoomed.labels === 0 && zoomed.scale > ui.scale * 2, `${zoomed.labels} labels at ${zoomed.scale.toFixed(2)}`)
  await browser.click('.react-flow__controls-fitview')
  await sleep(900)
  ui = await read()
  report.check('fit view brings the whole graph back', ui.allInside && ui.labels === 0)

  // ------------------------------------------------------------ select an entity: ontology class
  const supplierClass = graph.nodes.find((n) => n.type_label === 'Ontology Class' && n.name === 'Supplier')
  const classEdges = graph.edges.filter((e) => e.source === supplierClass.id || e.target === supplierClass.id)
  const neighbours = new Set(classEdges.flatMap((e) => [e.source, e.target]))
  await browser.eval(`document.querySelector('.react-flow__node[data-id=${JSON.stringify(supplierClass.id)}]').click()`)
  await sleep(1200)
  ui = await read()
  report.check('selecting an ontology class shows its name, type and ID', ui.panelTitle === 'Supplier' && /Ontology Class/.test(ui.panelType ?? '') && ui.panelText.includes(supplierClass.id.slice(0, 20)), ui.panelTitle)
  report.check('its connections are every relationship in the data that touches it', ui.connections === classEdges.length, `${ui.connections} of ${classEdges.length}`)
  report.check('the selected entity and the entities it is connected to stay in colour; all the others fade', ui.dim === graph.nodes.length - neighbours.size, `${ui.dim} faded of ${graph.nodes.length}, ${neighbours.size} stay`)
  report.check('the relationship labels of the selected entity show, whatever the zoom', ui.labels === classEdges.length, `${ui.labels} of ${classEdges.length}`)
  await browser.screenshot('graphfull_class')

  // ------------------------------------------------------------ select a relationship
  const first = await browser.eval(`document.querySelector('.connection-list li .connection-label').textContent.trim()`)
  await browser.click('.connection-list li .connection-label')
  await sleep(600)
  ui = await read()
  const edgeNote = ui.panelText
  report.check('choosing a connection label opens the relationship details', ui.panelType === 'Relationship' && ui.panelTitle === first, `${ui.panelType} / ${ui.panelTitle}`)
  report.check('the details show the relationship type, both ends and both IDs', /rdfs:domain|rdfs:range|RELATED_TO|SAME_AS/i.test(edgeNote) && /\bFrom\b/.test(edgeNote) && /\bTo\b/.test(edgeNote) && /Source ID/.test(edgeNote) && /Target ID/.test(edgeNote), edgeNote.slice(0, 120))
  const shownIds = graph.edges.filter((e) => edgeNote.includes(e.source) && edgeNote.includes(e.target))
  report.check('the IDs shown belong to one relationship that is in the data', shownIds.length >= 1)
  report.check('only the two ends stay in colour', ui.dim === graph.nodes.length - 2, String(ui.dim))
  await browser.screenshot('graphfull_edge')
  // an end of the relationship can be opened from the details
  await browser.eval(`document.querySelector('.graph-panel dl.kv .link-button').click()`)
  await sleep(900)
  ui = await read()
  report.check('choosing an end of the relationship selects that entity', ui.selected === 1 && ui.panelType !== 'Relationship', `${ui.panelTitle}`)
  // clicking a line on the canvas
  await browser.eval(`document.querySelector('.react-flow__edge').dispatchEvent(new MouseEvent('click', { bubbles: true }))`)
  await sleep(500)
  ui = await read()
  report.check('clicking a line on the canvas opens its relationship details', ui.panelType === 'Relationship' && ui.selected === 0, ui.panelType)
  await browser.click('.graph-panel .btn-icon')
  await sleep(500)
  ui = await read()
  report.check('closing the details shows the entity list again and nothing is faded', ui.entityList === graph.nodes.length && ui.dim === 0 && ui.selected === 0, `${ui.entityList} / ${ui.dim}`)

  // ------------------------------------------------------------ an ontology property
  const props = graph.nodes.filter((n) => n.type_label === 'Ontology Property')
  const prop = props.find((n) => /\//.test(n.name ?? ''))
  report.check('ontology properties are named after the term they define, so two properties called "name" can be told apart', props.length > 90 && Boolean(prop) && new Set(props.map((n) => n.name)).size === props.length, `${props.length} properties, ${new Set(props.map((n) => n.name)).size} different names`)
  await browser.eval(`[...document.querySelectorAll('.entity-list-item')].find((b) => b.textContent.includes(${JSON.stringify(prop.name)})).click()`)
  await sleep(900)
  ui = await read()
  report.check('an ontology property opens with its own properties listed', ui.panelTitle === prop.name && /Properties\s*\(?\d+/i.test(ui.panelText), ui.panelTitle)

  // ------------------------------------------------------------ phone
  await browser.viewport(390, 844, true)
  await browser.goto(`${APP}/graph`)
  await browser.waitFor(`document.querySelectorAll('.react-flow__node').length > 0`, { timeout: 30_000 })
  await sleep(1500)
  await showAll()
  ui = await read()
  report.check('no horizontal overflow at 390 px', ui.overflow <= 0, String(ui.overflow))
  report.check('on a phone every entity is still drawn inside the canvas', ui.allInside && ui.nodeIds.length === graph.nodes.length)
  await browser.screenshot('graphfull_390')

  // ------------------------------------------------------------ hygiene
  report.check('no console errors from the app itself', browser.events.console.filter((c) => c.type === 'error').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'error')).slice(0, 400))
  report.check('no console warnings', browser.events.console.filter((c) => c.type === 'warning').length === 0, JSON.stringify(browser.events.console.filter((c) => c.type === 'warning')).slice(0, 400))
  report.check('no uncaught exceptions', browser.events.exceptions.length === 0, JSON.stringify(browser.events.exceptions).slice(0, 400))
  report.check('every API call was one the check expected', mock.unmatched.length === 0, JSON.stringify(mock.unmatched))
} catch (e) {
  report.check('script ran to the end', false, e.message)
} finally {
  await browser.close()
  process.exitCode = report.finish() ? 1 : 0
}
