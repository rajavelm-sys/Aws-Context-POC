import { useEffect, useState } from 'react'
import { ExternalLink, RefreshCw } from 'lucide-react'
import { getPreviewUrl } from '../../api/endpoints.js'
import { useApi } from '../../hooks/useApi.js'
import { formatTime } from '../../lib/format.js'
import { isWebUrl } from '../../lib/url.js'
import ErrorState from '../ui/ErrorState.jsx'
import LoadingState from '../ui/LoadingState.jsx'

/**
 * Inline PDF preview.
 *
 * The backend answers with a short-lived link (a presigned S3 URL, valid for `expires_in_seconds`).
 * It is treated like a password: kept in memory only, never logged, never stored.
 * When the link runs out, a notice and a "Get a fresh link" button appear. The PDF that is already
 * on screen stays readable; getting a fresh link reloads it.
 */
export default function PreviewPane({ document }) {
  const { data, error, loading, reload } = useApi(getPreviewUrl, document.document_id)
  const [expiredLink, setExpiredLink] = useState(null)

  // `received_at` identifies one link. When its time is up, remember that this link has expired.
  const receivedAt = data?.received_at
  const lifetimeMs = (data?.expires_in_seconds ?? 0) * 1000
  useEffect(() => {
    if (!receivedAt) return undefined
    const timer = setTimeout(() => setExpiredLink(receivedAt), Math.max(0, receivedAt + lifetimeMs - Date.now()))
    return () => clearTimeout(timer)
  }, [receivedAt, lifetimeMs])
  const expired = Boolean(receivedAt) && expiredLink === receivedAt

  if (error) return <ErrorState error={error} onRetry={reload} compact title="The preview could not be loaded" />
  if (!data) return <LoadingState>Preparing the preview...</LoadingState>
  // The link is never put into the page unless it is a plain web address (see lib/url.js).
  if (!isWebUrl(data.url)) {
    const notAWebAddress = { status: null, code: 'invalid_preview_link', message: 'The backend returned a preview link that is not a web address, so it was not loaded.', details: {} }
    return <ErrorState error={notAWebAddress} onRetry={reload} compact title="The preview could not be loaded" />
  }

  const validUntil = new Date(data.received_at + lifetimeMs)
  return (
    <div className="preview">
      <div className="preview-bar">
        <span className={`small ${expired ? 'preview-expired' : 'muted'}`} role="status">
          {expired ? 'This link has expired.' : `Link valid until ${formatTime(validUntil)}.`}
        </span>
        <span className="preview-actions">
          <button type="button" className={`btn btn-sm${expired ? ' btn-primary' : ''}`} onClick={reload} disabled={loading}>
            <RefreshCw size={14} className={loading ? 'spin' : undefined} aria-hidden="true" /> {expired ? 'Get a fresh link' : 'Reload preview'}
          </button>
          {!expired && (
            <a className="btn btn-sm" href={data.url} target="_blank" rel="noopener noreferrer">
              <ExternalLink size={14} aria-hidden="true" /> Open in new tab
            </a>
          )}
        </span>
      </div>
      <iframe key={data.received_at} className="pdf-frame" title={`PDF preview: ${document.name}`} src={data.url} referrerPolicy="no-referrer" />
      <p className="small muted">If the preview stays blank or shows an error, get a fresh link.</p>
    </div>
  )
}
