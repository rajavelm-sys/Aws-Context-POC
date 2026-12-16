import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  TYPE_COLORS,
  buildGraphModel,
  circleBorderPoint,
  colorForType,
  connectionsOf,
  displayLabel,
  edgeGeometry,
  isDirectional,
  nodeLabel,
  ontologiesOf,
  propertyEntries,
  relationshipKind,
} from '../src/lib/graph.js'
import { MAX_LABEL_CHARS, MAX_RADIUS, MIN_RADIUS } from '../src/lib/forceLayout.js'

// Fictional data, used only to exercise the code. The application never contains graph data.
const node = (id, type_label, name = null, properties = {}) => ({ id, type_label, name, properties })
const edge = (source, target, type_label = 'Related To', id = `${source}|${target}|${type_label}`, type = `AWS::CONTEXT::${type_label.toUpperCase().replaceAll(' ', '_')}`) => ({
  id,
  source,
  target,
  type,
  type_label,
  properties: {},
})

// ------------------------------------------------------------------------------------------
// Labels, properties
// ------------------------------------------------------------------------------------------
test('a node uses the name AWS gave it', () => {
  assert.equal(nodeLabel(node('supplier:1', 'Supplier', '  Acme Ltd ')), 'Acme Ltd')
  assert.equal(nodeLabel({ id: 'x', type_label: 'Document', name: null, properties: { name: 'file.pdf' } }), 'file.pdf')
  assert.equal(nodeLabel({ id: 'x', type_label: 'Document', name: null, properties: { title: 'A title' } }), 'A title')
})

test('a node without a name gets a label from its type and the end of its id', () => {
  assert.equal(nodeLabel(node('canonical:3cc86d14bb839d73e90db772c99807b8', 'Organization')), 'Organization 3cc86d14')
  assert.equal(nodeLabel(node('https://ontology.example/api:Thing', null, '')), 'Entity Thing')
})

test('a long name is cut for the canvas, and a short one is left alone', () => {
  const long = 'POL-003_partial_payment_and_reconciliation_policy.pdf'
  const cut = displayLabel(long)
  assert.ok(cut.length <= MAX_LABEL_CHARS && cut.endsWith('\u2026') && long.startsWith(cut.slice(0, -1)))
  assert.equal(displayLabel('Nova Industrial'), 'Nova Industrial')
  assert.equal(displayLabel(undefined), '')
})

test('property entries hide empty values and the node type, put name first, and keep objects as JSON', () => {
  const entries = propertyEntries({ zeta: 'z', name: 'N', nodeType: 'X::Y', empty: '', nothing: null, list: ['a'], eventTime: 17 })
  assert.deepEqual(entries.map((e) => e.key), ['name', 'eventTime', 'list', 'zeta'])
  assert.equal(entries.find((e) => e.key === 'list').kind, 'json')
  assert.equal(entries.find((e) => e.key === 'eventTime').value, '17')
})

// ------------------------------------------------------------------------------------------
// Model: only what the API returned
// ------------------------------------------------------------------------------------------
test('the model keeps every returned entity once and does not add any', () => {
  const model = buildGraphModel({ nodes: [node('a', 'Organization', 'A'), node('b', 'Project', 'B'), node('a', 'Organization', 'A again')], edges: [] })
  assert.deepEqual(model.nodes.map((n) => n.id).sort(), ['a', 'b'])
  assert.equal(model.nodes.find((n) => n.id === 'a').label, 'A')
})

test('an entity is never renamed or retyped: label, type and id are exactly what the API sent', () => {
  const sent = [node('organization:1', 'Organization', 'ABC Technologies Pvt'), node('canonical:2', 'Project', null)]
  const model = buildGraphModel({ nodes: sent, edges: [] })
  for (const original of sent) {
    const drawn = model.nodes.find((n) => n.id === original.id)
    assert.equal(drawn.type, original.type_label)
    assert.equal(drawn.raw, original)
    if (original.name) assert.equal(drawn.label, original.name)
  }
})

test('relationships that point at an entity AWS did not return are dropped and counted', () => {
  const model = buildGraphModel({ nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')], edges: [edge('a', 'b'), edge('a', 'ghost'), edge('ghost', 'b')] })
  assert.equal(model.edges.length, 1)
  assert.equal(model.droppedEdges, 2)
})

test('the same relationship listed twice is drawn once', () => {
  const model = buildGraphModel({ nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')], edges: [edge('a', 'b'), edge('a', 'b')] })
  assert.equal(model.edges.length, 1)
  assert.equal(model.duplicateEdges, 1)
})

test('an undirected relationship listed in both directions is one relationship, and a directional one is two', () => {
  const nodes = [node('a', 'S', 'A'), node('b', 'S', 'B')]
  const sameAs = buildGraphModel({ nodes, edges: [edge('a', 'b', 'Same As', 'e1', 'SAME_AS'), edge('b', 'a', 'Same As', 'e2', 'SAME_AS')] })
  assert.equal(sameAs.edges.length, 1)
  assert.equal(sameAs.duplicateEdges, 1)
  const works = buildGraphModel({ nodes, edges: [edge('a', 'b', 'Works For', 'e1', 'AWS::CONTEXT::WORKS_FOR'), edge('b', 'a', 'Works For', 'e2', 'AWS::CONTEXT::WORKS_FOR')] })
  assert.equal(works.edges.length, 2)
})

test('different relationship types between the same two entities are both kept', () => {
  const model = buildGraphModel({ nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')], edges: [edge('a', 'b', 'Related To'), edge('a', 'b', 'Same As', undefined, 'SAME_AS')] })
  assert.equal(model.edges.length, 2)
})

test('an empty or malformed response gives an empty model, not an exception', () => {
  for (const input of [null, undefined, {}, { nodes: null, edges: 'x' }]) {
    const model = buildGraphModel(input)
    assert.deepEqual([model.nodes.length, model.edges.length], [0, 0])
  }
})

// ------------------------------------------------------------------------------------------
// Colours
// ------------------------------------------------------------------------------------------
test('the five main types have the designed colours', () => {
  assert.equal(colorForType('Document'), '#8B5CF6') // purple
  assert.equal(colorForType('Organization'), '#16A34A') // green
  assert.equal(colorForType('Project'), '#3B82F6') // blue
  assert.equal(colorForType('Service'), '#14B8A6') // teal
  assert.equal(colorForType('Decision'), '#F59E0B') // orange
})

test('a type keeps its colour whatever else is in the data, and in whatever order', () => {
  const a = buildGraphModel({ nodes: [node('1', 'Project', 'p'), node('2', 'Document', 'd')], edges: [] })
  const b = buildGraphModel({ nodes: [node('2', 'Document', 'd'), node('3', 'Person', 'x'), node('1', 'Project', 'p')], edges: [] })
  const colour = (model, type) => model.types.find((t) => t.label === type).color
  assert.equal(colour(a, 'Project'), colour(b, 'Project'))
  assert.equal(colour(a, 'Document'), colour(b, 'Document'))
})

test('the colour matching is case-insensitive and unknown types still get a stable colour of their own', () => {
  assert.equal(colorForType('organization'), colorForType('Organization'))
  assert.equal(colorForType('Warehouse Zone'), colorForType('Warehouse Zone'))
  assert.match(colorForType('Warehouse Zone'), /^hsl\(\d+ 58% 42%\)$/)
  assert.notEqual(colorForType('Warehouse Zone'), colorForType('Cargo Hold'))
})

test('no two known types share a colour', () => {
  assert.equal(new Set(Object.values(TYPE_COLORS).map((c) => c.toLowerCase())).size, Object.keys(TYPE_COLORS).length)
})

test('a drawn entity has the colour of its actual type', () => {
  const model = buildGraphModel({ nodes: [node('a', 'Organization', 'A'), node('b', 'Document', 'B'), node('c', 'Service', 'C')], edges: [] })
  for (const drawn of model.nodes) assert.equal(drawn.color, colorForType(drawn.type))
})

test('legend counts come from the entities actually returned, biggest type first', () => {
  const model = buildGraphModel({
    nodes: [node('a', 'Organization', 'A'), node('b', 'Organization', 'B'), node('c', 'Document', 'C'), node('d', 'Project', 'D'), node('e', 'Project', 'E'), node('f', 'Project', 'F')],
    edges: [],
    // Deliberately different from the nodes: the legend must follow what is drawn.
    node_type_counts: { Organization: 99, Document: 99, Invoice: 7 },
  })
  assert.deepEqual(model.types.map((t) => [t.label, t.count]), [['Project', 3], ['Organization', 2], ['Document', 1]])
})

test('types with no entity are not part of the legend', () => {
  const model = buildGraphModel({ nodes: [node('a', 'Organization', 'A')], edges: [], node_type_counts: { Organization: 1, Invoice: 0 } })
  assert.deepEqual(model.types.map((t) => t.label), ['Organization'])
})

// ------------------------------------------------------------------------------------------
// Circle sizes
// ------------------------------------------------------------------------------------------
test('circles are bigger for entities with more connections, within fixed limits', () => {
  const nodes = ['hub', 'a', 'b', 'c', 'd', 'lonely'].map((id) => node(id, 'S', id))
  const model = buildGraphModel({ nodes, edges: [edge('hub', 'a'), edge('hub', 'b'), edge('hub', 'c'), edge('hub', 'd'), edge('a', 'b')] })
  const by = (id) => model.nodes.find((n) => n.id === id)
  assert.equal(by('hub').degree, 4)
  assert.equal(by('lonely').degree, 0)
  assert.ok(by('hub').radius > by('a').radius && by('a').radius > by('c').radius && by('c').radius > by('lonely').radius)
  assert.equal(by('lonely').radius, MIN_RADIUS)
  assert.ok(model.nodes.every((n) => n.radius >= MIN_RADIUS && n.radius <= MAX_RADIUS))
})

test('the size counts connected entities, not relationships: two relationships to one entity count once', () => {
  const model = buildGraphModel({ nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')], edges: [edge('a', 'b', 'Related To'), edge('a', 'b', 'Same As', undefined, 'SAME_AS')] })
  assert.deepEqual(model.nodes.map((n) => n.degree), [1, 1])
})

// ------------------------------------------------------------------------------------------
// Arrows only for relationships that have a direction
// ------------------------------------------------------------------------------------------
test('Related To and Same As have no direction, and every other relationship type has one', () => {
  assert.equal(isDirectional('AWS::CONTEXT::RELATED_TO'), false)
  assert.equal(isDirectional('SAME_AS'), false)
  assert.equal(isDirectional('AWS::CONTEXT::SAME_AS'), false)
  assert.equal(isDirectional('AWS::CONTEXT::WORKS_FOR'), true)
  assert.equal(isDirectional('AWS::CONTEXT::DERIVED_FROM'), true)
  assert.equal(isDirectional(undefined), false) // no type: no claim about a direction
  assert.equal(isDirectional(''), false)
  assert.equal(relationshipKind('AWS::CONTEXT::RELATED_TO'), 'RELATED_TO')
})

test('the model marks which relationships get an arrow', () => {
  const model = buildGraphModel({
    nodes: [node('a', 'S', 'A'), node('b', 'S', 'B'), node('c', 'S', 'C')],
    edges: [edge('a', 'b', 'Related To'), edge('b', 'c', 'Same As', undefined, 'SAME_AS'), edge('a', 'c', 'Works For', undefined, 'AWS::CONTEXT::WORKS_FOR')],
  })
  assert.deepEqual(model.edges.map((e) => [e.label, e.directional]).sort(), [['Related To', false], ['Same As', false], ['Works For', true]])
})

// ------------------------------------------------------------------------------------------
// Ontology
// ------------------------------------------------------------------------------------------
test('the ontology comes from the API response, and is empty when the API sent none', () => {
  const sent = [{ id: 'enterprise', arn: 'arn:aws:context:us-east-1::ontology/enterprise' }]
  assert.deepEqual(buildGraphModel({ nodes: [], edges: [], ontologies: sent }).ontologies, sent)
  assert.deepEqual(buildGraphModel({ nodes: [], edges: [] }).ontologies, [])
  assert.deepEqual(ontologiesOf({ ontologies: [null, { id: '' }, { id: 'x' }, 'y'] }), [{ id: 'x', arn: null }])
})

// ------------------------------------------------------------------------------------------
// Connections (details panel)
// ------------------------------------------------------------------------------------------
test('connections list the relationship, the entity on the other end, and whether it has a direction', () => {
  const model = buildGraphModel({
    nodes: [node('a', 'S', 'A'), node('b', 'S', 'B'), node('c', 'S', 'C')],
    edges: [edge('a', 'b', 'Related To'), edge('c', 'a', 'Works For', undefined, 'AWS::CONTEXT::WORKS_FOR')],
  })
  const list = connectionsOf(model, 'a')
  assert.deepEqual(list.map((c) => [c.direction, c.label, c.other.id, c.directional]), [['out', 'Related To', 'b', false], ['in', 'Works For', 'c', true]])
  assert.deepEqual(connectionsOf(model, 'b').map((c) => c.direction), ['in'])
})

// ------------------------------------------------------------------------------------------
// Edge geometry: lines start and end on the border of the two circles
// ------------------------------------------------------------------------------------------
const circle = (x, y, r = 12) => ({ x, y, r })
const near = (a, b, tolerance = 1e-9) => Math.abs(a - b) <= tolerance

test('a straight line starts and ends on the border of the two circles, not at their centres', () => {
  const a = circle(0, 0, 10)
  const b = circle(100, 0, 20)
  const { path, labelX, labelY } = edgeGeometry(a, b, 0)
  assert.equal(path, 'M 10,0 L 80,0')
  assert.equal(labelX, 45)
  assert.equal(labelY, 0)
})

test('border points lie on the circle, in every direction', () => {
  const c = circle(5, -3, 14)
  for (let degrees = 0; degrees < 360; degrees += 15) {
    const angle = (degrees * Math.PI) / 180
    const p = circleBorderPoint(c, { x: c.x + Math.cos(angle) * 300, y: c.y + Math.sin(angle) * 300 })
    assert.ok(near(Math.hypot(p.x - c.x, p.y - c.y), 14, 1e-9), `${degrees} degrees`)
  }
  assert.deepEqual(circleBorderPoint(c, { x: 5, y: -3 }), { x: 5, y: -3 })
})

test('a curved line bends to the side of its offset and keeps its label on the curve', () => {
  const a = circle(0, 0)
  const b = circle(200, 0)
  const up = edgeGeometry(a, b, -40)
  const down = edgeGeometry(a, b, 40)
  assert.ok(up.labelY < 0 && down.labelY > 0)
  assert.ok(near(up.labelY, -down.labelY, 1e-9))
  assert.ok(up.path.includes(' Q '))
})

test('several relationships between the same two entities get different curves, on both sides', () => {
  const model = buildGraphModel({
    nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')],
    edges: [edge('a', 'b', 'Related To'), edge('a', 'b', 'Same As', undefined, 'SAME_AS'), edge('a', 'b', 'Works For', undefined, 'AWS::CONTEXT::WORKS_FOR')],
  })
  const circles = { a: circle(0, 0), b: circle(300, 0) }
  const labels = model.edges.map((e) => edgeGeometry(circles[e.source], circles[e.target], e.curve).labelY)
  for (let i = 0; i < labels.length; i += 1) for (let j = i + 1; j < labels.length; j += 1) assert.ok(Math.abs(labels[i] - labels[j]) > 20)
  assert.ok(labels.some((y) => y < 0) && labels.some((y) => y > 0))
})

test('a single relationship between two entities is a straight line', () => {
  const model = buildGraphModel({ nodes: [node('a', 'S', 'A'), node('b', 'S', 'B')], edges: [edge('a', 'b')] })
  assert.equal(model.edges[0].curve, 0)
})

test('geometry never returns NaN, even for circles on the same spot or touching each other', () => {
  for (const [a, b] of [[circle(0, 0), circle(0, 0)], [circle(0, 0), circle(5, 0)], [circle(0, 0, 0), circle(0, 0, 0)]]) {
    const { path, labelX, labelY } = edgeGeometry(a, b, 0)
    assert.ok(!/NaN/.test(path) && Number.isFinite(labelX) && Number.isFinite(labelY), path)
  }
  const loop = edgeGeometry(circle(10, 10), circle(10, 10), 0)
  assert.ok(!/NaN/.test(loop.path))
})
