import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { TYPE_COLORS, buildGraphModel, categoryOf, colorForType } from '../src/lib/graph.js'
import { createSimulation } from '../src/lib/forceLayout.js'
import {
  DEFAULT_VIEW,
  adjacencyOf,
  computeVisible,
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

test('a type keeps its colour whatever else is in the graph, and no two known types share a colour', () => {
  for (const node of model.nodes) assert.equal(node.color, colorForType(node.type))
  assert.equal(new Set(Object.values(TYPE_COLORS)).size, Object.keys(TYPE_COLORS).length)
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

test('the key of a set of drawn entities is stable and cheap to compare', () => {
  const ids = computeVisible(model, view())
  assert.equal(hashKey(idsKey(ids)), hashKey(idsKey(new Set([...ids].reverse()))))
  assert.notEqual(hashKey(idsKey(ids)), hashKey(idsKey(computeVisible(model, view({ ontology: 'all' })))))
})

const toSimulation = (parts) =>
  createSimulation(
    parts.nodes.map((node) => ({ id: node.id, radius: node.radius, labelWidth: node.labelWidth })),
    parts.edges.map((edge) => ({ source: edge.source, target: edge.target })),
  )

test('the recorded graph is placed once per drawn entity, in both views, and the same way twice', () => {
  for (const ontology of ['hide-schema', 'all']) {
    const parts = visibleParts(model, computeVisible(model, view({ ontology })))
    const first = toSimulation(parts).settle().positions()
    assert.equal(first.size, parts.nodes.length, ontology)
    assert.ok([...first.values()].every((p) => Number.isFinite(p.x) && Number.isFinite(p.y)))
    assert.deepEqual([...toSimulation(parts).settle().positions()], [...first])
  }
})

test('circles are sized by the number of connected entities, over the whole graph', () => {
  const adjacency = adjacencyOf(model)
  for (const node of model.nodes) assert.equal(node.degree, adjacency.get(node.id).size)
  const hub = [...model.nodes].sort((a, b) => b.degree - a.degree)[0]
  const alone = model.nodes.find((node) => node.degree === 0)
  assert.ok(hub.radius > (alone ?? model.nodes[0]).radius || hub.degree === 0)
  // A filter hides entities but does not change a circle.
  const before = model.nodes.map((node) => node.radius)
  computeVisible(model, view({ ontology: 'business-only' }))
  assert.deepEqual(model.nodes.map((node) => node.radius), before)
})
