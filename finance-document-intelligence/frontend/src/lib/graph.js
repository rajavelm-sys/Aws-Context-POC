/*
 * Knowledge Graph logic: turns the GET /api/graph response into what the canvas needs.
 * Pure functions only (no React, no DOM), so they are unit tested with Node's test runner.
 *
 * Nothing here invents data. Entities and relationships come from the API response; the only
 * things computed on the client are display labels, colours and x/y positions.
 */
import { shortId } from './format.js'

export const NODE_WIDTH = 224
export const NODE_HEIGHT = 66

// Space between boxes. Between "levels" it must be wide enough for the relationship label.
const LEVEL_GAP_ACROSS = 80 // levels run left to right
const SIBLING_GAP_ACROSS = 18
const LEVEL_GAP_DOWN = 60 // levels run top to bottom
const SIBLING_GAP_DOWN = 28
const COMPONENT_GAP = 44 // between separate clusters
const CURVE_SPACING = 46 // distance between relationships that join the same two entities

// A typical canvas (the screen leaves about this much beside the details panel). It is used to choose
// between the two flow directions and to shape the packed rows.
export const NOMINAL_VIEW = { width: 640, height: 640 }

// Distinct, readable on white. Types are matched to colours by sorted order, never by name.
export const TYPE_PALETTE = [
  '#2563eb',
  '#059669',
  '#d97706',
  '#7c3aed',
  '#e11d48',
  '#0891b2',
  '#65a30d',
  '#c026d3',
  '#475569',
  '#ea580c',
]
export const UNKNOWN_TYPE_LABEL = 'Unknown'

// Fixed colour of every entity type the finance ontology knows, so a type looks the same on every load and in every
// filter. Types that are not listed here fall back to the palette above, in sorted order.
export const NAMED_TYPE_COLORS = {
  Supplier: '#2563eb', // blue
  Invoice: '#16a34a', // green
  Contract: '#ea580c', // orange
  'Payment Report': '#7c3aed', // purple
  'Payment Policy': '#db2777', // pink
  'Purchase Order': '#0d9488', // teal
  Document: '#dc2626', // red
  Department: '#4338ca', // indigo
  'Approval Requirement': '#059669', // emerald
  'Ontology Class': '#0891b2', // cyan
  'Ontology Property': '#7f8c1a', // olive
  Unknown: '#6b7280', // grey
  'Invoice Line Item': '#84cc16',
  'Payment Term': '#c026d3',
  Approval: '#0ea5e9',
  API: '#475569',
  'Retrieval Instruction': '#ca8a04',
}
const NAMED_COLOR_BY_LOWER = new Map(Object.entries(NAMED_TYPE_COLORS).map(([name, color]) => [name.toLowerCase(), color]))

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
/**
 * The colour of the n-th type (types are taken in sorted order). The first ten use the palette; any further
 * type gets its own hue, spaced by the golden angle so neighbours in the sorted list differ clearly.
 * A graph with ontology classes and properties has more than ten types.
 */
export function typeColor(index) {
  if (index < TYPE_PALETTE.length) return TYPE_PALETTE[index]
  return `hsl(${Math.round((index * 137.508) % 360)} 58% 40%)`
}

// ---------------------------------------------------------------------------------------------
// Labels and properties
// ---------------------------------------------------------------------------------------------
function nonEmptyString(value) {
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : null
}

/** The name AWS Context gave the entity, or a readable fallback built from its type and id. */
export function nodeLabel(node) {
  const named =
    nonEmptyString(node?.name) || nonEmptyString(node?.properties?.name) || nonEmptyString(node?.properties?.title)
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

// ---------------------------------------------------------------------------------------------
// Model: nodes, edges, legend
// ---------------------------------------------------------------------------------------------
const compareNodes = (a, b) =>
  typeOf(a).localeCompare(typeOf(b)) || nodeLabel(a).localeCompare(nodeLabel(b)) || String(a.id).localeCompare(String(b.id))

/**
 * Prepare the API response for drawing.
 * Returns { nodes, edges, types, droppedEdges, selfLoops }:
 *  - nodes:  one entry per entity (duplicates by id removed) with label and colour
 *  - edges:  relationships whose two ends are both present, with a curve offset so that
 *            several relationships between the same two entities do not overlap
 *  - types:  legend entries counted from the entities actually returned
 *  - droppedEdges: relationships that point at an entity the API did not return
 */
export function buildGraphModel(graph) {
  const apiNodes = Array.isArray(graph?.nodes) ? graph.nodes : []
  const apiEdges = Array.isArray(graph?.edges) ? graph.edges : []

  const unique = new Map()
  for (const node of apiNodes) if (node && node.id !== undefined && !unique.has(node.id)) unique.set(node.id, node)
  const ordered = [...unique.values()].sort(compareNodes)

  const labels = [...new Set(ordered.map(typeOf))].sort((a, b) => a.localeCompare(b))
  // Known finance types keep their fixed colour; the others take palette colours in sorted order.
  let spare = 0
  const colorByType = new Map(labels.map((label) => [label, NAMED_COLOR_BY_LOWER.get(label.toLowerCase()) ?? typeColor(spare++)]))

  const nodes = ordered.map((node) => ({
    id: node.id,
    label: nodeLabel(node),
    named: hasOwnName(node),
    type: typeOf(node),
    category: categoryOf(node),
    categoryLabel: CATEGORIES[categoryOf(node)],
    color: colorByType.get(typeOf(node)),
    raw: node,
  }))

  const seenEdges = new Set()
  const kept = []
  let droppedEdges = 0
  for (const edge of apiEdges) {
    if (!edge || !unique.has(edge.source) || !unique.has(edge.target)) {
      droppedEdges += 1
      continue
    }
    const id = edge.id ?? `${edge.source}|${edge.target}|${edge.type ?? ''}`
    if (seenEdges.has(id)) continue
    seenEdges.add(id)
    kept.push({
      id,
      source: edge.source,
      target: edge.target,
      label: nonEmptyString(edge.type_label) || nonEmptyString(edge.type) || 'Related',
      raw: edge,
    })
  }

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
  const types = labels.map((label) => ({ label, color: colorByType.get(label), count: counts.get(label) || 0 }))

  return { nodes, edges: kept, types, droppedEdges, selfLoops }
}

/** Relationships of one entity, for the details panel. */
export function connectionsOf(model, nodeId) {
  const byId = new Map(model.nodes.map((node) => [node.id, node]))
  const result = []
  for (const edge of model.edges) {
    if (edge.source === nodeId && edge.target !== nodeId) {
      result.push({ edgeId: edge.id, label: edge.label, direction: 'out', other: byId.get(edge.target) })
    } else if (edge.target === nodeId && edge.source !== nodeId) {
      result.push({ edgeId: edge.id, label: edge.label, direction: 'in', other: byId.get(edge.source) })
    } else if (edge.source === nodeId && edge.target === nodeId) {
      result.push({ edgeId: edge.id, label: edge.label, direction: 'self', other: byId.get(nodeId) })
    }
  }
  return result.sort((a, b) => a.label.localeCompare(b.label) || a.other.label.localeCompare(b.other.label))
}

// ---------------------------------------------------------------------------------------------
// Layout: connected clusters, drawn level by level, then packed into rows
// ---------------------------------------------------------------------------------------------

const CENTRE_SEARCH_LIMIT = 400 // above this many entities in one cluster, the search for the centre is skipped

/**
 * The entity to start a cluster from: its centre, meaning the one whose farthest entity is closest.
 * That keeps the drawing shallow: a hub is chosen for a star, the middle for a chain. Ties go to the
 * better connected entity, then to the stable sort order. Very large clusters just use the most connected.
 */
function chooseRoot(ids, adjacency, rank) {
  const degree = (id) => adjacency.get(id).length
  const better = (a, b) => degree(b) - degree(a) || rank.get(a) - rank.get(b)
  if (ids.length > CENTRE_SEARCH_LIMIT) return [...ids].sort(better)[0]

  const eccentricity = new Map()
  for (const start of ids) {
    const seen = new Map([[start, 0]])
    const queue = [start]
    let farthest = 0
    for (let head = 0; head < queue.length; head += 1) {
      for (const next of adjacency.get(queue[head])) {
        if (!seen.has(next)) {
          seen.set(next, seen.get(queue[head]) + 1)
          farthest = seen.get(next)
          queue.push(next)
        }
      }
    }
    eccentricity.set(start, farthest)
  }
  return [...ids].sort((a, b) => eccentricity.get(a) - eccentricity.get(b) || better(a, b))[0]
}

/**
 * Lay out one connected cluster. Its centre is the first level; each following level
 * holds the entities one step further away. With `down` false the levels are columns (left to right),
 * with `down` true they are rows (top to bottom).
 * Returns { width, height, positions: [[id, x, y], ...] } relative to the cluster's top-left corner.
 */
function layoutCluster(ids, adjacency, rank, box, down) {
  if (ids.length === 1) return { width: box.width, height: box.height, positions: [[ids[0], 0, 0]] }

  const along = down ? box.height : box.width // size of a box in the direction the levels run
  const across = down ? box.width : box.height // size of a box inside one level
  const levelGap = down ? LEVEL_GAP_DOWN : LEVEL_GAP_ACROSS
  const siblingGap = down ? SIBLING_GAP_DOWN : SIBLING_GAP_ACROSS

  const root = chooseRoot(ids, adjacency, rank)
  const levels = [[root]]
  const level = new Map([[root, 0]])
  for (let depth = 0; depth < levels.length; depth += 1) {
    const next = []
    for (const id of levels[depth]) {
      for (const neighbour of adjacency.get(id)) {
        if (!level.has(neighbour)) {
          level.set(neighbour, depth + 1)
          next.push(neighbour)
        }
      }
    }
    if (next.length) levels.push(next)
  }

  // Order each level by the average position of its neighbours in the previous level, so that
  // connected entities sit next to each other and lines cross less.
  for (let depth = 1; depth < levels.length; depth += 1) {
    const previous = new Map(levels[depth - 1].map((id, index) => [id, index]))
    const barycentre = (id) => {
      const positions = adjacency.get(id).filter((n) => previous.has(n)).map((n) => previous.get(n))
      return positions.length ? positions.reduce((s, v) => s + v, 0) / positions.length : Number.MAX_SAFE_INTEGER
    }
    levels[depth].sort((a, b) => barycentre(a) - barycentre(b) || rank.get(a) - rank.get(b))
  }

  const extent = (count) => count * across + (count - 1) * siblingGap
  const widest = Math.max(...levels.map((members) => extent(members.length)))
  const positions = []
  levels.forEach((members, depth) => {
    const start = (widest - extent(members.length)) / 2
    members.forEach((id, index) => {
      const a = depth * (along + levelGap)
      const c = start + index * (across + siblingGap)
      positions.push(down ? [id, c, a] : [id, a, c])
    })
  })
  const length = levels.length * along + (levels.length - 1) * levelGap
  return down ? { width: widest, height: length, positions } : { width: length, height: widest, positions }
}

/** Place clusters in rows, biggest first, wrapping at about the shape of a typical canvas. */
function packClusters(clusters) {
  const order = clusters
    .map((cluster, index) => ({ cluster, index }))
    .sort((a, b) => b.cluster.positions.length - a.cluster.positions.length || a.index - b.index)
    .map((entry) => entry.cluster)
  const area = order.reduce((sum, c) => sum + (c.width + COMPONENT_GAP) * (c.height + COMPONENT_GAP), 0)
  const rowWidth = Math.max(Math.max(...order.map((c) => c.width)), Math.sqrt(area * (NOMINAL_VIEW.width / NOMINAL_VIEW.height)))

  const positions = []
  let x = 0
  let y = 0
  let rowHeight = 0
  let usedWidth = 0
  for (const cluster of order) {
    if (x > 0 && x + cluster.width > rowWidth) {
      x = 0
      y += rowHeight + COMPONENT_GAP
      rowHeight = 0
    }
    for (const [id, px, py] of cluster.positions) positions.push([id, x + px, y + py])
    usedWidth = Math.max(usedWidth, x + cluster.width)
    x += cluster.width + COMPONENT_GAP
    rowHeight = Math.max(rowHeight, cluster.height)
  }
  return { width: usedWidth, height: y + rowHeight, positions }
}

// Level layouts put every entity of one level in one column or row. That is clear for a handful of
// clusters but unreadable when one level holds a hundred entities (the ontology properties of a context).
// From this size up the graph is drawn with a force layout, which places connected entities close together.
export const FORCE_LAYOUT_MIN_NODES = 60
export const FORCE_LAYOUT_MAX_NODES = 400 // 'auto' uses the force layout up to this size; choosing it explicitly has no limit // the force layout is quadratic per step; larger graphs use levels
const FORCE_STEPS = 260
const FORCE_LINK_LENGTH = 300
const FORCE_GAP_X = 44
const FORCE_GAP_Y = 30

/**
 * Fruchterman-Reingold style layout without any randomness: the start positions come from the sorted
 * order, so the same graph always gives the same drawing. Entities repel each other, relationships pull
 * their two ends together, and a weak pull to the middle keeps separate clusters on screen. A last pass
 * moves apart any two boxes that still touch.
 * `sorted` is the node list in layout order and `adjacency` maps id -> sorted neighbour ids.
 */
function forceLayout(sorted, adjacency, box) {
  const count = sorted.length
  const index = new Map(sorted.map((node, i) => [node.id, i]))
  const links = []
  sorted.forEach((node, i) => {
    for (const neighbour of adjacency.get(node.id)) {
      const j = index.get(neighbour)
      if (j > i) links.push([i, j]) // each pair once, in a fixed order
    }
  })

  const k = FORCE_LINK_LENGTH
  const x = new Float64Array(count)
  const y = new Float64Array(count)
  for (let i = 0; i < count; i += 1) {
    const angle = i * 2.399963229728653 // golden angle: an even spiral
    const radius = k * 0.5 * Math.sqrt(i + 0.5)
    x[i] = Math.cos(angle) * radius
    y[i] = Math.sin(angle) * radius
  }

  // Gravity: repulsion from all other entities grows with their number, so the pull to the middle must too, or
  // the drawing drifts apart. It is chosen so that the entities settle in a disc with a bit more area than
  // their boxes need (about 2.5 times); the overlap pass below then removes the remaining contacts.
  const needX = box.width + FORCE_GAP_X
  const needY = box.height + FORCE_GAP_Y
  const targetRadius = Math.sqrt((count * needX * needY * 2.5) / Math.PI)
  const gravity = (count * k * k) / (targetRadius * targetRadius)

  const fx = new Float64Array(count)
  const fy = new Float64Array(count)
  // Each step compares every pair of entities, so a big graph gets fewer steps to stay responsive (about a second at 500).
  const steps = count > 300 ? Math.round(FORCE_STEPS * 0.55) : FORCE_STEPS
  for (let step = 0; step < steps; step += 1) {
    fx.fill(0)
    fy.fill(0)
    for (let i = 0; i < count; i += 1) {
      for (let j = i + 1; j < count; j += 1) {
        const dx = x[i] - x[j]
        const dy = y[i] - y[j]
        const distance = Math.max(Math.hypot(dx, dy), 0.01)
        const push = (k * k) / distance / distance // force / distance, so dx * push is the force along dx
        fx[i] += dx * push
        fy[i] += dy * push
        fx[j] -= dx * push
        fy[j] -= dy * push
      }
    }
    for (const [i, j] of links) {
      const dx = x[i] - x[j]
      const dy = y[i] - y[j]
      const distance = Math.max(Math.hypot(dx, dy), 0.01)
      const pull = distance / k // (distance^2 / k) / distance
      fx[i] -= dx * pull
      fy[i] -= dy * pull
      fx[j] += dx * pull
      fy[j] += dy * pull
    }
    const temperature = k * 0.8 * (1 - step / steps) + 1
    for (let i = 0; i < count; i += 1) {
      fx[i] -= x[i] * gravity
      fy[i] -= y[i] * gravity
      const length = Math.hypot(fx[i], fy[i])
      if (length > 0) {
        const move = Math.min(length, temperature)
        x[i] += (fx[i] / length) * move
        y[i] += (fy[i] / length) * move
      }
    }
  }

  // Separate boxes that still touch, along the axis where they overlap least.
  for (let pass = 0; pass < 600; pass += 1) {
    let moved = false
    for (let i = 0; i < count; i += 1) {
      for (let j = i + 1; j < count; j += 1) {
        const dx = x[j] - x[i]
        const dy = y[j] - y[i]
        const overlapX = needX - Math.abs(dx)
        const overlapY = needY - Math.abs(dy)
        if (overlapX <= 0 || overlapY <= 0) continue
        moved = true
        if (overlapX < overlapY) {
          const shift = (overlapX / 2 + 0.5) * (dx < 0 ? -1 : 1)
          x[i] -= shift
          x[j] += shift
        } else {
          const shift = (overlapY / 2 + 0.5) * (dy < 0 ? -1 : 1)
          y[i] -= shift
          y[j] += shift
        }
      }
    }
    if (!moved) break
  }

  const left = Math.min(...x)
  const top = Math.min(...y)
  return sorted.map((node, i) => [node.id, x[i] - left, y[i] - top])
}

/** Move apart boxes that overlap, along the axis where they overlap least. Mutates the coordinate arrays (box centres). */
function separateBoxes(x, y, needX, needY) {
  const count = x.length
  for (let pass = 0; pass < 600; pass += 1) {
    let moved = false
    for (let i = 0; i < count; i += 1) {
      for (let j = i + 1; j < count; j += 1) {
        const dx = x[j] - x[i]
        const dy = y[j] - y[i]
        const overlapX = needX - Math.abs(dx)
        const overlapY = needY - Math.abs(dy)
        if (overlapX <= 0 || overlapY <= 0) continue
        moved = true
        if (overlapX < overlapY) {
          const shift = (overlapX / 2 + 0.5) * (dx < 0 ? -1 : 1)
          x[i] -= shift
          x[j] += shift
        } else {
          const shift = (overlapY / 2 + 0.5) * (dy < 0 ? -1 : 1)
          y[i] -= shift
          y[j] += shift
        }
      }
    }
    if (!moved) break
  }
}

const RADIAL_RING_GAP = 70

/**
 * One cluster drawn in rings around its centre entity: ring n holds the entities n steps away. Each entity gets the
 * slice of the circle that its own followers need, so a branch stays together and lines run outwards.
 */
function radialCluster(ids, adjacency, rank, box) {
  if (ids.length === 1) return { width: box.width, height: box.height, positions: [[ids[0], 0, 0]] }
  const root = chooseRoot(ids, adjacency, rank)
  const depth = new Map([[root, 0]])
  const children = new Map(ids.map((id) => [id, []]))
  const order = [root]
  for (let head = 0; head < order.length; head += 1) {
    for (const next of adjacency.get(order[head])) {
      if (!depth.has(next)) {
        depth.set(next, depth.get(order[head]) + 1)
        children.get(order[head]).push(next)
        order.push(next)
      }
    }
  }
  const leaves = new Map()
  for (let i = order.length - 1; i >= 0; i -= 1) {
    const kids = children.get(order[i])
    leaves.set(order[i], kids.length ? kids.reduce((sum, kid) => sum + leaves.get(kid), 0) : 1)
  }
  const start = new Map([[root, 0]])
  const span = new Map([[root, 2 * Math.PI]])
  for (const id of order) {
    let angle = start.get(id)
    for (const kid of children.get(id)) {
      const width = (span.get(id) * leaves.get(kid)) / leaves.get(id)
      start.set(kid, angle)
      span.set(kid, width)
      angle += width
    }
  }
  const perRing = new Map()
  for (const id of order) perRing.set(depth.get(id), (perRing.get(depth.get(id)) || 0) + 1)
  const radius = [0]
  for (let ring = 1; ring <= Math.max(...perRing.keys()); ring += 1) {
    const roomForBoxes = (perRing.get(ring) * (box.width + FORCE_GAP_X)) / (2 * Math.PI)
    radius[ring] = Math.max(radius[ring - 1] + box.width + RADIAL_RING_GAP, roomForBoxes)
  }
  const x = new Float64Array(order.length)
  const y = new Float64Array(order.length)
  order.forEach((id, i) => {
    const angle = start.get(id) + span.get(id) / 2
    x[i] = Math.cos(angle) * radius[depth.get(id)]
    y[i] = Math.sin(angle) * radius[depth.get(id)]
  })
  separateBoxes(x, y, box.width + FORCE_GAP_X, box.height + FORCE_GAP_Y)
  const left = Math.min(...x) - box.width / 2
  const top = Math.min(...y) - box.height / 2
  const positions = order.map((id, i) => [id, x[i] - box.width / 2 - left, y[i] - box.height / 2 - top])
  return {
    width: Math.max(...x) - Math.min(...x) + box.width,
    height: Math.max(...y) - Math.min(...y) + box.height,
    positions,
  }
}
function compareNodesForLayout(a, b) {
  return (
    String(a.type ?? '').localeCompare(String(b.type ?? '')) ||
    String(a.label ?? '').localeCompare(String(b.label ?? '')) ||
    String(a.id).localeCompare(String(b.id))
  )
}

/**
 * Compute a top-left position for every node. Deterministic: the same graph always gives the same
 * layout, whatever the order of the input arrays.
 *
 * The graph is drawn both ways (levels left to right, and top to bottom) and the way that can be
 * shown larger in a typical canvas is kept: a long chain reads better top to bottom, a hub with
 * many neighbours reads better left to right. `direction` ('across' or 'down') forces one of them.
 * Returns Map(nodeId -> { x, y }).
 */
export function layoutGraph(nodes, edges, { width = NODE_WIDTH, height = NODE_HEIGHT, direction = 'auto' } = {}) {
  // direction: 'auto' (levels, or force for a big graph), 'levels' (levels only), 'across', 'down', 'force' or 'radial'.
  const result = new Map()
  if (!nodes.length) return result

  const sorted = [...nodes].sort(compareNodesForLayout)
  const rank = new Map(sorted.map((node, index) => [node.id, index]))
  const adjacency = new Map(sorted.map((node) => [node.id, new Set()]))
  for (const edge of edges) {
    if (edge.source === edge.target || !adjacency.has(edge.source) || !adjacency.has(edge.target)) continue
    adjacency.get(edge.source).add(edge.target)
    adjacency.get(edge.target).add(edge.source)
  }
  for (const [id, set] of adjacency) adjacency.set(id, [...set].sort((a, b) => rank.get(a) - rank.get(b)))

  const useForce = direction === 'force' || (direction === 'auto' && sorted.length >= FORCE_LAYOUT_MIN_NODES && sorted.length <= FORCE_LAYOUT_MAX_NODES)
  if (direction === 'levels') direction = 'auto' // the best level direction, never the force layout
  if (useForce) {
    for (const [id, x, y] of forceLayout(sorted, adjacency, { width, height })) result.set(id, { x, y })
    return result
  }

  const seen = new Set()
  const members = []
  for (const node of sorted) {
    if (seen.has(node.id)) continue
    const cluster = []
    const queue = [node.id]
    seen.add(node.id)
    for (let head = 0; head < queue.length; head += 1) {
      cluster.push(queue[head])
      for (const neighbour of adjacency.get(queue[head])) {
        if (!seen.has(neighbour)) {
          seen.add(neighbour)
          queue.push(neighbour)
        }
      }
    }
    members.push(cluster)
  }

  const box = { width, height }
  if (direction === 'radial') {
    for (const [id, x, y] of packClusters(members.map((ids) => radialCluster(ids, adjacency, rank, box))).positions) result.set(id, { x, y })
    return result
  }
  const across = packClusters(members.map((ids) => layoutCluster(ids, adjacency, rank, box, false)))
  const down = packClusters(members.map((ids) => layoutCluster(ids, adjacency, rank, box, true)))
  const shownSize = (packed) => Math.min(NOMINAL_VIEW.width / packed.width, NOMINAL_VIEW.height / packed.height)
  let best = shownSize(down) > shownSize(across) * 1.05 ? down : across // a tie keeps left to right
  if (direction === 'across') best = across
  if (direction === 'down') best = down

  for (const [id, x, y] of best.positions) result.set(id, { x, y })
  return result
}

// ---------------------------------------------------------------------------------------------
// Edge geometry: lines that start and end on the border of the two boxes
// ---------------------------------------------------------------------------------------------
const centre = (rect) => ({ x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 })

/** Where a ray from the centre of `rect` towards `target` leaves the rectangle. */
export function borderPoint(rect, target) {
  const c = centre(rect)
  const dx = target.x - c.x
  const dy = target.y - c.y
  if (dx === 0 && dy === 0) return c
  const scaleX = dx === 0 ? Infinity : rect.width / 2 / Math.abs(dx)
  const scaleY = dy === 0 ? Infinity : rect.height / 2 / Math.abs(dy)
  const scale = Math.min(scaleX, scaleY)
  return { x: c.x + dx * scale, y: c.y + dy * scale }
}

/**
 * SVG path and label position for a relationship between two boxes.
 * `curve` is the sideways offset (px) of the middle of the line; 0 draws a straight line.
 */
export function edgeGeometry(sourceRect, targetRect, curve = 0) {
  if (sourceRect === targetRect || (sourceRect.x === targetRect.x && sourceRect.y === targetRect.y)) {
    // A relationship from an entity to itself (or a stacked pair): a small loop above the box.
    const left = sourceRect.x + sourceRect.width * 0.3
    const right = sourceRect.x + sourceRect.width * 0.7
    const top = sourceRect.y
    return {
      path: `M ${left},${top} C ${left - 30},${top - 56} ${right + 30},${top - 56} ${right},${top}`,
      labelX: (left + right) / 2,
      labelY: top - 42,
    }
  }
  const a = centre(sourceRect)
  const b = centre(targetRect)
  const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
  if (!curve) {
    const start = borderPoint(sourceRect, b)
    const end = borderPoint(targetRect, a)
    return { path: `M ${start.x},${start.y} L ${end.x},${end.y}`, labelX: (start.x + end.x) / 2, labelY: (start.y + end.y) / 2 }
  }
  const length = Math.hypot(b.x - a.x, b.y - a.y) || 1
  const normal = { x: -(b.y - a.y) / length, y: (b.x - a.x) / length }
  // For a quadratic curve the middle sits halfway to the control point, so double the offset.
  const control = { x: mid.x + normal.x * curve * 2, y: mid.y + normal.y * curve * 2 }
  const start = borderPoint(sourceRect, control)
  const end = borderPoint(targetRect, control)
  return {
    path: `M ${start.x},${start.y} Q ${control.x},${control.y} ${end.x},${end.y}`,
    labelX: 0.25 * start.x + 0.5 * control.x + 0.25 * end.x,
    labelY: 0.25 * start.y + 0.5 * control.y + 0.25 * end.y,
  }
}
