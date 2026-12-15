import { useIngestionStatus } from '../../hooks/useIngestionStatus.js'
import { canCheckAgain, contextRow, ingestionRow } from '../../lib/ingestionStatus.js'
import ErrorState from '../ui/ErrorState.jsx'
import LoadingState from '../ui/LoadingState.jsx'

/**
 * The processing status of one document, with the Knowledge Base step and the AWS Context step shown separately.
 * It polls by itself (see useIngestionStatus) and tells the page when the status changes.
 */
export default function IngestionStatus({ documentId, onChange }) {
  const { data, error, loading, retry } = useIngestionStatus(documentId, { onChange })
  const ingestion = data ? ingestionRow(data) : null
  const context = data ? contextRow(data) : null

  return (
    <section className="ingest" aria-labelledby="ingest-title">
      <h3 id="ingest-title" className="ingest-title">
        Processing status
      </h3>
      {loading && <LoadingState>Checking the processing status...</LoadingState>}
      {error && <ErrorState error={error} onRetry={retry} compact title="The processing status could not be read" />}
      {data && (
        <div className="ingest-rows" aria-live="polite">
          <div className="ingest-row" data-step="ingestion">
            <div className="ingest-head">
              <span className="ingest-name">Knowledge Base ingestion</span>
              <span className={`badge badge-${ingestion.tone}`}>{ingestion.label}</span>
            </div>
            {ingestion.message && <p className="ingest-message small">{ingestion.message}</p>}
          </div>
          <div className="ingest-row" data-step="context">
            <div className="ingest-head">
              <span className="ingest-name">Agent Context</span>
              <span className={`badge badge-${context.tone}`}>{context.label}</span>
            </div>
            {context.message && (
              <p className={`ingest-message small${context.state === 'FAILED' ? ' is-failed' : ''}`} role={context.state === 'FAILED' ? 'alert' : undefined}>
                {context.message}
              </p>
            )}
            {canCheckAgain(data) && (
              <button type="button" className="btn btn-sm" onClick={retry}>
                Check again
              </button>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
