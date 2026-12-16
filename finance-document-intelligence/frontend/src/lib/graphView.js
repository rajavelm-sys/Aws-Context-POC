/*
 * What part of the graph is on the canvas, decided from filters, the search, focus mode and expansion.
 * Pure functions (no React), unit tested. Nothing is ever deleted from the model: this only chooses which of its
 * entities and relationships are drawn, and the screen always shows "shown of total".
 */

export const ONTOLOGY_FILTERS = [
  { id: 'hide-schema', label: 'Business data (ontology schema hidden)' },
  { id: 'all', label: 'All entities' },
  { id: 'business-only', label: 'Business entities only' },
  { id: 'schema-only', label: 'Ontology schema only' },
]

export const LAYOUTS = [
  { id: 'hierarchical', label: 'Hierarchical' },
  { id: 'force', label: 'Force-directed' },
  { id: 'radial', label: 'Radial' },
]

/** The layout option for the `layoutGraph` direction setting. */
export const LAYOUT_DIRECTION = { hierarchical: 'levels', force: 'force', radial: 'radial' }

export const DEFAULT_VIEW = {
  ontology: 'hide-schema',
  type: 'all',
  hiddenTypes: new Set(),
  focusId: null,
  focusDepth: 1,
  extra: new Set(),
}

/** The default layout: levels read best while the picture is small; a bigger one needs the force layout to spread out. */
export function defaultLayout(visibleCount) {
  return visibleCount > 60 ? 'force' : 'hierarchical'
}

const adjacencyCache = new WeakMap()

/** id -> Set of ids of the entities it shares a relationship with (either direction). Cached per model. */
export function adjacencyOf(model) {
  let adjacency = adjacencyCache.get(model)
  if (!adjacency) {
    adjacency = new Map(model.nodes.map((node) => [node.id, new Set()]))
    for (const edge of model.edges) {
      adjacency.get(edge.source)?.add(edge.target)
      adjacency.get(edge.target)?.add(edge.source)
    }
    adjacencyCache.set(model, adjacency)
  }
  return adjacency
}

/** The entity and everything within `depth` relationships of it. */
export function neighbourhood(model, id, depth = 1) {
  const adjacency = adjacencyOf(model)
  const seen = new Set(adjacency.has(id) ? [id] : [])
  let frontier = [...seen]
  for (let step = 0; step < depth; step += 1) {
    const next = []
    for (const current of frontier) {
      for (const other of adjacency.get(current) ?? []) {
        if (!seen.has(other)) {
          seen.add(other)
          next.push(other)
        }
      }
    }
    frontier = next
  }
  return seen
}

function passesOntology(node, filter) {
  switch (filter) {
    case 'all':
      return true
    case 'schema-only':
      return node.category === 'schema'
    case 'business-only':
      return node.category === 'business'
    default:
      return node.category !== 'schema'
  }
}

/** The ids of the entities to draw. In focus mode: the focused entity's neighbourhood. Otherwise: the filtered entities plus any revealed ones. */
export function computeVisible(model, view) {
  if (view.focusId) {
    if (model.nodes.some((node) => node.id === view.focusId)) return neighbourhood(model, view.focusId, view.focusDepth)
  }
  const ids = new Set()
  for (const node of model.nodes) {
    if (!passesOntology(node, view.ontology)) continue
    if (view.type !== 'all' && node.type !== view.type) continue
    if (view.hiddenTypes.has(node.type)) continue
    ids.add(node.id)
  }
  for (const id of view.extra) ids.add(id)
  return ids
}

/** The drawn entities and relationships, and the numbers for "shown of total". */
export function visibleParts(model, ids) {
  const nodes = model.nodes.filter((node) => ids.has(node.id))
  const edges = model.edges.filter((edge) => ids.has(edge.source) && ids.has(edge.target))
  return {
    nodes,
    edges,
    counts: { nodes: nodes.length, totalNodes: model.nodes.length, edges: edges.length, totalEdges: model.edges.length },
  }
}

/** Same ids give the same key, whatever the order they were added in. It names a layout so that it can be reused. */
export function idsKey(ids) {
  return [...ids].sort().join('\u0001')
}

/** A short, stable key for a long string of ids (FNV-1a), so the layout cache does not hold huge strings. */
export function hashKey(text) {
  let hash = 0x811c9dc5
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return `${text.length}:${hash.toString(36)}`
}

/** Entities whose name, type or id contains the text. Searches the WHOLE graph, including entities the filters hide. */
export function searchEntities(model, query, limit = 50) {
  const needle = String(query ?? '').trim().toLowerCase()
  if (!needle) return []
  const starts = []
  const contains = []
  for (const node of model.nodes) {
    const name = node.label.toLowerCase()
    if (name.startsWith(needle)) starts.push(node)
    else if (name.includes(needle) || node.type.toLowerCase().includes(needle) || String(node.id).toLowerCase().includes(needle)) contains.push(node)
  }
  return [...starts, ...contains].slice(0, limit)
}

/** Why an entity is not on the canvas, for the hint next to a search result. Null when it is drawn. */
export function hiddenReason(node, ids, view) {
  if (ids.has(node.id)) return null
  if (view.focusId) return 'outside the focused neighbourhood'
  if (view.hiddenTypes.has(node.type)) return `${node.type} is turned off in the legend`
  if (view.type !== 'all' && node.type !== view.type) return 'excluded by the entity type filter'
  return 'excluded by the ontology filter'
}

/** Counts per type among the entities that are drawn, for the legend. */
export function visibleTypeCounts(nodes) {
  const counts = new Map()
  for (const node of nodes) counts.set(node.type, (counts.get(node.type) || 0) + 1)
  return counts
}
