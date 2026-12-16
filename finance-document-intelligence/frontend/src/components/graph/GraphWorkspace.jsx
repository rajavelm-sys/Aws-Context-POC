import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Background, BackgroundVariant, Controls, MarkerType, MiniMap, Panel, ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react'
import { Crosshair, Expand, Maximize, X } from 'lucide-react'
import '@xyflow/react/dist/style.css'
import { NODE_HEIGHT, NODE_WIDTH, layoutGraph } from '../../lib/graph.js'
import {
  DEFAULT_VIEW,
  LAYOUT_DIRECTION,
  adjacencyOf,
  computeVisible,
  defaultLayout,
  hashKey,
  idsKey,
  neighbourhood,
  searchEntities,
  visibleParts,
  visibleTypeCounts,
} from '../../lib/graphView.js'
import { pluralize } from '../../lib/format.js'
import EntityNode from './EntityNode.jsx'
import EntityPanel from './EntityPanel.jsx'
import GraphLegend from './GraphLegend.jsx'
import GraphToolbar from './GraphToolbar.jsx'
import RelationshipEdge from './RelationshipEdge.jsx'

// Defined once, outside any component: React Flow compares these objects by identity.
const NODE_TYPES = { entity: EntityNode }
const EDGE_TYPES = { relationship: RelationshipEdge }
// In this React Flow version a plain number is a size in pixels, so the margin is given as a percentage.
const FIT = { padding: '6%', maxZoom: 1.1 }
const SEARCH_DELAY_MS = 200

// Layouts are worked out once per (layout, set of drawn entities) and kept, so going back to a view the reader has
// already seen puts every entity exactly where it was. Keyed by the model, so a reload starts clean.
const layoutCache = new WeakMap()

function positionsFor(model, parts, layout, key) {
  let perModel = layoutCache.get(model)
  if (!perModel) {
    perModel = new Map()
    layoutCache.set(model, perModel)
  }
  const cacheKey = `${layout}|${key}`
  let positions = perModel.get(cacheKey)
  if (!positions) {
    positions = layoutGraph(parts.nodes, parts.edges, { direction: LAYOUT_DIRECTION[layout] })
    perModel.set(cacheKey, positions)
  }
  return positions
}

function Explorer({ model, notes, incomplete, onReload, loading }) {
  const { setCenter, getZoom } = useReactFlow()
  const [view, setView] = useState(DEFAULT_VIEW)
  const [layoutChoice, setLayoutChoice] = useState(null)
  const [selectedId, setSelectedId] = useState(null)
  const [selectedEdgeId, setSelectedEdgeId] = useState(null)
  const [hoverEdgeId, setHoverEdgeId] = useState(null)
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const pendingCenter = useRef(null)

  // The search runs a moment after the last key, so typing stays smooth on a big graph.
  useEffect(() => {
    const timer = setTimeout(() => setSearch(query), SEARCH_DELAY_MS)
    return () => clearTimeout(timer)
  }, [query])

  // ---- which entities are drawn -------------------------------------------------------------
  const ids = useMemo(() => computeVisible(model, view), [model, view])
  const parts = useMemo(() => visibleParts(model, ids), [model, ids])
  const layout = layoutChoice ?? defaultLayout(parts.nodes.length)
  const key = useMemo(() => hashKey(idsKey(ids)), [ids])
  const positions = useMemo(() => positionsFor(model, parts, layout, key), [model, parts, layout, key])
  const byId = useMemo(() => new Map(model.nodes.map((node) => [node.id, node])), [model])
  const shownCounts = useMemo(() => visibleTypeCounts(parts.nodes), [parts.nodes])

  const selected = selectedId && ids.has(selectedId) ? byId.get(selectedId) : null
  const selectedEdge = selectedEdgeId ? (parts.edges.find((edge) => edge.id === selectedEdgeId) ?? null) : null
  const matches = useMemo(() => searchEntities(model, search), [model, search])
  const matchIds = useMemo(() => new Set(matches.filter((node) => ids.has(node.id)).map((node) => node.id)), [matches, ids])

  // ---- moving around ---------------------------------------------------------------------------
  const centreOn = useCallback(
    (id) => {
      const position = positions.get(id)
      if (!position) return false
      setCenter(position.x + NODE_WIDTH / 2, position.y + NODE_HEIGHT / 2, { zoom: Math.max(getZoom(), 0.8), duration: 350 })
      return true
    },
    [positions, setCenter, getZoom],
  )

  // After a change that redraws the canvas, move to the entity the reader asked for once it has a place.
  useEffect(() => {
    const id = pendingCenter.current
    if (!id || !positions.has(id)) return undefined
    pendingCenter.current = null
    const timer = setTimeout(() => centreOn(id), 120)
    return () => clearTimeout(timer)
  }, [positions, centreOn])

  /** Select an entity; one that the filters hide is brought onto the canvas first. */
  const select = useCallback(
    (id) => {
      setSelectedEdgeId(null)
      setSelectedId(id)
      if (ids.has(id)) {
        centreOn(id)
        return
      }
      pendingCenter.current = id
      setView((current) => (current.focusId ? { ...current, focusId: id, focusDepth: 1 } : { ...current, extra: new Set(current.extra).add(id) }))
    },
    [ids, centreOn],
  )

  const selectEdge = useCallback((id) => {
    setSelectedId(null)
    setSelectedEdgeId(id)
  }, [])

  const clear = useCallback(() => {
    setSelectedId(null)
    setSelectedEdgeId(null)
  }, [])

  /** Reveal the neighbours of an entity: one step further in focus mode, otherwise added to what is drawn. */
  const expand = useCallback(
    (id) => {
      setSelectedEdgeId(null)
      setSelectedId(id)
      setView((current) => {
        if (current.focusId) return { ...current, focusDepth: current.focusDepth + 1 }
        const extra = new Set(current.extra)
        for (const other of neighbourhood(model, id, 1)) extra.add(other)
        return { ...current, extra }
      })
    },
    [model],
  )

  const focus = useCallback((id) => {
    setSelectedEdgeId(null)
    setSelectedId(id)
    pendingCenter.current = id
    setView((current) => ({ ...current, focusId: id, focusDepth: 1 }))
  }, [])
  const exitFocus = useCallback(() => setView((current) => ({ ...current, focusId: null, focusDepth: 1 })), [])

  const showAll = useCallback(() => {
    clear()
    setView({ ontology: 'all', type: 'all', hiddenTypes: new Set(), focusId: null, focusDepth: 1, extra: new Set() })
  }, [clear])
  const resetView = useCallback(() => {
    clear()
    setView(DEFAULT_VIEW)
  }, [clear])

  const toggleType = useCallback(
    (label) =>
      setView((current) => {
        if (current.hiddenTypes.has(label)) {
          const hiddenTypes = new Set(current.hiddenTypes)
          hiddenTypes.delete(label)
          return { ...current, hiddenTypes }
        }
        // A type the ontology or type filter keeps out is shown by lifting that filter, not by "hiding" it again.
        const drawn = model.nodes.some((node) => node.type === label && computeVisible(model, current).has(node.id))
        if (!drawn) return { ...current, ontology: 'all', type: 'all' }
        return { ...current, hiddenTypes: new Set(current.hiddenTypes).add(label) }
      }),
    [model],
  )

  // ---- what the canvas draws -----------------------------------------------------------------------
  const neighbours = useMemo(() => (selectedId ? (adjacencyOf(model).get(selectedId) ?? new Set()) : null), [model, selectedId])
  const nodes = useMemo(
    () =>
      parts.nodes.map((node) => {
        let className
        if (selected) {
          if (node.id === selected.id) className = 'is-selected-node'
          else if (neighbours.has(node.id)) className = 'is-neighbour'
          else className = 'is-dim'
        } else if (selectedEdge) {
          className = node.id === selectedEdge.source || node.id === selectedEdge.target ? 'is-neighbour' : 'is-dim'
        } else if (matchIds.size > 0) {
          className = matchIds.has(node.id) ? 'is-match' : 'is-faint'
        }
        return {
          id: node.id,
          type: 'entity',
          position: positions.get(node.id) ?? { x: 0, y: 0 },
          width: NODE_WIDTH,
          height: NODE_HEIGHT,
          className,
          selected: selected?.id === node.id,
          data: { label: node.label, type: node.type, color: node.color, named: node.named },
          ariaLabel: `${node.type}: ${node.label}`,
          deletable: false,
          connectable: false,
          draggable: false,
        }
      }),
    [parts.nodes, positions, selected, neighbours, selectedEdge, matchIds],
  )

  const edges = useMemo(
    () =>
      parts.edges.map((edge) => {
        let state = 'normal'
        if (selectedEdgeId) state = edge.id === selectedEdgeId ? 'selected' : 'dim'
        else if (selected) state = edge.source === selected.id || edge.target === selected.id ? 'active' : 'dim'
        else if (edge.id === hoverEdgeId) state = 'hover'
        const strong = state === 'active' || state === 'selected' || state === 'hover'
        return {
          id: edge.id,
          source: edge.source,
          target: edge.target,
          type: 'relationship',
          markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14, color: strong ? '#2563EB' : '#94A3B8' },
          data: { label: edge.label, curve: edge.curve, state },
          ariaLabel: `${edge.label} relationship`,
          selectable: true,
          focusable: false,
          deletable: false,
        }
      }),
    [parts.edges, selected, selectedEdgeId, hoverEdgeId],
  )

  const miniMapColor = useCallback((node) => node.data?.color ?? '#94a3b8', [])
  const isDefaultView = view.ontology === DEFAULT_VIEW.ontology && view.type === 'all' && view.hiddenTypes.size === 0 && !view.focusId && view.extra.size === 0
  const focusNode = view.focusId ? byId.get(view.focusId) : null

  return (
    <>
      <GraphToolbar
        model={model}
        query={query}
        onQuery={setQuery}
        results={matches}
        visibleIds={ids}
        view={view}
        onPick={select}
        onOntology={(ontology) => setView((current) => ({ ...current, ontology, focusId: null }))}
        onType={(type) => setView((current) => ({ ...current, type, focusId: null }))}
        layout={layout}
        onLayout={setLayoutChoice}
        counts={parts.counts}
        isDefaultView={isDefaultView}
        onShowAll={showAll}
        onResetView={resetView}
        onReload={onReload}
        loading={loading}
      />
      <GraphLegend types={model.types} shownCounts={shownCounts} hiddenTypes={view.hiddenTypes} onToggle={toggleType} notes={notes} />
      {focusNode && (
        <div className="focus-bar" role="status">
          <Crosshair size={16} aria-hidden="true" />
          <span>
            Focus: <strong>{focusNode.label}</strong> and {pluralize(Math.max(parts.nodes.length - 1, 0), 'connected entity', 'connected entities')} within{' '}
            {pluralize(view.focusDepth, 'step')}. {parts.counts.totalNodes - parts.nodes.length} other entities are hidden, not removed.
          </span>
          <button type="button" className="btn btn-sm" onClick={() => expand(focusNode.id)}>
            <Expand size={14} aria-hidden="true" /> Expand
          </button>
          <button type="button" className="btn btn-sm" onClick={showAll}>
            Show all
          </button>
          <button type="button" className="btn btn-ghost btn-icon" onClick={exitFocus} aria-label="Leave focus mode">
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      )}
      <div className="graph-layout">
        <section className="card graph-canvas" aria-label="Knowledge graph canvas">
          {parts.nodes.length === 0 ? (
            <div className="graph-empty" role="status">
              <p>No entity matches the current filters.</p>
              <button type="button" className="btn" onClick={showAll}>
                Show all {model.nodes.length} entities
              </button>
            </div>
          ) : (
            <ReactFlow
              key={`${layout}|${key}`}
              nodes={nodes}
              edges={edges}
              nodeTypes={NODE_TYPES}
              edgeTypes={EDGE_TYPES}
              onNodeClick={(_, node) => select(node.id)}
              onNodeDoubleClick={(_, node) => expand(node.id)}
              onEdgeClick={(_, edge) => selectEdge(edge.id)}
              onEdgeMouseEnter={(_, edge) => setHoverEdgeId(edge.id)}
              onEdgeMouseLeave={() => setHoverEdgeId(null)}
              onPaneClick={clear}
              fitView
              fitViewOptions={FIT}
              minZoom={0.04}
              maxZoom={2}
              nodesDraggable={false}
              nodesConnectable={false}
              elementsSelectable
              onlyRenderVisibleElements={parts.nodes.length > 150}
              deleteKeyCode={null}
              selectionKeyCode={null}
              multiSelectionKeyCode={null}
              zoomOnDoubleClick={false}
            >
              <Background variant={BackgroundVariant.Dots} gap={20} size={1.5} color="#CBD5E1" bgColor="#F8FAFC" />
              <Controls showInteractive={false} fitViewOptions={FIT} aria-label="Zoom and fit controls" />
              <MiniMap pannable zoomable nodeColor={miniMapColor} nodeStrokeColor={miniMapColor} nodeStrokeWidth={2} bgColor="#FFFFFF" maskColor="rgba(226, 232, 240, 0.55)" maskStrokeColor="#94A3B8" maskStrokeWidth={1} ariaLabel="Overview of the graph" />
              <FitButton />
            </ReactFlow>
          )}
        </section>
        <EntityPanel
          model={model}
          selected={selected}
          selectedEdge={selectedEdge}
          visibleIds={ids}
          focused={Boolean(view.focusId)}
          onSelect={select}
          onSelectEdge={selectEdge}
          onClear={clear}
          onFocus={focus}
          onExitFocus={exitFocus}
          onExpand={expand}
          incomplete={incomplete}
        />
      </div>
    </>
  )
}

/** Back to a view of everything that is drawn. */
function FitButton() {
  const { fitView } = useReactFlow()
  return (
    <Panel position="top-right">
      <button type="button" className="btn btn-sm" onClick={() => fitView({ ...FIT, duration: 300 })}>
        <Maximize size={14} aria-hidden="true" /> Fit to screen
      </button>
    </Panel>
  )
}

/** The graph explorer: toolbar, legend, canvas with zoom/pan/fit and a minimap, and a details panel. */
export default function GraphWorkspace({ model, notes, incomplete = false, onReload, loading = false }) {
  return (
    <ReactFlowProvider>
      <Explorer model={model} notes={notes} incomplete={incomplete} onReload={onReload} loading={loading} />
    </ReactFlowProvider>
  )
}
