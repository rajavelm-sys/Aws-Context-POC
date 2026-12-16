import { memo } from 'react'
import { BaseEdge, useInternalNode } from '@xyflow/react'
import { NODE_HEIGHT, NODE_WIDTH, edgeGeometry } from '../../lib/graph.js'

const rectOf = (node) => ({
  x: node.internals.positionAbsolute.x,
  y: node.internals.positionAbsolute.y,
  width: NODE_WIDTH,
  height: NODE_HEIGHT,
})

/**
 * A thin relationship line with an arrow at the target end. It can be clicked to show its details.
 * `data` = { label, curve, state }.
 *  - state: "active" for the relationships of the selected entity, "selected" for the selected relationship,
 *    "hover" while the pointer is on it, "dim" for all the others while something is selected.
 *  - The name of the relationship is only drawn for active, selected and hovered lines: with hundreds of
 *    relationships, labels on every line would cover each other.
 */
function RelationshipEdge({ id, source, target, markerEnd, data }) {
  const sourceNode = useInternalNode(source)
  const targetNode = useInternalNode(target)
  if (!sourceNode || !targetNode) return null
  const { path, labelX, labelY } = edgeGeometry(rectOf(sourceNode), rectOf(targetNode), data.curve)
  const strong = data.state === 'active' || data.state === 'selected' || data.state === 'hover'
  const dim = data.state === 'dim'
  return (
    <BaseEdge
      id={id}
      path={path}
      markerEnd={markerEnd}
      interactionWidth={16}
      style={{
        stroke: strong ? '#2563EB' : '#94A3B8',
        strokeWidth: data.state === 'selected' ? 2.6 : strong ? 2 : 1.3,
        strokeLinecap: 'round',
        opacity: dim ? 0.14 : 1,
      }}
      label={strong ? data.label : undefined}
      labelX={labelX}
      labelY={labelY}
      labelStyle={{ fontSize: 12.5, fontWeight: 600, fill: '#2563EB' }}
      labelShowBg
      labelBgPadding={[7, 4]}
      labelBgBorderRadius={6}
      labelBgStyle={{ fill: '#ffffff', fillOpacity: 0.96, stroke: '#bfd0f5' }}
    />
  )
}

export default memo(RelationshipEdge)
