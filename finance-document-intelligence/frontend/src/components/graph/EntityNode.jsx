import { memo } from 'react'
import { Handle, Position } from '@xyflow/react'

// React Flow only draws a relationship when both of its entities have handles. Ours are invisible:
// the lines are drawn by RelationshipEdge from the border of one box to the border of the other.
const HIDDEN = { opacity: 0, pointerEvents: 'none' }

/** One entity on the canvas: a rounded box in the colour of its type, with the type and the name. */
function EntityNode({ data, selected }) {
  return (
    <div className={`entity-node${selected ? ' is-selected' : ''}`} style={{ '--type-color': data.color }} title={`${data.type}: ${data.label}`}>
      <Handle type="target" position={Position.Left} isConnectable={false} style={HIDDEN} />
      <span className="entity-type">{data.type}</span>
      <span className={`entity-name${data.named ? '' : ' is-derived'}`}>{data.label}</span>
      <Handle type="source" position={Position.Right} isConnectable={false} style={HIDDEN} />
    </div>
  )
}

export default memo(EntityNode)
