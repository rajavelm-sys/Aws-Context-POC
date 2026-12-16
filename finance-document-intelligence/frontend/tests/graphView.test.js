import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { NAMED_TYPE_COLORS, NODE_HEIGHT, NODE_WIDTH, buildGraphModel, categoryOf, layoutGraph } from '../src/lib/graph.js'
import {
  DEFAULT_VIEW,
  LAYOUT_DIRECTION,
  adjacencyOf,
  computeVisible,
  defaultLayout,
  hashKey,
  hiddenReason,
  idsKey,
  neighbourhood,
  searchEntities,
  visibleParts,
  visibleTypeCounts,
} from '../src/lib/graphView.js'

// A recorded answer of the real API (e2e/fixtures/graph_full.json): 146 entities and 219 relationships.
const recorded = JSON.parse(readFileSync(new URL('../e2e/fixtures/graph_full.json', import.meta.url), 'utf8'))
const model = buildGraphModel(recorded)
const view = (changes = {}) => ({ ...DEFAULT_VIEW, hiddenTypes: new Set(), extra: new Set(), ...changes })

const overlaps = (positions) => {
  const list = [...positions.values()]
  for (let i = 0; i < list.length; i += 1) {
    for (let j = i + 1; j < list.length; j += 1) {
      const a = list[i]
      const b = list[j]
      if (a.x < b.x + NODE_WIDTH && b.x < a.x + NODE_WIDTH && a.y < b.y + NODE_HEIGHT && b.y < a.y + NODE_HEIGHT) return true
    }
  }
  return false
}

test('the model keeps every entity and relationship of the recorded graph', () => {
  assert.equal(model.nodes.length, recorded.nodes.length)
  assert.equal(model.edges.length + model.droppedEdges, recorded.edges.length)
})

test('categories come from the node type and source, not from names', () => {
  assert.equal(categoryOf({ type: 'AWS::CONTEXT::ONTOLOGY_PROPERTY' }), 'schema')
  assert.equal(categoryOf({ type: null, properties: { source: 'ONTOLOGY' } }), 'schema')
  assert.equal(categoryOf({ type: 'AWS::BEDROCK_KNOWLEDGE_BASE::DOCUMENT' }), 'document')
  assert.equal(categoryOf({ type: 'AWS::CONTEXT::API' }), 'service')
  assert.equal(categoryOf({ type: 'CUSTOM::X::V::SUPPLIER' }), 'business')
  const perCategory = {}
  for (const node of model.nodes) perCategory[node.category] = (perCategory[node.category] || 0) + 1
  assert.equal(perCategory.schema, 11 + 99 + 5) // ontology classes, properties and the 5 schema datatype nodes
  assert.equal(perCategory.document, 12)
  assert.equal(perCategory.business, 12 + 2 + 2 + 1) // suppliers, contracts, payment policies, approval requirement
})

test('every finance type has its own fixed colour, and a type keeps it whatever else is in the graph', () => {
  const expected = { Supplier: '#2563eb', Document: '#dc2626', Contract: '#ea580c', 'Payment Policy': '#db2777', 'Ontology Class': '#0891b2' }
  for (const [type, colour] of Object.entries(expected)) assert.equal(NAMED_TYPE_COLORS[type], colour)
  for (const node of model.nodes) if (NAMED_TYPE_COLORS[node.type]) assert.equal(node.color, NAMED_TYPE_COLORS[node.type])
  assert.equal(new Set(Object.values(NAMED_TYPE_COLORS)).size, Object.keys(NAMED_TYPE_COLORS).length) // no two types share a colour
})

test('the default view hides the ontology schema but draws every business entity and document', () => {
  const ids = computeVisible(model, view())
  const shown = model.nodes.filter((node) => ids.has(node.id))
  assert.equal(shown.length, model.nodes.length - 115)
  assert.ok(shown.every((node) => node.category !== 'schema'))
  const parts = visibleParts(model, ids)
  assert.equal(parts.counts.totalNodes, 146)
  assert.equal(parts.counts.totalEdges, model.edges.length)
  assert.ok(parts.edges.every((edge) => ids.has(edge.source) && ids.has(edge.target)))
})

test('"all entities" draws everything, and the other ontology filters split the graph without losing anything', () => {
  const all = computeVisible(model, view({ ontology: 'all' }))
  assert.equal(all.size, model.nodes.length)
  assert.equal(visibleParts(model, all).edges.length, model.edges.length)
  const schema = computeVisible(model, view({ ontology: 'schema-only' }))
  const business = computeVisible(model, view({ ontology: 'business-only' }))
  assert.equal(schema.size, 115)
  assert.equal(business.size, 17)
  for (const id of schema) assert.equal(business.has(id), false)
})

test('the entity type filter and the legend toggles work on the real types and counts', () => {
  const suppliers = computeVisible(model, view({ ontology: 'all', type: 'Supplier' }))
  assert.equal(suppliers.size, 12)
  assert.ok([...suppliers].every((id) => model.nodes.find((n) => n.id === id).type === 'Supplier'))
  const withoutDocuments = computeVisible(model, view({ ontology: 'all', hiddenTypes: new Set(['Document']) }))
  assert.equal(withoutDocuments.size, model.nodes.length - 12)
  const counts = visibleTypeCounts(visibleParts(model, computeVisible(model, view())).nodes)
  assert.equal(counts.get('Supplier'), 12)
  assert.equal(counts.get('Ontology Property'), undefined)
  assert.deepEqual(
    model.types.map((type) => [type.label, type.count]).filter(([label]) => label === 'Ontology Property'),
    [['Ontology Property', 99]],
  )
})

test('focus mode shows an entity and its neighbours; expanding adds the next ring; nothing is deleted', () => {
  const adjacency = adjacencyOf(model)
  const hub = model.nodes.filter((node) => node.category === 'business').sort((a, b) => adjacency.get(b.id).size - adjacency.get(a.id).size)[0]
  const one = computeVisible(model, view({ focusId: hub.id, focusDepth: 1 }))
  assert.equal(one.size, adjacency.get(hub.id).size + 1)
  assert.ok(one.has(hub.id) && [...adjacency.get(hub.id)].every((id) => one.has(id)))
  const two = computeVisible(model, view({ focusId: hub.id, focusDepth: 2 }))
  assert.ok(two.size >= one.size && [...one].every((id) => two.has(id)))
  assert.equal(model.nodes.length, 146) // the model itself is untouched
  assert.equal(neighbourhood(model, 'does-not-exist', 2).size, 0)
})

test('a revealed (expanded) entity is drawn even when a filter would hide it', () => {
  const property = model.nodes.find((node) => node.type === 'Ontology Property')
  assert.equal(computeVisible(model, view()).has(property.id), false)
  assert.equal(computeVisible(model, view({ extra: new Set([property.id]) })).has(property.id), true)
})

test('search covers the whole graph, ranks names that start with the text first, and explains hidden results', () => {
  const property = model.nodes.find((node) => node.type === 'Ontology Property')
  const found = searchEntities(model, property.label.slice(0, 6))
  assert.ok(found.some((node) => node.id === property.id))
  const supplier = model.nodes.find((node) => node.type === 'Supplier' && node.named)
  const results = searchEntities(model, supplier.label.toUpperCase())
  assert.equal(results[0].id, supplier.id) // case-insensitive
  assert.deepEqual(searchEntities(model, '   '), [])
  const ids = computeVisible(model, view())
  assert.equal(hiddenReason(supplier, ids, view()), null)
  assert.match(hiddenReason(property, ids, view()), /ontology filter/)
  assert.match(hiddenReason(supplier, new Set(), view({ focusId: 'x' })), /focused/)
})

test('the layout choice and the layout key are stable and cheap to compare', () => {
  assert.equal(defaultLayout(31), 'hierarchical')
  assert.equal(defaultLayout(146), 'force')
  const ids = computeVisible(model, view())
  assert.equal(hashKey(idsKey(ids)), hashKey(idsKey(new Set([...ids].reverse()))))
  assert.notEqual(hashKey(idsKey(ids)), hashKey(idsKey(computeVisible(model, view({ ontology: 'all' })))))
})

test('all three layouts place every drawn entity once, without overlap, and give the same result twice', () => {
  for (const ontology of ['hide-schema', 'all']) {
    const parts = visibleParts(model, computeVisible(model, view({ ontology })))
    for (const layout of Object.keys(LAYOUT_DIRECTION)) {
      const options = { direction: LAYOUT_DIRECTION[layout] }
      const first = layoutGraph(parts.nodes, parts.edges, options)
      assert.equal(first.size, parts.nodes.length, `${layout} / ${ontology}`)
      assert.ok([...first.values()].every((p) => Number.isFinite(p.x) && Number.isFinite(p.y)))
      assert.equal(overlaps(first), false, `${layout} / ${ontology} overlaps`)
      assert.deepEqual([...layoutGraph(parts.nodes, parts.edges, options)], [...first]) // stable positions
    }
  }
})

test('the three layouts really are different drawings', () => {
  const parts = visibleParts(model, computeVisible(model, view({ ontology: 'all' })))
  const drawings = Object.values(LAYOUT_DIRECTION).map((direction) => JSON.stringify([...layoutGraph(parts.nodes, parts.edges, { direction })]))
  assert.equal(new Set(drawings).size, 3)
})

test('layouts handle 500 and more entities in a reasonable time', () => {
  const nodes = Array.from({ length: 520 }, (_, i) => ({ id: `n${i}`, name: `Entity ${i}`, type_label: ['Supplier', 'Invoice', 'Document'][i % 3], properties: {} }))
  const edges = Array.from({ length: 800 }, (_, i) => ({ source: `n${i % 520}`, target: `n${(i * 7 + 3) % 520}`, type_label: 'Related To' }))
  const big = buildGraphModel({ nodes, edges })
  for (const direction of Object.values(LAYOUT_DIRECTION)) {
    const started = performance.now()
    const positions = layoutGraph(big.nodes, big.edges, { direction })
    assert.equal(positions.size, 520)
    assert.equal(overlaps(positions), false, direction)
    assert.ok(performance.now() - started < 3000, `${direction} took ${(performance.now() - started).toFixed(0)} ms`)
  }
})
