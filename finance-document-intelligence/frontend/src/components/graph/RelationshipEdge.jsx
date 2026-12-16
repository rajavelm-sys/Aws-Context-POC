import { memo } from 'react'
import { BaseEdge, useInternalNode } from '@xyflow/react'
import { edgeGeometry } from '../../lib/graph.js'

/** The circle of an entity: centre and radius, from where React Flow has put its box. */
const circleOf = (node) => {
  const r = node.data.radius
  return { x: node.internals.positionAbsolute.x + r, y: node.internals.positionAbsolute.y + r, r }
}

/**
 * A thin relationship line between the borders of two circles. It has an arrow at the target end only when the relationship type has a
 * direction (see isDirectional in lib/graph.js): the line is then given a `markerEnd`, otherwise it has none. It can be clicked to show
 * its details.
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
  const { path, labelX, labelY } = edgeGeometry(circleOf(sourceNode), circleOf(targetNode), data.curve)
  const strong = data.state === 'active' || data.state === 'selected' || data.state === 'hover'
  const dim = data.state === 'dim'
  return (
    <BaseEdge
      id={id}
      path={path}
      markerEnd={markerEnd}
      interactionWidth={14}
      style={{
        stroke: strong ? '#2563EB' : '#B4B9C2',
        strokeWidth: data.state === 'selected' ? 2.4 : strong ? 1.8 : 1.1,
        strokeLinecap: 'round',
        opacity: dim ? 0.12 : 1,
      }}
      label={strong ? data.label : undefined}
      labelX={labelX}
      labelY={labelY}
      labelStyle={{ fontSize: 12, fontWeight: 600, fill: '#2563EB' }}
      labelShowBg
      labelBgPadding={[7, 4]}
      labelBgBorderRadius={6}
      labelBgStyle={{ fill: '#ffffff', fillOpacity: 0.96, stroke: '#bfd0f5' }}
    />
  )
}

export default memo(RelationshipEdge)
