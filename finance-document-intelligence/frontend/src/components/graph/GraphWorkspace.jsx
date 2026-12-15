import { useCallback, useMemo, useState } from 'react'
import { Background, Controls, MarkerType, ReactFlow, ReactFlowProvider, useNodesState, useReactFlow, useViewport } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { NODE_HEIGHT, NODE_WIDTH, layoutGraph } from '../../lib/graph.js'
import EntityNode from './EntityNode.jsx'
import EntityPanel from './EntityPanel.jsx'
import GraphLegend from './GraphLegend.jsx'
import RelationshipEdge from './RelationshipEdge.jsx'

// Defined once, outside any component: React Flow compares these objects by identity.
const NODE_TYPES = { entity: EntityNode }
const EDGE_TYPES = { relationship: RelationshipEdge }
// In this React Flow version a plain number is a size in pixels, so the margin is given as a percentage.
const FIT = { padding: '5%', maxZoom: 1.1 }
// With this many relationships the labels cover each other, so they only show once the canvas is zoomed in.
const MANY_RELATIONSHIPS = 60
const LABEL_MIN_ZOOM = 0.6

function Canvas({ model, notes, incomplete }) {
  const { getNode, getZoom, setCenter } = useReactFlow()
  const { zoom } = useViewport()
  // A small graph always shows its relationship labels. A large one shows them once the canvas is zoomed in.
  const showLabels = model.edges.length <= MANY_RELATIONSHIPS || zoom >= LABEL_MIN_ZOOM

  // Positions are computed from the data, once per load. The canvas is re-created for every new load.
  const initialNodes = useMemo(() => {
    const positions = layoutGraph(model.nodes, model.edges)
    return model.nodes.map((node) => ({
      id: node.id,
      type: 'entity',
      position: positions.get(node.id),
      width: NODE_WIDTH,
      height: NODE_HEIGHT,
      data: { label: node.label, type: node.type, color: node.color, named: node.named },
      ariaLabel: `${node.type}: ${node.label}`,
      deletable: false,
      connectable: false,
    }))
  }, [model])
  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes)
  const [selectedEdgeId, setSelectedEdgeId] = useState(null)

  const selectedId = nodes.find((node) => node.selected)?.id ?? null
  const selected = selectedId ? (model.nodes.find((node) => node.id === selectedId) ?? null) : null
  const selectedEdge = selectedEdgeId ? (model.edges.find((edge) => edge.id === selectedEdgeId) ?? null) : null

  // Entities that stay in full colour: the selected entity and the ones it is connected to, or the two
  // ends of the selected relationship. Everything else fades, so a connected group stands out.
  const focus = useMemo(() => {
    if (!selectedId && !selectedEdge) return null
    const ids = new Set()
    if (selectedEdge) {
      ids.add(selectedEdge.source)
      ids.add(selectedEdge.target)
    } else {
      ids.add(selectedId)
      for (const edge of model.edges) {
        if (edge.source === selectedId) ids.add(edge.target)
        if (edge.target === selectedId) ids.add(edge.source)
      }
    }
    return ids
  }, [model, selectedId, selectedEdge])
  const shownNodes = useMemo(
    () => (focus ? nodes.map((node) => (focus.has(node.id) ? node : { ...node, className: 'is-dim' })) : nodes),
    [nodes, focus],
  )

  // While an entity is selected, its relationships are highlighted and the others fade.
  const edges = useMemo(
    () =>
      model.edges.map((edge) => {
        const state = selectedEdgeId
          ? edge.id === selectedEdgeId
            ? 'selected'
            : 'dim'
          : !selectedId
            ? 'normal'
            : edge.source === selectedId || edge.target === selectedId
              ? 'active'
              : 'dim'
        return {
          id: edge.id,
          source: edge.source,
          target: edge.target,
          type: 'relationship',
          markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16, color: state === 'active' || state === 'selected' ? '#2563eb' : '#94a3b8' },
          data: { label: edge.label, curve: edge.curve, state, showLabel: showLabels },
          ariaLabel: `${edge.label} relationship`,
          selectable: true,
          focusable: false,
          deletable: false,
        }
      }),
    [model, selectedId, selectedEdgeId, showLabels],
  )

  const select = useCallback(
    (id) => {
      setSelectedEdgeId(null)
      setNodes((current) => current.map((node) => (node.selected === (node.id === id) ? node : { ...node, selected: node.id === id })))
      const node = getNode(id)
      if (node) setCenter(node.position.x + NODE_WIDTH / 2, node.position.y + NODE_HEIGHT / 2, { zoom: Math.max(getZoom(), 0.75), duration: 350 })
    },
    [getNode, getZoom, setCenter, setNodes],
  )
  const clear = useCallback(() => {
    setSelectedEdgeId(null)
    setNodes((current) => current.map((node) => (node.selected ? { ...node, selected: false } : node)))
  }, [setNodes])
  const selectEdge = useCallback(
    (id) => {
      setNodes((current) => current.map((node) => (node.selected ? { ...node, selected: false } : node)))
      setSelectedEdgeId(id)
    },
    [setNodes],
  )

  return (
    <>
      <GraphLegend types={model.types} notes={notes} />
      <div className="graph-layout">
        <section className="card graph-canvas" aria-label="Knowledge graph canvas">
          <ReactFlow
            nodes={shownNodes}
            edges={edges}
            nodeTypes={NODE_TYPES}
            edgeTypes={EDGE_TYPES}
            onNodesChange={onNodesChange}
            onNodeClick={() => setSelectedEdgeId(null)}
            onEdgeClick={(_, edge) => selectEdge(edge.id)}
            onPaneClick={() => setSelectedEdgeId(null)}
            fitView
            fitViewOptions={FIT}
            minZoom={0.05}
            maxZoom={2}
            nodesConnectable={false}
            deleteKeyCode={null}
            selectionKeyCode={null}
            multiSelectionKeyCode={null}
            zoomOnDoubleClick={false}
          >
            <Background gap={22} size={1} color="#dbe3ef" />
            <Controls showInteractive={false} fitViewOptions={FIT} aria-label="Zoom and fit controls" />
          </ReactFlow>
        </section>
        <EntityPanel model={model} selected={selected} selectedEdge={selectedEdge} onSelect={select} onSelectEdge={selectEdge} onClear={clear} incomplete={incomplete} />
      </div>
    </>
  )
}

/** The graph of entities and relationships: legend, canvas with zoom/pan/fit, and a details panel. */
export default function GraphWorkspace({ model, notes, incomplete = false }) {
  return (
    <ReactFlowProvider>
      <Canvas model={model} notes={notes} incomplete={incomplete} />
    </ReactFlowProvider>
  )
}
