import { BaseEdge, useInternalNode } from '@xyflow/react'
import { NODE_HEIGHT, NODE_WIDTH, edgeGeometry } from '../../lib/graph.js'

const rectOf = (node) => ({
  x: node.internals.positionAbsolute.x,
  y: node.internals.positionAbsolute.y,
  width: NODE_WIDTH,
  height: NODE_HEIGHT,
})

/**
 * A relationship with an arrow at the target end. It can be clicked to show its details.
 * `data` = { label, curve, state, minLabelZoom }.
 *  - state: "active" for the relationships of the selected entity, "selected" for the selected relationship
 *    and "dim" for all the others while something is selected.
 *  - showLabel: in a large graph the labels would cover each other when zoomed out, so the canvas turns them
 *    on once it is zoomed in far enough. The labels of the selected entity's relationships always show.
 */
export default function RelationshipEdge({ id, source, target, markerEnd, data }) {
  const sourceNode = useInternalNode(source)
  const targetNode = useInternalNode(target)
  if (!sourceNode || !targetNode) return null

  const { path, labelX, labelY } = edgeGeometry(rectOf(sourceNode), rectOf(targetNode), data.curve)
  const selected = data.state === 'selected'
  const active = data.state === 'active' || selected
  const dim = data.state === 'dim'
  const showLabel = active || data.showLabel
  return (
    <BaseEdge
      id={id}
      path={path}
      markerEnd={markerEnd}
      interactionWidth={14}
      style={{ stroke: active ? '#2563eb' : '#94a3b8', strokeWidth: selected ? 3 : active ? 2.2 : 1.5, opacity: dim ? 0.28 : 1 }}
      label={showLabel ? data.label : undefined}
      labelX={labelX}
      labelY={labelY}
      labelStyle={{ fontSize: 11, fontWeight: 600, fill: active ? '#1d4ed8' : '#475569' }}
      labelShowBg
      labelBgPadding={[6, 3]}
      labelBgBorderRadius={4}
      labelBgStyle={{ fill: '#ffffff', fillOpacity: dim ? 0.45 : 0.95, stroke: '#e3e8f0' }}
    />
  )
}
