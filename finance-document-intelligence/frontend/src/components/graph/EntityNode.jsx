import { memo } from 'react'
import { Handle, Position } from '@xyflow/react'

// React Flow only draws a relationship when both of its entities have handles. Ours are invisible:
// the lines are drawn by RelationshipEdge from the border of one circle to the border of the other.
const HIDDEN = { opacity: 0, pointerEvents: 'none' }

/**
 * One entity on the canvas: a filled circle in the colour of its type, with its name beside it. The circle is bigger the more
 * entities it is connected to. The name is cut when it is long; the whole name and the type are in the tooltip.
 */
function EntityNode({ data }) {
  const size = data.radius * 2
  return (
    <div className="entity-node" style={{ height: size, '--type-color': data.color, '--circle-size': `${size}px` }} title={`${data.type}: ${data.label}`}>
      <Handle type="target" position={Position.Left} isConnectable={false} style={HIDDEN} />
      <span className="entity-circle" />
      <span className={`entity-name${data.named ? '' : ' is-derived'}`}>{data.shortLabel}</span>
      <Handle type="source" position={Position.Right} isConnectable={false} style={HIDDEN} />
    </div>
  )
}

export default memo(EntityNode)
