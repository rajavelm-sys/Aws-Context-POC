import assert from 'node:assert/strict'
import { test } from 'node:test'
import { MAX_RADIUS, MIN_RADIUS, createSimulation, estimateLabelWidth, layoutForces, radiusFor } from '../src/lib/forceLayout.js'

// A small seeded random generator, so "random" graphs are the same on every run.
function random(seed) {
  let state = seed >>> 0
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0
    return state / 2 ** 32
  }
}

const node = (id, degree = 1, label = id) => ({ id, radius: radiusFor(degree), labelWidth: estimateLabelWidth(label) })

/** Boxes as the layout sees them: the circle, then the name to its right. */
function boxesOf(nodes, positions, { labelGap = 6, labelHeight = 16 } = {}) {
  return nodes.map((n) => {
    const p = positions.get(n.id)
    const half = Math.max(n.radius, labelHeight / 2)
    return { id: n.id, left: p.x - n.radius, right: p.x + n.radius + labelGap + n.labelWidth, top: p.y - half, bottom: p.y + half }
  })
}
function overlapCount(boxes) {
  let count = 0
  for (let i = 0; i < boxes.length; i += 1) {
    for (let j = i + 1; j < boxes.length; j += 1) {
      const a = boxes[i]
      const b = boxes[j]
      if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) count += 1
    }
  }
  return count
}
const mean = (values) => values.reduce((sum, value) => sum + value, 0) / values.length

/** `groups` hubs, each with `leaves` leaves, plus `isolated` entities that have no relationship. */
function stars(groups, leaves, isolated = 0) {
  const nodes = []
  const links = []
  for (let g = 0; g < groups; g += 1) {
    nodes.push(node(`hub${g}`, leaves, `Hub number ${g}`))
    for (let l = 0; l < leaves; l += 1) {
      nodes.push(node(`hub${g}-leaf${l}`, 1, `Leaf ${g}-${l} of a group`))
      links.push({ source: `hub${g}`, target: `hub${g}-leaf${l}` })
    }
  }
  for (let i = 0; i < isolated; i += 1) nodes.push(node(`alone${i}`, 0, `Unconnected ${i}`))
  return { nodes, links }
}

test('the circle grows with the number of relationships, within fixed limits', () => {
  assert.equal(radiusFor(0), MIN_RADIUS)
  assert.ok(radiusFor(1) > radiusFor(0))
  assert.ok(radiusFor(9) > radiusFor(4))
  assert.equal(radiusFor(10_000), MAX_RADIUS)
  assert.equal(radiusFor(-3), MIN_RADIUS)
})

test('the width of a name grows with its length and stops growing where the name is cut on screen', () => {
  assert.ok(estimateLabelWidth('Nova Industrial Components') > estimateLabelWidth('Nova'))
  assert.equal(estimateLabelWidth('x'.repeat(200)), estimateLabelWidth('y'.repeat(60)))
  assert.ok(Number.isFinite(estimateLabelWidth(undefined)))
})

test('every entity is placed exactly once, with finite coordinates, and none is added', () => {
  const { nodes, links } = stars(5, 4, 3)
  const positions = layoutForces(nodes, links)
  assert.equal(positions.size, nodes.length)
  assert.deepEqual([...positions.keys()].sort(), nodes.map((n) => n.id).sort())
  for (const p of positions.values()) assert.ok(Number.isFinite(p.x) && Number.isFinite(p.y))
})

test('no circle or name overlaps another, across many random graphs', () => {
  for (let seed = 1; seed <= 12; seed += 1) {
    const next = random(seed)
    const count = 8 + Math.floor(next() * 70)
    const degrees = new Map()
    const links = []
    for (let i = 1; i < count; i += 1) {
      if (next() < 0.8) {
        const other = Math.floor(next() * i)
        links.push({ source: `n${i}`, target: `n${other}` })
        degrees.set(`n${i}`, (degrees.get(`n${i}`) ?? 0) + 1)
        degrees.set(`n${other}`, (degrees.get(`n${other}`) ?? 0) + 1)
      }
    }
    const nodes = Array.from({ length: count }, (_, i) => node(`n${i}`, degrees.get(`n${i}`) ?? 0, `Entity name ${'x'.repeat(Math.floor(next() * 20))}`))
    assert.equal(overlapCount(boxesOf(nodes, layoutForces(nodes, links))), 0, `seed ${seed}, ${count} entities`)
  }
})

test('entities that are related sit much closer together than entities that are not', () => {
  const { nodes, links } = stars(8, 3)
  const positions = layoutForces(nodes, links)
  const linked = new Set(links.map((l) => [l.source, l.target].sort().join('|')))
  const near = []
  const far = []
  for (let i = 0; i < nodes.length; i += 1) {
    for (let j = i + 1; j < nodes.length; j += 1) {
      const a = positions.get(nodes[i].id)
      const b = positions.get(nodes[j].id)
      const distance = Math.hypot(a.x - b.x, a.y - b.y)
      ;(linked.has([nodes[i].id, nodes[j].id].sort().join('|')) ? near : far).push(distance)
    }
  }
  assert.ok(mean(far) > mean(near) * 2.5, `unrelated ${mean(far).toFixed(0)} vs related ${mean(near).toFixed(0)}`)
})

test('a group stays together: its entities are nearer to each other than to another group', () => {
  const { nodes, links } = stars(6, 4)
  const positions = layoutForces(nodes, links)
  const centre = (g) => {
    const members = nodes.filter((n) => n.id.startsWith(`hub${g}`)).map((n) => positions.get(n.id))
    return { x: mean(members.map((p) => p.x)), y: mean(members.map((p) => p.y)), members }
  }
  for (let g = 0; g < 6; g += 1) {
    const own = centre(g)
    const spread = Math.max(...own.members.map((p) => Math.hypot(p.x - own.x, p.y - own.y)))
    for (let other = 0; other < 6; other += 1) {
      if (other === g) continue
      const away = centre(other)
      assert.ok(Math.hypot(own.x - away.x, own.y - away.y) > spread, `group ${g} is not apart from group ${other}`)
    }
  }
})

test('unconnected entities are placed apart from each other, and from the connected ones', () => {
  const { nodes, links } = stars(3, 3, 6)
  const positions = layoutForces(nodes, links)
  const alone = nodes.filter((n) => n.id.startsWith('alone'))
  const spots = alone.map((n) => positions.get(n.id))
  for (let i = 0; i < spots.length; i += 1) {
    for (let j = i + 1; j < spots.length; j += 1) assert.ok(Math.hypot(spots[i].x - spots[j].x, spots[i].y - spots[j].y) > 30)
  }
  assert.equal(overlapCount(boxesOf(nodes, positions)), 0)
})

test('the drawing stays compact: a graph of about 45 entities fits in roughly one screen', () => {
  const { nodes, links } = stars(12, 3, 6)
  const positions = [...layoutForces(nodes, links).values()]
  const width = Math.max(...positions.map((p) => p.x)) - Math.min(...positions.map((p) => p.x))
  const height = Math.max(...positions.map((p) => p.y)) - Math.min(...positions.map((p) => p.y))
  assert.ok(width < 1300 && height < 1300, `${width.toFixed(0)} x ${height.toFixed(0)}`)
})

test('the same graph gives the same drawing, whatever the order of the input, and on every run', () => {
  const { nodes, links } = stars(6, 3, 2)
  const first = layoutForces(nodes, links)
  const shuffled = layoutForces([...nodes].reverse(), [...links].reverse())
  const again = layoutForces(nodes, links)
  for (const n of nodes) {
    assert.deepEqual(shuffled.get(n.id), first.get(n.id))
    assert.deepEqual(again.get(n.id), first.get(n.id))
  }
})

test('a relationship to an entity that is not there, to itself, or listed twice does not break the layout', () => {
  const nodes = [node('a'), node('b')]
  const positions = layoutForces(nodes, [
    { source: 'a', target: 'missing' },
    { source: 'a', target: 'a' },
    { source: 'a', target: 'b' },
    { source: 'b', target: 'a' },
    { source: 'a', target: 'b' },
  ])
  assert.equal(positions.size, 2)
  for (const p of positions.values()) assert.ok(Number.isFinite(p.x) && Number.isFinite(p.y))
})

test('empty input gives an empty drawing, and one entity is placed alone', () => {
  assert.equal(layoutForces([], []).size, 0)
  const one = layoutForces([node('only', 0)], [])
  assert.equal(one.size, 1)
  assert.ok(Number.isFinite(one.get('only').x))
})

test('two entities given the same start position are still separated', () => {
  const nodes = [node('a'), node('b'), node('c')]
  const seed = new Map(nodes.map((n) => [n.id, { x: 0, y: 0 }]))
  const positions = layoutForces(nodes, [], { seed })
  assert.equal(overlapCount(boxesOf(nodes, positions)), 0)
})

test('a dragged entity stays exactly where it is put, and the others make room', () => {
  const { nodes, links } = stars(4, 3)
  const sim = createSimulation(nodes, links).settle()
  const before = sim.positions()
  const target = before.get('hub1')
  sim.fix('hub0', target.x + 5, target.y + 5) // dropped almost on top of another hub
  sim.reheat(0.4)
  for (let step = 0; step < 300; step += 1) sim.tick()
  sim.relax()
  const after = sim.positions()
  assert.deepEqual(after.get('hub0'), { x: target.x + 5, y: target.y + 5 })
  assert.ok(sim.isFixed('hub0'))
  assert.equal(overlapCount(boxesOf(nodes, after)), 0)
  const moved = Math.hypot(after.get('hub1').x - before.get('hub1').x, after.get('hub1').y - before.get('hub1').y)
  assert.ok(moved > 5, 'the entity it was dropped onto gave way')
})

test('a released entity moves again, and "release all" lets every entity move', () => {
  const { nodes, links } = stars(3, 2)
  const sim = createSimulation(nodes, links).settle()
  sim.fix('hub0', 900, 900)
  assert.ok(sim.isFixed('hub0'))
  sim.release('hub0')
  assert.ok(!sim.isFixed('hub0'))
  sim.fix('hub1', 1, 1)
  sim.fix('hub2', 2, 2)
  sim.releaseAll()
  assert.ok(!sim.isFixed('hub1') && !sim.isFixed('hub2'))
  assert.doesNotThrow(() => sim.fix('not-there', 0, 0))
})

test('entities that already had a place move only a little when the set of entities changes', () => {
  const { nodes, links } = stars(5, 3)
  const first = layoutForces(nodes, links)
  const kept = nodes.filter((n) => !n.id.startsWith('hub4'))
  const keptLinks = links.filter((l) => !l.source.startsWith('hub4'))
  const second = layoutForces(kept, keptLinks, { seed: first })
  const shifts = kept.map((n) => Math.hypot(second.get(n.id).x - first.get(n.id).x, second.get(n.id).y - first.get(n.id).y))
  assert.ok(mean(shifts) < 160, `mean shift ${mean(shifts).toFixed(0)}`)
  const fresh = layoutForces(kept, keptLinks)
  const freshShifts = kept.map((n) => Math.hypot(fresh.get(n.id).x - first.get(n.id).x, fresh.get(n.id).y - first.get(n.id).y))
  assert.ok(mean(shifts) <= mean(freshShifts) + 1, 'a seeded layout is never further from the old one than a fresh layout')
})

test('a new entity starts beside the entity it is related to, not at a far corner', () => {
  const nodes = [node('hub', 3), node('a'), node('b'), node('new')]
  const seed = new Map([
    ['hub', { x: 0, y: 0 }],
    ['a', { x: 120, y: 0 }],
    ['b', { x: -120, y: 0 }],
  ])
  const sim = createSimulation(nodes, [
    { source: 'hub', target: 'a' },
    { source: 'hub', target: 'b' },
    { source: 'hub', target: 'new' },
  ], { seed })
  const start = sim.positions().get('new')
  assert.ok(Math.hypot(start.x, start.y) < 200, `${start.x.toFixed(0)}, ${start.y.toFixed(0)}`)
})

test('the layout of 400 entities finishes in reasonable time and leaves no overlap', () => {
  const nodes = Array.from({ length: 400 }, (_, i) => node(`n${i}`, 2, `Entity ${i}`))
  const links = []
  for (let i = 1; i < 400; i += 1) links.push({ source: `n${i}`, target: `n${Math.floor(i / 3)}` })
  const started = Date.now()
  const positions = layoutForces(nodes, links)
  assert.ok(Date.now() - started < 6000, `${Date.now() - started} ms`)
  assert.equal(overlapCount(boxesOf(nodes, positions)), 0)
})
