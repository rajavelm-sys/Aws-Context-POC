import { describeMetric } from '../../lib/format.js'
import Skeleton from './Skeleton.jsx'

/**
 * One number on the dashboard. `metric` is the backend object { status, value, unit, reason }.
 * A metric that is not available shows "Unavailable" and the reason. It is never shown as 0.
 * Without a `metric` (still loading) a placeholder is drawn.
 */
export default function MetricCard({ icon: Icon, label, metric }) {
  const shown = metric ? describeMetric(metric) : null
  return (
    <div className={`metric card${shown && !shown.available ? ' metric-unavailable' : ''}`}>
      <div className="metric-icon" aria-hidden="true">
        <Icon size={20} />
      </div>
      <div className="metric-body">
        <div className="metric-label">{label}</div>
        {!shown && <Skeleton width={90} height={28} style={{ marginTop: 6 }} />}
        {shown?.available && (
          <>
            <div className="metric-value">{shown.text}</div>
            {shown.caption && <div className="metric-caption muted">{shown.caption}</div>}
          </>
        )}
        {shown && !shown.available && (
          <>
            <div className="metric-value metric-value-off">Unavailable</div>
            <div className="metric-caption muted">{shown.reason}</div>
          </>
        )}
      </div>
    </div>
  )
}
