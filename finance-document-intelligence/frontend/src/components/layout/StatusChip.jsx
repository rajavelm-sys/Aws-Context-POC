import { useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { getHealth } from '../../api/endpoints.js'
import { useApi } from '../../hooks/useApi.js'
import { prettyLabel } from '../../lib/format.js'

/**
 * Small connection indicator in the sidebar. It shows what GET /api/health reports: whether the
 * backend answers and whether the AWS checks (credentials, S3, Knowledge Base, Agent Context) pass.
 */
export default function StatusChip() {
  const [fresh, setFresh] = useState(false)
  const { data, error, loading, reload } = useApi(getHealth, fresh)

  // The first re-check asks the backend to skip its 30 second cache; later ones just repeat that.
  const recheck = () => (fresh ? reload() : setFresh(true))

  let tone = 'checking'
  let label = 'Checking AWS...'
  if (error) {
    tone = 'error'
    label = 'Backend not reachable'
  } else if (data && !loading) {
    tone = data.status === 'ok' ? 'ok' : 'warn'
    label = data.status === 'ok' ? 'AWS connected' : 'AWS partly unavailable'
  }

  const services = data?.aws?.services ? Object.entries(data.aws.services) : []

  return (
    <div className="status" aria-live="polite">
      <div className="status-row">
        <span className={`status-dot status-${tone}`} aria-hidden="true" />
        <span className="status-label">{label}</span>
        <button type="button" className="status-refresh" onClick={recheck} disabled={loading} aria-label="Check the connection again" title="Check again">
          <RefreshCw size={14} className={loading ? 'spin' : undefined} aria-hidden="true" />
        </button>
      </div>
      {error && <p className="status-detail">{error.message}</p>}
      {data && (
        <details className="status-details">
          <summary>Details</summary>
          <dl>
            <div>
              <dt>Region</dt>
              <dd>{data.region}</dd>
            </div>
            {services.map(([name, service]) => (
              <div key={name}>
                <dt>{prettyLabel(name)}</dt>
                <dd className={service.status === 'ok' ? 'is-ok' : 'is-bad'}>{service.status === 'ok' ? 'OK' : 'Failed'}</dd>
                {service.status !== 'ok' && service.error_code && <dd className="status-code">{service.error_code}</dd>}
              </div>
            ))}
          </dl>
        </details>
      )}
    </div>
  )
}
