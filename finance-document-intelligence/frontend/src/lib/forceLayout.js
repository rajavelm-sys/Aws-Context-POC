/*
 * Force-directed layout for the Knowledge Graph canvas. Pure functions only (no React, no DOM), so it is unit tested with Node's
 * test runner.
 *
 * What it does with the entities and relationships it is given: relationships pull their two entities together like springs, every
 * entity pushes the others away, and a weak pull to the middle keeps unconnected entities on the canvas. Each entity is a circle with
 * its name beside it, and the two are kept apart as one box, so neither circles nor names pile up.
 *
 * It never adds, removes or renames anything: the positions are computed for exactly the entities it receives.
 *
 * Deterministic: the start positions come from the sorted order, never from Math.random, so the same graph always gives the same
 * drawing, whatever the order of the input.
 *
 * The simulation can be run to rest once (`settle`) for the first drawing, and then kept alive while a person drags an entity: a
 * dragged entity is fixed where the pointer puts it (`fix`), the simulation is warmed up (`reheat`) and the others move out of the way.
 */

const GOLDEN_ANGLE = 2.399963229728653

export const DEFAULTS = {
  // How far apart two connected entities rest, beyond their own radii.
  linkDistance: 62,
  // Push between entities: bigger circles push harder. Beyond `repulsionRange` entities no longer push each other, so separate
  // clusters settle near each other instead of being driven to the far corners of the canvas.
  repulsion: 2600,
  repulsionRange: 250,
  // Pull towards the middle. Weak, but enough to keep unconnected entities on the canvas.
  gravity: 0.24,
  // Width divided by height of the area the drawing will be shown in. The pull is stronger vertically when it is above 1, so the drawing
  // is wider than it is tall, like a screen, and fills it better when it is fitted.
  aspect: 1,
  // Share of the speed that is kept from one step to the next.
  velocityKept: 0.6,
  alphaDecay: 1 - Math.pow(0.001, 1 / 320),
  alphaMin: 0.001,
  // Space kept free around the circle and its name.
  padding: 5,
  // The gap between a circle and its name, and the height of a name.
  labelGap: 6,
  labelHeight: 16,
  // Entities with a start position (from an earlier drawing) begin with less energy, so they move only a little.
  seededAlpha: 0.3,
}

/** Width of a name on the canvas (px), estimated from its length. The name is cut to `maxChars` characters on screen. */
export const MAX_LABEL_CHARS = 26
export function estimateLabelWidth(label) {
  const length = Math.min(String(label ?? '').length, MAX_LABEL_CHARS)
  return Math.round(length * 6.6 + 4)
}

/** The radius of an entity's circle: bigger the more relationships it has. An entity with none gets the smallest circle. */
export const MIN_RADIUS = 9
export const MAX_RADIUS = 26
export function radiusFor(degree) {
  return Math.round(Math.min(MAX_RADIUS, MIN_RADIUS + 4.2 * Math.sqrt(Math.max(degree, 0))) * 10) / 10
}

/**
 * @param {{id: string, radius: number, labelWidth: number}[]} nodes
 * @param {{source: string, target: string}[]} links  relationships; a link whose end is not in `nodes` is ignored
 * @param {{seed?: Map<string, {x: number, y: number}>} & Partial<typeof DEFAULTS>} [options]
 */
export function createSimulation(nodes, links, options = {}) {
  const { seed, ...overrides } = options
  const opt = { ...DEFAULTS, ...overrides }

  // Work in a fixed order, so that the result does not depend on the order of the input.
  const known = new Set(nodes.map((node) => node.id))
  const pairs = new Set()
  const connections = []
  for (const link of links) {
    if (link.source === link.target || !known.has(link.source) || !known.has(link.target)) continue
    const key = [link.source, link.target].sort().join('\u0000')
    if (pairs.has(key)) continue // a second relationship between the same two entities adds no pull
    pairs.add(key)
    connections.push([link.source, link.target])
  }
  const degreeById = new Map(nodes.map((node) => [node.id, 0]))
  for (const [a, b] of connections) {
    degreeById.set(a, degreeById.get(a) + 1)
    degreeById.set(b, degreeById.get(b) + 1)
  }
  const sorted = [...nodes].sort((a, b) => degreeById.get(b.id) - degreeById.get(a.id) || String(a.id).localeCompare(String(b.id)))
  const count = sorted.length
  const index = new Map(sorted.map((node, i) => [node.id, i]))
  const radius = Float64Array.from(sorted, (node) => node.radius)
  const labelWidth = Float64Array.from(sorted, (node) => node.labelWidth ?? 0)
  const degree = Int32Array.from(sorted, (node) => degreeById.get(node.id))
  // The springs are applied one after the other, so their order changes the result: put them in an order that depends only on
  // the entities, never on the order the relationships arrived in.
  const ordered = connections
    .map(([a, b]) => [index.get(a), index.get(b)].sort((p, q) => p - q))
    .sort((p, q) => p[0] - q[0] || p[1] - q[1])
  const sources = Int32Array.from(ordered, ([a]) => a)
  const targets = Int32Array.from(ordered, ([, b]) => b)
  const neighbours = Array.from({ length: count }, () => [])
  for (const [a, b] of ordered) {
    neighbours[a].push(b)
    neighbours[b].push(a)
  }

  const x = new Float64Array(count)
  const y = new Float64Array(count)
  const vx = new Float64Array(count)
  const vy = new Float64Array(count)
  const fixed = new Uint8Array(count)
  const fixedX = new Float64Array(count)
  const fixedY = new Float64Array(count)

  // Start positions: an entity that already had a place keeps it; one that is new starts beside a neighbour that has one;
  // every other entity starts on a spiral (hubs first, so they begin near the middle).
  let seeded = 0
  const placed = new Uint8Array(count)
  sorted.forEach((node, i) => {
    const place = seed?.get(node.id)
    if (place && Number.isFinite(place.x) && Number.isFinite(place.y)) {
      x[i] = place.x
      y[i] = place.y
      placed[i] = 1
      seeded += 1
    }
  })
  sorted.forEach((_, i) => {
    if (placed[i]) return
    const anchor = neighbours[i].find((j) => placed[j])
    const angle = i * GOLDEN_ANGLE
    if (anchor !== undefined) {
      const away = radius[i] + radius[anchor] + opt.linkDistance
      x[i] = x[anchor] + Math.cos(angle) * away
      y[i] = y[anchor] + Math.sin(angle) * away
    } else {
      const spiral = 78 * Math.sqrt(i + 0.5)
      x[i] = Math.cos(angle) * spiral
      y[i] = Math.sin(angle) * spiral
    }
  })

  const rangeSquared = opt.repulsionRange * opt.repulsionRange
  let alpha = 1
  const startAlpha = seeded > 0 ? opt.seededAlpha : 1
  alpha = startAlpha

  /** Move apart the boxes (circle plus name) that touch, along the axis where they overlap least. Returns whether anything moved. */
  function separate(rate) {
    let moved = false
    for (let i = 0; i < count; i += 1) {
      const halfHeightI = Math.max(radius[i], opt.labelHeight / 2) + opt.padding
      for (let j = i + 1; j < count; j += 1) {
        const halfHeightJ = Math.max(radius[j], opt.labelHeight / 2) + opt.padding
        // Each box spans from the left of the circle to the end of the name on the right.
        const leftI = x[i] - radius[i] - opt.padding
        const rightI = x[i] + radius[i] + opt.labelGap + labelWidth[i] + opt.padding
        const leftJ = x[j] - radius[j] - opt.padding
        const rightJ = x[j] + radius[j] + opt.labelGap + labelWidth[j] + opt.padding
        const overlapX = Math.min(rightI, rightJ) - Math.max(leftI, leftJ)
        const overlapY = halfHeightI + halfHeightJ - Math.abs(y[j] - y[i])
        if (overlapX <= 0 || overlapY <= 0) continue
        moved = true
        // Equal weights unless one of them is fixed (a dragged entity does not give way).
        const wi = fixed[i] ? 0 : fixed[j] ? 1 : 0.5
        const wj = fixed[j] ? 0 : fixed[i] ? 1 : 0.5
        if (overlapY <= overlapX) {
          const direction = y[j] - y[i] >= 0 ? 1 : -1
          const shift = (overlapY + 0.5) * rate
          y[i] -= direction * shift * wi
          y[j] += direction * shift * wj
        } else {
          const centreI = (leftI + rightI) / 2
          const centreJ = (leftJ + rightJ) / 2
          const direction = centreJ - centreI >= 0 ? 1 : -1
          const shift = (overlapX + 0.5) * rate
          x[i] -= direction * shift * wi
          x[j] += direction * shift * wj
        }
      }
    }
    return moved
  }

  function pinFixed() {
    for (let i = 0; i < count; i += 1) {
      if (fixed[i]) {
        x[i] = fixedX[i]
        y[i] = fixedY[i]
        vx[i] = 0
        vy[i] = 0
      }
    }
  }

  function tick() {
    alpha += (0 - alpha) * opt.alphaDecay

    // Repulsion: every entity pushes every other one away; the push shrinks with distance.
    for (let i = 0; i < count; i += 1) {
      for (let j = i + 1; j < count; j += 1) {
        let dx = x[j] - x[i]
        let dy = y[j] - y[i]
        let d2 = dx * dx + dy * dy
        if (d2 < 1) {
          // Two entities on the same spot: separate them along a fixed, different direction for each pair.
          const angle = (i * 31 + j) * GOLDEN_ANGLE
          dx = Math.cos(angle)
          dy = Math.sin(angle)
          d2 = 1
        }
        if (d2 > rangeSquared) continue
        const push = (opt.repulsion * alpha) / d2
        const sizeI = (radius[i] + 8) / 20
        const sizeJ = (radius[j] + 8) / 20
        vx[i] -= dx * push * sizeJ
        vy[i] -= dy * push * sizeJ
        vx[j] += dx * push * sizeI
        vy[j] += dy * push * sizeI
      }
    }

    // Relationships: a spring that rests at the two radii plus `linkDistance`.
    for (let k = 0; k < sources.length; k += 1) {
      const a = sources[k]
      const b = targets[k]
      let dx = x[b] + vx[b] - x[a] - vx[a]
      let dy = y[b] + vy[b] - y[a] - vy[a]
      const distance = Math.hypot(dx, dy) || 1
      const rest = radius[a] + radius[b] + opt.linkDistance
      const pull = ((distance - rest) / distance) * alpha * (1 / Math.min(degree[a], degree[b]))
      dx *= pull
      dy *= pull
      const share = degree[a] / (degree[a] + degree[b]) // the better connected entity moves less
      vx[b] -= dx * share
      vy[b] -= dy * share
      vx[a] += dx * (1 - share)
      vy[a] += dy * (1 - share)
    }

    // Move, with friction, and a weak pull to the middle.
    for (let i = 0; i < count; i += 1) {
      vx[i] -= x[i] * opt.gravity * alpha
      vy[i] -= y[i] * opt.gravity * opt.aspect * alpha
      vx[i] *= opt.velocityKept
      vy[i] *= opt.velocityKept
      x[i] += vx[i]
      y[i] += vy[i]
    }
    pinFixed()
    separate(0.6)
    pinFixed()
  }

  const sim = {
    tick,
    /** Run until the drawing is at rest, then remove any contact that is left. */
    settle(maxTicks = 600) {
      alpha = startAlpha
      for (let step = 0; step < maxTicks && alpha > opt.alphaMin; step += 1) tick()
      sim.relax()
      return sim
    },
    /** Remove every remaining overlap between two boxes. */
    relax(maxPasses = 2500) {
      for (let pass = 0; pass < maxPasses; pass += 1) {
        const moved = separate(1.08) // a little more than the overlap, so a crowded set of boxes settles instead of creeping
        pinFixed()
        if (!moved) break
      }
      return sim
    },
    /** Give the simulation energy again (a dragged entity makes the others move). */
    reheat(value = 0.3) {
      alpha = Math.max(alpha, value)
    },
    isActive: () => alpha > opt.alphaMin,
    alpha: () => alpha,
    /** Hold an entity at a place (its centre). */
    fix(id, px, py) {
      const i = index.get(id)
      if (i === undefined) return
      fixed[i] = 1
      fixedX[i] = px
      fixedY[i] = py
      x[i] = px
      y[i] = py
      vx[i] = 0
      vy[i] = 0
    },
    release(id) {
      const i = index.get(id)
      if (i !== undefined) fixed[i] = 0
    },
    releaseAll() {
      fixed.fill(0)
    },
    isFixed: (id) => index.has(id) && fixed[index.get(id)] === 1,
    /** id -> {x, y}: the centre of every entity. */
    positions() {
      return new Map(sorted.map((node, i) => [node.id, { x: x[i], y: y[i] }]))
    },
    count,
  }
  return sim
}

/** Convenience: the settled positions of a graph (centres), for tests and for the first drawing. */
export function layoutForces(nodes, links, options) {
  return createSimulation(nodes, links, options).settle().positions()
}

/** Distance between two entities' circle edges; negative when they touch. */
export function gapBetween(a, b, radiusA, radiusB) {
  return Math.hypot(a.x - b.x, a.y - b.y) - radiusA - radiusB
}
