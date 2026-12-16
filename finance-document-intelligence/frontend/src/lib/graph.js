/*
 * Knowledge Graph logic: turns the GET /api/graph response into what the canvas needs.
 * Pure functions only (no React, no DOM), so they are unit tested with Node's test runner.
 *
 * Nothing here invents data. Entities and relationships come from the API response; the only things computed on the client
 * are display labels, colours, circle sizes and x/y positions (see forceLayout.js). No entity or relationship is ever created,
 * renamed or retyped to make the picture look better.
 */
import { shortId } from './format.js'
import { MAX_LABEL_CHARS, estimateLabelWidth, radiusFor } from './forceLayout.js'

const CURVE_SPACING = 46 // distance between relationships that join the same two entities

export const UNKNOWN_TYPE_LABEL = 'Unknown'

// Fixed colour of every entity type, matched by the type's own name, so a type looks the same on every load, in the legend, in the filter
// and in the details panel, whatever else is in the data. The first five are the colours the graph is designed around.
export const TYPE_COLORS = {
  Document: '#8B5CF6', // purple
  Organization: '#16A34A', // green
  Project: '#3B82F6', // blue
  Service: '#14B8A6', // teal
  Decision: '#F59E0B', // orange
  // The other types of the AWS-managed enterprise ontology, each its own colour.
  Person: '#EC4899', // pink
  Concept: '#6366F1', // indigo
  Event: '#EF4444', // red
  Location: '#84CC16', // lime
  Metric: '#06B6D4', // cyan
  Product: '#A16207', // brown
  Question: '#D946EF', // fuchsia
  Observation: '#78716C', // stone
  Skill: '#4D7C0F', // olive
  Occupation: '#9F1239', // wine
  Message: '#CA8A04', // gold
  Channel: '#7C2D12', // rust
  'Valid Sql': '#475569', // slate
  API: '#334155', // dark slate
  'Retrieval Instruction': '#0E7490', // deep cyan
  // Types of the custom finance ontology (kept so that a context that uses it is coloured as before, apart from Document).
  Supplier: '#0284C7',
  Invoice: '#15803D',
  Contract: '#EA580C',
  'Payment Report': '#7E22CE',
  'Payment Policy': '#DB2777',
  'Purchase Order': '#0D9488',
  Department: '#4338CA',
  'Approval Requirement': '#059669',
  'Invoice Line Item': '#65A30D',
  'Payment Term': '#C026D3',
  Approval: '#0EA5E9',
  'Ontology Class': '#0891B2',
  'Ontology Property': '#7F8C1A',
  Unknown: '#6B7280',
}
const COLOR_BY_LOWER = new Map(Object.entries(TYPE_COLORS).map(([name, color]) => [name.toLowerCase(), color]))

function hashString(text) {
  let hash = 0x811c9dc5
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return hash
}

/**
 * The colour of an entity type. A listed type has its own fixed colour; any other type gets a colour computed from its name alone, so it
 * is also stable (it does not depend on which other types are in the graph, or in what order).
 */
export function colorForType(label) {
  const fixed = COLOR_BY_LOWER.get(String(label ?? '').toLowerCase())
  if (fixed) return fixed
  return `hsl(${hashString(String(label).toLowerCase()) % 360} 58% 42%)`
}

// Where an entity comes from, read from fields the API returns (the node type and the source property). Nothing is guessed from names.
export const CATEGORIES = {
  business: 'Business entity',
  document: 'Document',
  schema: 'Ontology schema',
  service: 'AWS Context service',
}

/** The category of one API node: ontology schema, document, AWS Context service node, or business entity. */
export function categoryOf(node) {
  const type = typeof node?.type === 'string' ? node.type : ''
  if (/^AWS::CONTEXT::ONTOLOGY_/i.test(type) || node?.properties?.source === 'ONTOLOGY') return 'schema'
  if (/::DOCUMENT$/i.test(type)) return 'document'
  if (/^AWS::CONTEXT::/i.test(type)) return 'service'
  return 'business'
}

// ---------------------------------------------------------------------------------------------
// Relationship direction
// ---------------------------------------------------------------------------------------------
// The API says which entity a relationship starts at and which it ends at, but not whether the relationship means anything in that
// direction. The ontology (read from AWS Context) defines `RELATED_TO` as "general relationship used when no more specific edge
// applies" and `SAME_AS` is an equivalence, which is symmetric by definition: an arrow on either would claim a direction that does not
// exist. Every other relationship type is drawn with an arrow from its source to its target.
export const UNDIRECTED_TYPES = new Set(['RELATED_TO', 'SAME_AS'])

/** `AWS::CONTEXT::RELATED_TO` -> `RELATED_TO`. */
export function relationshipKind(type) {
  return String(type ?? '').split('::').pop().trim().toUpperCase()
}

/** Whether to draw an arrow: only for a relationship type that has a direction. A relationship without a type gets none. */
export function isDirectional(type) {
  const kind = relationshipKind(type)
  return kind !== '' && !UNDIRECTED_TYPES.has(kind)
}

// ---------------------------------------------------------------------------------------------
// Labels and properties
// ---------------------------------------------------------------------------------------------
function nonEmptyString(value) {
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : null
}

/** The name AWS Context gave the entity, or a readable fallback built from its type and id. */
export function nodeLabel(node) {
  const named = nonEmptyString(node?.name) || nonEmptyString(node?.properties?.name) || nonEmptyString(node?.properties?.title)
  if (named) return named
  const type = nonEmptyString(node?.type_label) || 'Entity'
  return `${type} ${shortId(node?.id)}`
}

export function hasOwnName(node) {
  return Boolean(nonEmptyString(node?.name) || nonEmptyString(node?.properties?.name) || nonEmptyString(node?.properties?.title))
}

export function typeOf(node) {
  return nonEmptyString(node?.type_label) || UNKNOWN_TYPE_LABEL
}

/** The name as drawn beside the circle: cut when it is long (the whole name is in the tooltip and in the details panel). */
export function displayLabel(label) {
  const text = String(label ?? '')
  return text.length > MAX_LABEL_CHARS ? `${text.slice(0, MAX_LABEL_CHARS - 1).trimEnd()}\u2026` : text
}

/** Properties for the details panel. The node type is already shown in the header. */
export function propertyEntries(properties) {
  const entries = []
  for (const [key, value] of Object.entries(properties || {})) {
    if (key === 'nodeType' || value === null || value === undefined || value === '') continue
    if (typeof value === 'object') {
      entries.push({ key, value: JSON.stringify(value, null, 2), kind: 'json' })
    } else {
      entries.push({ key, value: String(value), kind: 'text' })
    }
  }
  const rank = (key) => (key === 'name' ? 0 : key === 'title' ? 1 : 2)
  return entries.sort((a, b) => rank(a.key) - rank(b.key) || a.key.localeCompare(b.key))
}

/**
 * The ontologies the Agent Context uses, as the API reports them: [{ id, arn }]. An entity of the graph belongs to the ontology its
 * Agent Context is mapped to, so the same list is shown for every entity.
 */
export function ontologiesOf(graph) {
  const list = Array.isArray(graph?.ontologies) ? graph.ontologies : []
  return list.filter((item) => item && typeof item.id === 'string' && item.id !== '').map((item) => ({ id: item.id, arn: typeof item.arn === 'string' ? item.arn : null }))
}

// ---------------------------------------------------------------------------------------------
// Model: nodes, edges, legend
// ---------------------------------------------------------------------------------------------
const compareNodes = (a, b) => typeOf(a).localeCompare(typeOf(b)) || nodeLabel(a).localeCompare(nodeLabel(b)) || String(a.id).localeCompare(String(b.id))

/**
 * Prepare the API response for drawing.
 * Returns { nodes, edges, types, ontologies, droppedEdges, duplicateEdges, selfLoops }:
 *  - nodes:  one entry per entity (duplicates by id removed) with label, colour, number of connected entities and circle radius
 *  - edges:  relationships whose two ends are both present, each once; `directional` says whether to draw an arrow, and `curve`
 *            offsets relationships that join the same two entities so that they do not overlap
 *  - types:  legend entries counted from the entities actually returned, biggest first
 *  - droppedEdges: relationships that point at an entity the API did not return
 *  - duplicateEdges: relationships listed again (the same one twice, or an undirected one listed in both directions)
 */
export function buildGraphModel(graph) {
  const apiNodes = Array.isArray(graph?.nodes) ? graph.nodes : []
  const apiEdges = Array.isArray(graph?.edges) ? graph.edges : []

  const unique = new Map()
  for (const node of apiNodes) if (node && node.id !== undefined && !unique.has(node.id)) unique.set(node.id, node)
  const ordered = [...unique.values()].sort(compareNodes)

  const seenEdges = new Set()
  const seenUndirected = new Set()
  const kept = []
  let droppedEdges = 0
  let duplicateEdges = 0
  for (const edge of apiEdges) {
    if (!edge || !unique.has(edge.source) || !unique.has(edge.target)) {
      droppedEdges += 1
      continue
    }
    const id = edge.id ?? `${edge.source}|${edge.target}|${edge.type ?? ''}`
    if (seenEdges.has(id)) {
      duplicateEdges += 1
      continue
    }
    seenEdges.add(id)
    const directional = isDirectional(edge.type)
    if (!directional) {
      // "A same as B" and "B same as A" are one relationship.
      const pair = `${relationshipKind(edge.type)}\u0000${[edge.source, edge.target].sort().join('\u0000')}`
      if (seenUndirected.has(pair)) {
        duplicateEdges += 1
        continue
      }
      seenUndirected.add(pair)
    }
    kept.push({
      id,
      source: edge.source,
      target: edge.target,
      label: nonEmptyString(edge.type_label) || nonEmptyString(edge.type) || 'Related',
      kind: relationshipKind(edge.type),
      directional,
      raw: edge,
    })
  }

  // Number of other entities each entity is connected to. It sizes the circle, and it is counted over the whole graph, so a circle
  // keeps its size when a filter hides some of its neighbours.
  const neighbours = new Map(ordered.map((node) => [node.id, new Set()]))
  for (const edge of kept) {
    if (edge.source === edge.target) continue
    neighbours.get(edge.source).add(edge.target)
    neighbours.get(edge.target).add(edge.source)
  }

  const nodes = ordered.map((node) => {
    const label = nodeLabel(node)
    const degree = neighbours.get(node.id).size
    return {
      id: node.id,
      label,
      shortLabel: displayLabel(label),
      named: hasOwnName(node),
      type: typeOf(node),
      category: categoryOf(node),
      categoryLabel: CATEGORIES[categoryOf(node)],
      color: colorForType(typeOf(node)),
      degree,
      radius: radiusFor(degree),
      labelWidth: estimateLabelWidth(label),
      raw: node,
    }
  })

  // Relationships between the same two entities (in either direction) get different curve offsets,
  // measured in one fixed frame (first id -> second id) so that opposite directions separate too.
  const groups = new Map()
  for (const edge of kept) {
    if (edge.source === edge.target) continue
    const key = [edge.source, edge.target].sort().join('\u0000')
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(edge)
  }
  for (const group of groups.values()) {
    group.forEach((edge, index) => {
      const canonical = [edge.source, edge.target].sort()[0] === edge.source ? 1 : -1
      edge.curve = group.length === 1 ? 0 : (index - (group.length - 1) / 2) * CURVE_SPACING * canonical
    })
  }
  const selfLoops = kept.filter((edge) => edge.source === edge.target).length
  for (const edge of kept) if (edge.curve === undefined) edge.curve = 0

  const counts = new Map()
  for (const node of nodes) counts.set(node.type, (counts.get(node.type) || 0) + 1)
  const types = [...counts.keys()]
    .map((label) => ({ label, color: colorForType(label), count: counts.get(label) }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label))

  return { nodes, edges: kept, types, ontologies: ontologiesOf(graph), droppedEdges, duplicateEdges, selfLoops }
}

/** Relationships of one entity, for the details panel. */
export function connectionsOf(model, nodeId) {
  const byId = new Map(model.nodes.map((node) => [node.id, node]))
  const result = []
  for (const edge of model.edges) {
    const base = { edgeId: edge.id, label: edge.label, directional: edge.directional }
    if (edge.source === nodeId && edge.target !== nodeId) {
      result.push({ ...base, direction: 'out', other: byId.get(edge.target) })
    } else if (edge.target === nodeId && edge.source !== nodeId) {
      result.push({ ...base, direction: 'in', other: byId.get(edge.source) })
    } else if (edge.source === nodeId && edge.target === nodeId) {
      result.push({ ...base, direction: 'self', other: byId.get(nodeId) })
    }
  }
  return result.sort((a, b) => a.label.localeCompare(b.label) || a.other.label.localeCompare(b.other.label))
}

// ---------------------------------------------------------------------------------------------
// Edge geometry: thin lines that start and end on the border of the two circles
// ---------------------------------------------------------------------------------------------

/** Where a ray from the centre of a circle `{x, y, r}` towards `target` leaves the circle. */
export function circleBorderPoint(circle, target) {
  const dx = target.x - circle.x
  const dy = target.y - circle.y
  const length = Math.hypot(dx, dy)
  if (length === 0) return { x: circle.x, y: circle.y }
  return { x: circle.x + (dx / length) * circle.r, y: circle.y + (dy / length) * circle.r }
}

/**
 * SVG path and label position for a relationship between two circles `{x, y, r}` (centres and radii).
 * `curve` is the sideways offset (px) of the middle of the line; 0 draws a straight line.
 */
export function edgeGeometry(source, target, curve = 0) {
  if (source === target || (source.x === target.x && source.y === target.y)) {
    // A relationship from an entity to itself (or two entities on the same spot): a small loop above the circle.
    const left = source.x - source.r * 0.6
    const right = source.x + source.r * 0.6
    const top = source.y - source.r * 0.8
    return {
      path: `M ${left},${top} C ${left - 20},${top - 40} ${right + 20},${top - 40} ${right},${top}`,
      labelX: source.x,
      labelY: top - 30,
    }
  }
  const mid = { x: (source.x + target.x) / 2, y: (source.y + target.y) / 2 }
  if (!curve) {
    const start = circleBorderPoint(source, target)
    const end = circleBorderPoint(target, source)
    return { path: `M ${start.x},${start.y} L ${end.x},${end.y}`, labelX: (start.x + end.x) / 2, labelY: (start.y + end.y) / 2 }
  }
  const length = Math.hypot(target.x - source.x, target.y - source.y) || 1
  const normal = { x: -(target.y - source.y) / length, y: (target.x - source.x) / length }
  // For a quadratic curve the middle sits halfway to the control point, so double the offset.
  const control = { x: mid.x + normal.x * curve * 2, y: mid.y + normal.y * curve * 2 }
  const start = circleBorderPoint(source, control)
  const end = circleBorderPoint(target, control)
  return {
    path: `M ${start.x},${start.y} Q ${control.x},${control.y} ${end.x},${end.y}`,
    labelX: 0.25 * start.x + 0.5 * control.x + 0.25 * end.x,
    labelY: 0.25 * start.y + 0.5 * control.y + 0.25 * end.y,
  }
}
