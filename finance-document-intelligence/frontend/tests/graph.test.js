import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  NODE_HEIGHT,
  NODE_WIDTH,
  NOMINAL_VIEW,
  TYPE_PALETTE,
  borderPoint,
  buildGraphModel,
  connectionsOf,
  edgeGeometry,
  layoutGraph,
  nodeLabel,
  propertyEntries,
  typeColor,
  FORCE_LAYOUT_MIN_NODES,
} from '../src/lib/graph.js'

// Fictional data, used only to exercise the code. The application never contains graph data.
const node = (id, type_label, name = null, properties = {}) => ({ id, type_label, name, properties })
const edge = (source, target, type_label = 'Related To', id = `${source}|${target}|${type_label}`) => ({
  id,
  source,
  target,
  type: `T::${type_label}`,
  type_label,
  properties: {},
})

// A tiny seeded random generator so failures are reproducible.
function random(seed) {
  let state = seed >>> 0
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0
    return state / 2 ** 32
  }
}

function randomGraph(seed, nodeCount, edgeCount) {
  const next = random(seed)
  const types = ['Alpha', 'Beta', 'Gamma', 'Delta']
  const nodes = Array.from({ length: nodeCount }, (_, i) => node(`n${i}`, types[Math.floor(next() * types.length)], `Node ${i}`))
  const edges = []
  for (let i = 0; i < edgeCount; i += 1) {
    const a = Math.floor(next() * nodeCount)
    const b = Math.floor(next() * nodeCount)
    edges.push(edge(`n${a}`, `n${b}`, next() < 0.5 ? 'Related To' : 'Same As', `e${i}`))
  }
  return { nodes, edges }
}

const shuffle = (items, seed) => {
  const next = random(seed)
  const copy = [...items]
  for (let i = copy.length - 1; i > 0; i -= 1) {
    const j = Math.floor(next() * (i + 1))
    ;[copy[i], copy[j]] = [copy[j], copy[i]]
  }
  return copy
}

// ------------------------------------------------------------------------------------------
// Labels, properties
// ------------------------------------------------------------------------------------------
test('a node uses the name AWS gave it', () => {
  assert.equal(nodeLabel(node('supplier:1', 'Supplier', '  Acme Ltd ')), 'Acme Ltd')
  assert.equal(nodeLabel({ id: 'x', type_label: 'Document', name: null, properties: { name: 'file.pdf' } }), 'file.pdf')
  assert.equal(nodeLabel({ id: 'x', type_label: 'Document', name: null, properties: { title: 'A title' } }), 'A title')
})

test('a node without a name gets a label from its type and the end of its id', () => {
  assert.equal(nodeLabel(node('canonical:3cc86d14bb839d73e90db772c99807b8', 'Supplier')), 'Supplier 3cc86d14')
  // No type either: the generic word "Entity" and the last segment of the id.
  assert.equal(nodeLabel(node('https://ontology.example/api:Thing', null, '')), 'Entity Thing')
})

test('property entries hide empty values and the node type, put name first, and keep objects as JSON', () => {
  const entries = propertyEntries({ zeta: 'z', name: 'N', nodeType: 'X::Y', empty: '', nothing: null, list: ['a'], eventTime: 17 })
  assert.deepEqual(
    entries.map((e) => e.key),
    ['name', 'eventTime', 'list', 'zeta'],
  )
  assert.equal(entries.find((e) => e.key === 'list').kind, 'json')
  assert.equal(entries.find((e) => e.key === 'eventTime').value, '17')
})

// ------------------------------------------------------------------------------------------
// Model
// ------------------------------------------------------------------------------------------
test('the model keeps every returned entity once and does not add any', () => {
  const graph = {
    nodes: [node('a', 'Supplier', 'A'), node('b', 'Contract', 'B'), node('a', 'Supplier', 'A again')],
    edges: [],
    node_type_counts: { Supplier: 1, Contract: 1 },
  }
  const model = buildGraphModel(graph)
  assert.deepEqual(model.nodes.map((n) => n.id).sort(), ['a', 'b'])
  assert.equal(model.nodes.find((n) => n.id === 'a').label, 'A')
})

test('relationships that point at an entity AWS did not return are dropped and counted', () => {
  const model = buildGraphModel({
    nodes: [node('a', 'Supplier', 'A'), node('b', 'Supplier', 'B')],
    edges: [edge('a', 'b'), edge('a', 'ghost'), edge('ghost', 'b')],
  })
  assert.equal(model.edges.length, 1)
  assert.equal(model.droppedEdges, 2)
})

test('the same relationship listed twice is drawn once', () => {
  const model = buildGraphModel({ nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')], edges: [edge('a', 'b'), edge('a', 'b')] })
  assert.equal(model.edges.length, 1)
})

test('colours follow the sorted type labels, so a type keeps its colour whatever the data order', () => {
  const a = buildGraphModel({ nodes: [node('1', 'Zeta', 'z'), node('2', 'Alpha', 'a')], edges: [] })
  const b = buildGraphModel({ nodes: [node('2', 'Alpha', 'a'), node('1', 'Zeta', 'z')], edges: [] })
  const colour = (model, type) => model.types.find((t) => t.label === type).color
  assert.equal(colour(a, 'Alpha'), TYPE_PALETTE[0])
  assert.equal(colour(a, 'Zeta'), TYPE_PALETTE[1])
  assert.equal(colour(b, 'Alpha'), colour(a, 'Alpha'))
  assert.equal(colour(b, 'Zeta'), colour(a, 'Zeta'))
})

test('more types than palette colours reuse colours instead of failing', () => {
  const nodes = Array.from({ length: TYPE_PALETTE.length + 3 }, (_, i) => node(`n${i}`, `Type ${String(i).padStart(2, '0')}`, `N${i}`))
  const model = buildGraphModel({ nodes, edges: [] })
  assert.ok(model.nodes.every((n) => typeof n.color === 'string'))
})

test('legend counts come from the entities actually returned, not from node_type_counts', () => {
  const model = buildGraphModel({
    nodes: [node('a', 'Supplier', 'A'), node('b', 'Supplier', 'B'), node('c', 'Document', 'C')],
    edges: [],
    // Deliberately different from the nodes: the legend must follow what is drawn.
    node_type_counts: { Supplier: 99, Document: 99, Invoice: 0 },
  })
  assert.deepEqual(model.types.map((t) => [t.label, t.count]), [['Document', 1], ['Supplier', 2]])
})

test('types with no entity are not part of the legend', () => {
  const model = buildGraphModel({ nodes: [node('a', 'Supplier', 'A')], edges: [], node_type_counts: { Supplier: 1, Invoice: 0 } })
  assert.deepEqual(model.types.map((t) => t.label), ['Supplier'])
})

test('several relationships between the same two entities get different curves, on both sides', () => {
  const model = buildGraphModel({
    nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')],
    edges: [edge('a', 'b', 'Related To'), edge('a', 'b', 'Same As'), edge('b', 'a', 'Reverse')],
  })
  // `curve` is a signed offset in a fixed frame, so compare what is actually drawn: where each label lands.
  const rects = { a: { x: 0, y: 0, width: NODE_WIDTH, height: NODE_HEIGHT }, b: { x: 600, y: 0, width: NODE_WIDTH, height: NODE_HEIGHT } }
  const labels = model.edges.map((e) => edgeGeometry(rects[e.source], rects[e.target], e.curve).labelY)
  for (let i = 0; i < labels.length; i += 1) {
    for (let j = i + 1; j < labels.length; j += 1) {
      assert.ok(Math.abs(labels[i] - labels[j]) > 20, `labels ${i} and ${j} are too close: ${labels[i]} vs ${labels[j]}`)
    }
  }
  assert.ok(labels.some((y) => y < NODE_HEIGHT / 2) && labels.some((y) => y > NODE_HEIGHT / 2), 'curves must spread to both sides')
})

test('a single relationship between two entities is a straight line', () => {
  const model = buildGraphModel({ nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')], edges: [edge('a', 'b')] })
  assert.equal(model.edges[0].curve, 0)
})

test('opposite directions between the same pair end up on opposite sides', () => {
  const model = buildGraphModel({
    nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')],
    edges: [edge('a', 'b', 'Forward'), edge('b', 'a', 'Back')],
  })
  const rectA = { x: 0, y: 0, width: NODE_WIDTH, height: NODE_HEIGHT }
  const rectB = { x: 600, y: 0, width: NODE_WIDTH, height: NODE_HEIGHT }
  const forward = model.edges.find((e) => e.label === 'Forward')
  const back = model.edges.find((e) => e.label === 'Back')
  const f = edgeGeometry(rectA, rectB, forward.curve)
  const b = edgeGeometry(rectB, rectA, back.curve)
  assert.ok(Math.abs(f.labelY - b.labelY) > 20, 'the two labels must not sit on top of each other')
})

test('connections list direction and the entity on the other end', () => {
  const model = buildGraphModel({
    nodes: [node('a', 'S', 'A'), node('b', 'S', 'B'), node('c', 'S', 'C')],
    edges: [edge('a', 'b', 'Related To'), edge('c', 'a', 'Same As')],
  })
  const list = connectionsOf(model, 'a')
  assert.deepEqual(list.map((c) => [c.direction, c.label, c.other.id]), [['out', 'Related To', 'b'], ['in', 'Same As', 'c']])
  assert.deepEqual(connectionsOf(model, 'b').map((c) => c.direction), ['in'])
})

test('an empty or malformed response gives an empty model, not an exception', () => {
  for (const input of [null, undefined, {}, { nodes: null, edges: 'x' }]) {
    const model = buildGraphModel(input)
    assert.deepEqual([model.nodes.length, model.edges.length], [0, 0])
  }
})

// ------------------------------------------------------------------------------------------
// Layout
// ------------------------------------------------------------------------------------------
function overlaps(a, b) {
  return a.x < b.x + NODE_WIDTH && b.x < a.x + NODE_WIDTH && a.y < b.y + NODE_HEIGHT && b.y < a.y + NODE_HEIGHT
}

function assertNoOverlap(positions) {
  const list = [...positions.entries()]
  for (let i = 0; i < list.length; i += 1) {
    for (let j = i + 1; j < list.length; j += 1) {
      assert.ok(!overlaps(list[i][1], list[j][1]), `${list[i][0]} overlaps ${list[j][0]}`)
    }
  }
}

test('layout positions every node exactly once, with finite coordinates', () => {
  const { nodes, edges } = randomGraph(7, 40, 55)
  const model = buildGraphModel({ nodes, edges })
  const positions = layoutGraph(model.nodes, model.edges)
  assert.equal(positions.size, model.nodes.length)
  for (const p of positions.values()) assert.ok(Number.isFinite(p.x) && Number.isFinite(p.y))
})

test('layout never overlaps two boxes, across many random graphs', () => {
  for (let seed = 1; seed <= 40; seed += 1) {
    const count = 1 + (seed * 7) % 70
    const { nodes, edges } = randomGraph(seed, count, Math.floor(count * 1.3))
    const model = buildGraphModel({ nodes, edges })
    assertNoOverlap(layoutGraph(model.nodes, model.edges))
  }
})

test('layout does not depend on the order of the input', () => {
  const { nodes, edges } = randomGraph(11, 35, 48)
  const first = layoutGraph(buildGraphModel({ nodes, edges }).nodes, buildGraphModel({ nodes, edges }).edges)
  const shuffled = buildGraphModel({ nodes: shuffle(nodes, 3), edges: shuffle(edges, 5) })
  const second = layoutGraph(shuffled.nodes, shuffled.edges)
  assert.deepEqual([...first.entries()].sort(), [...second.entries()].sort())
})

test('layoutGraph itself is independent of the order it is given, not only the model builder', () => {
  const { nodes, edges } = randomGraph(23, 30, 40)
  const model = buildGraphModel({ nodes, edges })
  const first = layoutGraph(model.nodes, model.edges)
  const second = layoutGraph(shuffle(model.nodes, 9), shuffle(model.edges, 4))
  assert.deepEqual(
    [...first.entries()].sort((a, b) => a[0].localeCompare(b[0])),
    [...second.entries()].sort((a, b) => a[0].localeCompare(b[0])),
  )
})

test('entities with no relationships still get their own place', () => {
  const model = buildGraphModel({ nodes: [node('a', 'S', 'A'), node('b', 'S', 'B'), node('c', 'S', 'C')], edges: [] })
  const positions = layoutGraph(model.nodes, model.edges)
  assert.equal(positions.size, 3)
  assertNoOverlap(positions)
})

test('a hub with many neighbours is drawn left to right: the neighbours share one column', () => {
  const leaves = ['l1', 'l2', 'l3', 'l4', 'l5']
  const model = buildGraphModel({
    nodes: [node('hub', 'S', 'Hub'), ...leaves.map((id) => node(id, 'S', id))],
    edges: leaves.map((id) => edge('hub', id)),
  })
  const positions = layoutGraph(model.nodes, model.edges)
  const leafX = new Set(leaves.map((id) => positions.get(id).x))
  assert.equal(leafX.size, 1, 'all neighbours in one column')
  assert.ok(positions.get('hub').x < [...leafX][0], 'the hub is to the left of its neighbours')
})

test('a long chain is drawn top to bottom, because that fits the canvas far better', () => {
  const ids = Array.from({ length: 9 }, (_, i) => `c${i}`)
  const model = buildGraphModel({
    nodes: ids.map((id) => node(id, 'S', id)),
    edges: ids.slice(1).map((id, i) => edge(ids[i], id)),
  })
  const positions = layoutGraph(model.nodes, model.edges)
  const xs = [...positions.values()].map((p) => p.x)
  const ys = [...positions.values()].map((p) => p.y)
  const width = Math.max(...xs) - Math.min(...xs) + NODE_WIDTH
  const height = Math.max(...ys) - Math.min(...ys) + NODE_HEIGHT
  assert.ok(height > width, `expected a tall drawing, got ${width} x ${height}`)
  assert.ok(fittedScale(positions) > fittedScale(layoutGraph(model.nodes, model.edges, { direction: 'across' })) * 1.5)
})

/** How large the drawing appears when it is fitted into a typical canvas (1 = real size). */
function fittedScale(positions) {
  const xs = [...positions.values()].map((p) => p.x)
  const ys = [...positions.values()].map((p) => p.y)
  const width = Math.max(...xs) - Math.min(...xs) + NODE_WIDTH
  const height = Math.max(...ys) - Math.min(...ys) + NODE_HEIGHT
  return Math.min(NOMINAL_VIEW.width / width, NOMINAL_VIEW.height / height)
}

test('the automatic direction is never clearly worse than either fixed direction', () => {
  for (let seed = 1; seed <= 40; seed += 1) {
    const count = 3 + ((seed * 7) % 45)
    const { nodes, edges } = randomGraph(seed, count, Math.floor(count * (0.5 + (seed % 4) * 0.4)))
    const model = buildGraphModel({ nodes, edges })
    const auto = fittedScale(layoutGraph(model.nodes, model.edges))
    const across = fittedScale(layoutGraph(model.nodes, model.edges, { direction: 'across' }))
    const down = fittedScale(layoutGraph(model.nodes, model.edges, { direction: 'down' }))
    assert.ok(auto >= Math.max(across, down) / 1.06, `seed ${seed}: auto ${auto.toFixed(3)} vs across ${across.toFixed(3)} / down ${down.toFixed(3)}`)
  }
})

test('a forced direction is respected and still never overlaps two boxes', () => {
  const { nodes, edges } = randomGraph(31, 36, 44)
  const model = buildGraphModel({ nodes, edges })
  for (const direction of ['across', 'down']) {
    const positions = layoutGraph(model.nodes, model.edges, { direction })
    assert.equal(positions.size, 36)
    assertNoOverlap(positions)
  }
})

test('forcing a direction really changes the drawing: levels become columns or rows', () => {
  const leaves = ['l1', 'l2', 'l3', 'l4']
  const model = buildGraphModel({
    nodes: [node('hub', 'S', 'Hub'), ...leaves.map((id) => node(id, 'S', id))],
    edges: leaves.map((id) => edge('hub', id)),
  })
  const across = layoutGraph(model.nodes, model.edges, { direction: 'across' })
  const down = layoutGraph(model.nodes, model.edges, { direction: 'down' })
  assert.equal(new Set(leaves.map((id) => across.get(id).x)).size, 1, 'across: the neighbours share a column')
  assert.equal(new Set(leaves.map((id) => down.get(id).y)).size, 1, 'down: the neighbours share a row')
  assert.ok(across.get('hub').x < across.get(leaves[0]).x)
  assert.ok(down.get('hub').y < down.get(leaves[0]).y)
})

test('an entity linked to two parents is placed between them, so lines between two levels do not cross', () => {
  // "a-both" belongs to A and to B. By name it would come first, which makes B's line to it cross A's
  // lines to its own children. Ordering by the average position of the parents puts it in the middle.
  const model = buildGraphModel({
    nodes: [node('R', 'T', 'R'), node('A', 'T', 'A'), node('B', 'T', 'B'), node('both', 'T', 'a-both'), node('a1', 'T', 'z-a1'), node('a2', 'T', 'z-a2'), node('b1', 'T', 'z-b1')],
    edges: [edge('R', 'A'), edge('R', 'B'), edge('A', 'both'), edge('B', 'both'), edge('A', 'a1'), edge('A', 'a2'), edge('B', 'b1')],
  })
  const positions = layoutGraph(model.nodes, model.edges, { direction: 'across' })
  // Direction does not matter to the eye: describe every line as left end -> right end.
  const lines = model.edges.map((e) => {
    const [left, right] = [positions.get(e.source), positions.get(e.target)].sort((p, q) => p.x - q.x)
    return { left, right }
  })
  let crossings = 0
  for (let i = 0; i < lines.length; i += 1) {
    for (let j = i + 1; j < lines.length; j += 1) {
      const [a, b] = [lines[i], lines[j]]
      if (a.left.x !== b.left.x || a.right.x !== b.right.x) continue // not between the same two columns
      if ((a.left.y - b.left.y) * (a.right.y - b.right.y) < 0) crossings += 1
    }
  }
  assert.equal(crossings, 0)
})

test('the centre of a chain is chosen as its start, so the drawing is shallow', () => {
  const ids = ['a', 'b', 'c', 'd', 'e']
  const model = buildGraphModel({ nodes: ids.map((id) => node(id, 'S', id)), edges: [edge('a', 'b'), edge('b', 'c'), edge('c', 'd'), edge('d', 'e')] })
  const positions = layoutGraph(model.nodes, model.edges, { direction: 'across' })
  // Levels from the centre "c": c | b d | a e  -> three columns, not five.
  assert.equal(new Set([...positions.values()].map((p) => p.x)).size, 3)
})

test('a relationship from an entity to itself does not break the layout', () => {
  const model = buildGraphModel({ nodes: [node('a', 'S', 'A')], edges: [edge('a', 'a')] })
  assert.equal(layoutGraph(model.nodes, model.edges).size, 1)
  assert.equal(model.selfLoops, 1)
})

test('layout of an empty graph is empty', () => {
  assert.equal(layoutGraph([], []).size, 0)
})

test('layout stays fast for a large graph', () => {
  const { nodes, edges } = randomGraph(5, 600, 900)
  const model = buildGraphModel({ nodes, edges })
  const started = performance.now()
  const positions = layoutGraph(model.nodes, model.edges)
  const elapsed = performance.now() - started
  assert.equal(positions.size, 600)
  assert.ok(elapsed < 1500, `layout took ${elapsed.toFixed(0)} ms`)
})

// ------------------------------------------------------------------------------------------
// Edge geometry
// ------------------------------------------------------------------------------------------
const box = (x, y) => ({ x, y, width: NODE_WIDTH, height: NODE_HEIGHT })

test('a straight line starts and ends on the border of the two boxes, not at their centres', () => {
  const a = box(0, 0)
  const b = box(500, 0)
  const { path } = edgeGeometry(a, b, 0)
  const match = /^M (-?[\d.]+),(-?[\d.]+) L (-?[\d.]+),(-?[\d.]+)$/.exec(path)
  assert.ok(match, `unexpected path: ${path}`)
  const [startX, startY, endX, endY] = match.slice(1).map(Number)
  assert.equal(startX, NODE_WIDTH) // right edge of the first box
  assert.equal(endX, 500) // left edge of the second box
  assert.equal(startY, NODE_HEIGHT / 2)
  assert.equal(endY, NODE_HEIGHT / 2)
})

test('border points lie on the rectangle for every direction', () => {
  const rect = box(100, 100)
  const cx = rect.x + rect.width / 2
  const cy = rect.y + rect.height / 2
  for (let angle = 0; angle < 360; angle += 15) {
    const radians = (angle * Math.PI) / 180
    const p = borderPoint(rect, { x: cx + Math.cos(radians) * 900, y: cy + Math.sin(radians) * 900 })
    const onVertical = Math.abs(p.x - rect.x) < 1e-6 || Math.abs(p.x - (rect.x + rect.width)) < 1e-6
    const onHorizontal = Math.abs(p.y - rect.y) < 1e-6 || Math.abs(p.y - (rect.y + rect.height)) < 1e-6
    assert.ok(onVertical || onHorizontal, `angle ${angle}`)
    assert.ok(p.x >= rect.x - 1e-6 && p.x <= rect.x + rect.width + 1e-6)
    assert.ok(p.y >= rect.y - 1e-6 && p.y <= rect.y + rect.height + 1e-6)
  }
})

test('a curved line bends towards the side of its offset and keeps its label near the middle', () => {
  const a = box(0, 0)
  const b = box(500, 0)
  const up = edgeGeometry(a, b, 40)
  const down = edgeGeometry(a, b, -40)
  assert.ok(up.labelY !== down.labelY)
  assert.ok(Math.abs(up.labelY - (NODE_HEIGHT / 2)) > 30)
  assert.ok(up.labelX > NODE_WIDTH && up.labelX < 500)
})

test('the label of a curved line sits on the curve itself, halfway along it', () => {
  const pairs = [
    [box(0, 0), box(500, 300), 40],
    [box(0, 0), box(500, 300), -70],
    [box(300, 0), box(0, 400), 46],
  ]
  for (const [a, b, curve] of pairs) {
    const { path, labelX, labelY } = edgeGeometry(a, b, curve)
    const match = /^M (-?[\d.]+),(-?[\d.]+) Q (-?[\d.]+),(-?[\d.]+) (-?[\d.]+),(-?[\d.]+)$/.exec(path)
    assert.ok(match, `unexpected path: ${path}`)
    const [sx, sy, cx, cy, ex, ey] = match.slice(1).map(Number)
    assert.ok(Math.abs(labelX - (0.25 * sx + 0.5 * cx + 0.25 * ex)) < 1e-6, 'label x is not the middle of the curve')
    assert.ok(Math.abs(labelY - (0.25 * sy + 0.5 * cy + 0.25 * ey)) < 1e-6, 'label y is not the middle of the curve')
  }
})

test('the label of a straight line is the middle of the line', () => {
  const { path, labelX, labelY } = edgeGeometry(box(0, 0), box(500, 300), 0)
  const [sx, sy, ex, ey] = /^M (-?[\d.]+),(-?[\d.]+) L (-?[\d.]+),(-?[\d.]+)$/.exec(path).slice(1).map(Number)
  assert.ok(Math.abs(labelX - (sx + ex) / 2) < 1e-6 && Math.abs(labelY - (sy + ey) / 2) < 1e-6)
})

test('geometry never returns NaN, even for boxes at the same spot', () => {
  const same = edgeGeometry(box(10, 10), box(10, 10), 0)
  assert.ok(!/NaN/.test(same.path))
  assert.ok(Number.isFinite(same.labelX) && Number.isFinite(same.labelY))
  const near = edgeGeometry(box(0, 0), box(1, 0), 30)
  assert.ok(!/NaN/.test(near.path))
})

// ------------------------------------------------------------------------------------------
// A graph of the size and shape of an agent context: classes with many property nodes, shared targets
// ------------------------------------------------------------------------------------------
test('every type gets its own colour, also beyond the palette', () => {
  const colours = Array.from({ length: 30 }, (_, i) => typeColor(i))
  assert.equal(new Set(colours).size, 30)
  assert.deepEqual(colours.slice(0, TYPE_PALETTE.length), TYPE_PALETTE)
  assert.equal(typeColor(12), typeColor(12))
})

test('17 types in one graph all appear in the legend with different colours', () => {
  const nodes = Array.from({ length: 17 }, (_, i) => node(`n${i}`, `Type ${String(i).padStart(2, '0')}`, `N${i}`))
  const model = buildGraphModel({ nodes, edges: [] })
  assert.equal(new Set(model.types.map((t) => t.color)).size, 17)
})

function ontologyShapedGraph() {
  const nodes = []
  const edges = []
  const datatypes = ['string', 'date', 'decimal', 'integer', 'boolean'].map((name) => node(`xsd:${name}`, null, name))
  nodes.push(...datatypes)
  for (let c = 0; c < 11; c += 1) {
    nodes.push(node(`class:${c}`, 'Ontology Class', `Class${c}`))
    for (let p = 0; p < 9; p += 1) {
      const id = `prop:${c}:${p}`
      nodes.push(node(id, 'Ontology Property', `Class${c}/p${p}`))
      edges.push(edge(id, `class:${c}`, 'Rdfs:domain'))
      edges.push(edge(id, datatypes[(c + p) % 5].id, 'Rdfs:range'))
    }
  }
  for (let i = 0; i < 12; i += 1) nodes.push(node(`data:${i}`, i % 2 ? 'Supplier' : 'Document', `D${i}`))
  edges.push(edge('data:0', 'data:1'), edge('data:2', 'data:1'), edge('class:0', 'class:1'))
  return { nodes, edges } // data:3 .. data:11 have no relationship
}

test('a large graph is drawn with the force layout: every entity once, finite, no two boxes overlapping', () => {
  const { nodes, edges } = ontologyShapedGraph()
  assert.ok(nodes.length >= FORCE_LAYOUT_MIN_NODES)
  const model = buildGraphModel({ nodes, edges })
  const positions = layoutGraph(model.nodes, model.edges)
  assert.equal(positions.size, nodes.length)
  for (const p of positions.values()) assert.ok(Number.isFinite(p.x) && Number.isFinite(p.y) && p.x >= 0 && p.y >= 0)
  assertNoOverlap(positions)
})

test('in the force layout related entities sit much closer together than unrelated ones', () => {
  const { nodes, edges } = ontologyShapedGraph()
  const model = buildGraphModel({ nodes, edges })
  const positions = layoutGraph(model.nodes, model.edges)
  const distance = (a, b) => Math.hypot(positions.get(a).x - positions.get(b).x, positions.get(a).y - positions.get(b).y)
  const linked = edges.map((e) => distance(e.source, e.target))
  const ids = nodes.map((n) => n.id)
  let all = 0
  let pairs = 0
  for (let i = 0; i < ids.length; i += 1) for (let j = i + 1; j < ids.length; j += 1) (all += distance(ids[i], ids[j])), (pairs += 1)
  const meanLinked = linked.reduce((s, v) => s + v, 0) / linked.length
  assert.ok(meanLinked < (all / pairs) * 0.7, `linked ${meanLinked.toFixed(0)} px apart on average, any two ${(all / pairs).toFixed(0)} px`)
})

test('the force layout stays compact: its area is within a few times what the boxes need', () => {
  const { nodes, edges } = ontologyShapedGraph()
  const model = buildGraphModel({ nodes, edges })
  const positions = [...layoutGraph(model.nodes, model.edges).values()]
  const width = Math.max(...positions.map((p) => p.x)) + NODE_WIDTH
  const height = Math.max(...positions.map((p) => p.y)) + NODE_HEIGHT
  const needed = nodes.length * NODE_WIDTH * NODE_HEIGHT
  assert.ok(width * height < needed * 25, `${Math.round(width)} x ${Math.round(height)} px for ${nodes.length} boxes`)
})
test('the force layout gives the same drawing whatever the order of the input, and on every run', () => {
  const { nodes, edges } = ontologyShapedGraph()
  const model = buildGraphModel({ nodes, edges })
  const first = layoutGraph(model.nodes, model.edges)
  const again = layoutGraph(model.nodes, model.edges)
  const shuffled = buildGraphModel({ nodes: shuffle(nodes, 2), edges: shuffle(edges, 8) })
  const second = layoutGraph(shuffled.nodes, shuffled.edges)
  const sorted = (m) => [...m.entries()].sort((a, b) => a[0].localeCompare(b[0]))
  assert.deepEqual(sorted(first), sorted(again))
  assert.deepEqual(sorted(first), sorted(second))
})

test('entities without relationships stay visible in a large graph', () => {
  const { nodes, edges } = ontologyShapedGraph()
  const model = buildGraphModel({ nodes, edges })
  const positions = layoutGraph(model.nodes, model.edges)
  for (let i = 3; i < 12; i += 1) assert.ok(positions.has(`data:${i}`))
})

test('the force layout of a graph of 400 entities finishes in reasonable time', () => {
  const { nodes, edges } = randomGraph(9, 400, 560)
  const model = buildGraphModel({ nodes, edges })
  const started = performance.now()
  const positions = layoutGraph(model.nodes, model.edges)
  const elapsed = performance.now() - started
  assert.equal(positions.size, 400)
  assert.ok(elapsed < 4000, `layout took ${elapsed.toFixed(0)} ms`)
})
