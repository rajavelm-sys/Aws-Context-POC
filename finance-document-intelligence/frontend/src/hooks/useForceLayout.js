import { useCallback, useEffect, useRef, useState } from 'react'
import { createSimulation } from '../lib/forceLayout.js'

const TICKS_PER_FRAME = 4

/**
 * Lay the entities out from nothing, or from where they were: an entity that was already drawn keeps roughly its place, a pinned
 * (dragged) one stays exactly where it was dropped, and a new one starts beside a neighbour. Settled before it is returned, so the
 * first drawing is already at rest and is the same on every load.
 */
function build(nodes, links, previous, options) {
  const sim = createSimulation(nodes, links, { ...options, seed: previous ? new Map(previous.positions) : undefined })
  const pinned = new Map(previous ? previous.pinned : [])
  for (const [id, place] of pinned) sim.fix(id, place.x, place.y) // an id that is no longer drawn is ignored
  sim.settle()
  return { sim, positions: sim.positions(), pinned }
}

/**
 * Positions for the drawn entities, from a force simulation (see lib/forceLayout.js).
 *
 * After the first drawing the simulation is only woken up by a person dragging an entity: the dragged entity stays where it is
 * dropped (it is "pinned"), and the others move out of its way. When the set of drawn entities changes (a filter, the legend,
 * focus mode) the layout is worked out again from the places the entities had. `reset()` forgets every place and every pin and lays
 * the graph out again from scratch.
 *
 * `nodes` is [{id, radius, labelWidth}], `links` is [{source, target}]. Both must keep their identity between renders unless the
 * drawn entities change (build them with useMemo). `options` are the settings of the simulation (for example `aspect`); it is read
 * when a layout is worked out, so it should not change while the graph is shown.
 * Returns { positions: Map(id -> centre {x, y}), drag(id, x, y), drop(), reset(), epoch }. `epoch` changes on every reset.
 */
export function useForceLayout(nodes, links, options) {
  const [layout, setLayout] = useState(() => build(nodes, links, null, options))
  const [source, setSource] = useState({ nodes, links })
  const [epoch, setEpoch] = useState(0)
  const layoutRef = useRef(layout)
  const frameRef = useRef(0)

  // The set of drawn entities changed: lay it out again (adjusting state while rendering, as React recommends for derived state).
  if (source.nodes !== nodes || source.links !== links) {
    setSource({ nodes, links })
    setLayout(build(nodes, links, layout, options))
  }

  useEffect(() => {
    layoutRef.current = layout
    return () => {
      cancelAnimationFrame(frameRef.current)
      frameRef.current = 0
    }
  }, [layout])

  const run = useCallback(() => {
    if (frameRef.current) return
    const step = () => {
      frameRef.current = 0
      const current = layoutRef.current
      const active = current.sim.isActive()
      if (active) for (let i = 0; i < TICKS_PER_FRAME; i += 1) current.sim.tick()
      else current.sim.relax()
      setLayout((previous) => (previous.sim === current.sim ? { ...previous, positions: current.sim.positions() } : previous))
      if (active) frameRef.current = requestAnimationFrame(step)
    }
    frameRef.current = requestAnimationFrame(step)
  }, [])

  const drag = useCallback(
    (id, x, y) => {
      const current = layoutRef.current
      current.sim.fix(id, x, y)
      current.pinned.set(id, { x, y })
      current.sim.reheat(0.25)
      // The dragged entity follows the pointer in this very render; the others follow on the next frames.
      setLayout((previous) => (previous.sim === current.sim ? { ...previous, positions: current.sim.positions() } : previous))
      run()
    },
    [run],
  )

  /**
   * The person let go of the entity. Run the simulation to rest at once and clear every overlap, so the drawing settles even when
   * no animation frame is delivered (a background tab, or a browser that paints rarely).
   */
  const drop = useCallback(() => {
    const current = layoutRef.current
    cancelAnimationFrame(frameRef.current)
    frameRef.current = 0
    for (let i = 0; i < 400 && current.sim.isActive(); i += 1) current.sim.tick()
    current.sim.relax()
    setLayout((previous) => (previous.sim === current.sim ? { ...previous, positions: current.sim.positions() } : previous))
  }, [])

  const reset = useCallback(() => {
    setLayout(build(nodes, links, null, options))
    setEpoch((value) => value + 1)
  }, [nodes, links, options])

  return { positions: layout.positions, drag, drop, reset, epoch }
}
