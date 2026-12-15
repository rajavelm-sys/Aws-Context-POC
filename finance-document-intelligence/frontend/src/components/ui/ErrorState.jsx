import { CircleAlert, RefreshCw } from 'lucide-react'
import { errorHint, errorTitle, missingPermission } from '../../api/errors.js'

/**
 * A failed request, explained: what happened, what AWS said, what to try.
 * `error` is the object produced by normalizeError ({ status, code, message, details }).
 */
export default function ErrorState({ error, onRetry, title, compact = false }) {
  const permission = missingPermission(error)
  const hint = errorHint(error)
  return (
    <div className={`state state-error${compact ? ' state-compact' : ''}`} role="alert">
      <CircleAlert size={compact ? 26 : 34} aria-hidden="true" />
      <h2>{title || errorTitle(error)}</h2>
      <p>{error.message}</p>
      {permission && (
        <p className="detail">
          Missing permission: <code>{permission}</code>
        </p>
      )}
      {hint && <p className="detail">{hint}</p>}
      <p className="detail muted">
        Code: {error.code}
        {error.status ? ` (HTTP ${error.status})` : ''}
      </p>
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          <RefreshCw size={16} aria-hidden="true" /> Try again
        </button>
      )}
    </div>
  )
}
