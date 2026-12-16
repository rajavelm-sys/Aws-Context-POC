import { useMemo, useReducer, useRef, useState } from 'react'
import { FileText, RefreshCw, Upload, X } from 'lucide-react'
import { normalizeError } from '../../api/client.js'
import { getUploadOptions, startIngestion, uploadDocument } from '../../api/endpoints.js'
import { useApi } from '../../hooks/useApi.js'
import { formatBytes } from '../../lib/format.js'
import {
  canSubmit,
  categoryChoices,
  describeFailure,
  initialUpload,
  progressFraction,
  uploadReducer,
  validateFile,
} from '../../lib/upload.js'
import Banner from '../ui/Banner.jsx'
import ErrorState from '../ui/ErrorState.jsx'
import LoadingState from '../ui/LoadingState.jsx'

/**
 * Upload a PDF to one of the existing document folders and start its Knowledge Base ingestion.
 *
 * It only calls the backend that already exists: POST /documents/upload, then POST /documents/{id}/ingest. The folders,
 * the accepted type and the size limit come from GET /documents/upload/options. When the ingestion has been started (or
 * could not be), `onDocumentReady(document, { ingestionStarted })` lets the page select the document, where the status
 * panel follows the Knowledge Base and AWS Context steps.
 */
export default function UploadPanel({ onClose, onDocumentReady, onOpenDocument }) {
  const { data: options, error: optionsError, loading, reload } = useApi(getUploadOptions)
  const [state, dispatch] = useReducer(uploadReducer, initialUpload)
  const [dragging, setDragging] = useState(false)
  const inputRef = useRef(null)
  const choices = useMemo(() => categoryChoices(options), [options])
  const busy = state.phase === 'uploading' || state.phase === 'ingesting'
  const submittable = canSubmit(state, choices)

  const choose = async (files) => {
    if (!files || files.length === 0) return
    if (files.length > 1) return dispatch({ type: 'choose', file: null, problems: ['Choose one file at a time.'] })
    const file = files[0]
    dispatch({ type: 'choose', file, problems: await validateFile(file, options) })
  }

  const ingest = async (document) => {
    dispatch({ type: 'ingesting' })
    try {
      const ingestion = await startIngestion(document.document_id)
      dispatch({ type: 'done', ingestion })
      onDocumentReady(document, { ingestionStarted: true })
    } catch (error) {
      dispatch({ type: 'failed', step: 'ingest', error: normalizeError(error) })
      onDocumentReady(document, { ingestionStarted: false })
    }
  }

  const submit = async () => {
    if (!submittable) return
    dispatch({ type: 'start' })
    let document
    try {
      const response = await uploadDocument(state.file, state.category, {
        onProgress: (event) => dispatch({ type: 'progress', fraction: progressFraction(event) }),
      })
      document = response.document
    } catch (error) {
      dispatch({ type: 'failed', step: 'upload', error: normalizeError(error) })
      return
    }
    dispatch({ type: 'uploaded', document })
    await ingest(document)
  }

  const onDrop = (event) => {
    event.preventDefault()
    setDragging(false)
    if (!busy) choose(event.dataTransfer?.files)
  }

  const failure = state.phase === 'failed' ? describeFailure(state.failure.step, state.failure.error) : null
  const percent = state.progress === null ? null : Math.round(state.progress * 100)

  return (
    <section className="card upload-panel" aria-labelledby="upload-title">
      <div className="card-header">
        <h2 id="upload-title">Upload a PDF document</h2>
        <button type="button" className="btn btn-ghost btn-icon" onClick={onClose} disabled={busy} aria-label="Close the upload panel">
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <div className="card-body upload-body">
        {loading && !options && <LoadingState>Reading the upload options...</LoadingState>}
        {optionsError && <ErrorState error={optionsError} onRetry={reload} compact title="The upload options could not be read" />}
        {options && (
          <>
            <div
              className={`dropzone${dragging ? ' is-dragging' : ''}`}
              role="group"
              aria-label="Drop a PDF here"
              onDragEnter={(event) => {
                event.preventDefault()
                setDragging(true)
              }}
              onDragOver={(event) => event.preventDefault()}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
            >
              <Upload size={26} aria-hidden="true" />
              <p>Drag a PDF here, or</p>
              <button type="button" className="btn" onClick={() => inputRef.current?.click()} disabled={busy}>
                Choose a PDF
              </button>
              <input
                ref={inputRef}
                type="file"
                accept="application/pdf,.pdf"
                className="sr-only"
                tabIndex={-1}
                aria-label="PDF file"
                onChange={(event) => {
                  choose(event.target.files)
                  event.target.value = '' // choosing the same file again must work
                }}
              />
              <p className="small muted">One PDF, up to {formatBytes(options.max_bytes)}.</p>
            </div>

            {state.file && (
              <div className="upload-file">
                <FileText size={18} aria-hidden="true" />
                <span className="upload-file-name">{state.file.name}</span>
                <span className="muted small">{formatBytes(state.file.size)}</span>
              </div>
            )}
            {choices.length === 0 && (
              <Banner
                tone="warning"
                title="No document categories are available"
                actions={
                  <button type="button" className="btn btn-sm" onClick={reload}>
                    <RefreshCw size={14} aria-hidden="true" /> Reload
                  </button>
                }
              >
                <p id="upload-category-empty">The backend answered without any category, so nothing can be uploaded. Reload to ask again. If it stays empty, check the backend log.</p>
              </Banner>
            )}
            {state.problems.length > 0 && (
              <ul className="upload-problems" role="alert">
                {state.problems.map((problem) => (
                  <li key={problem}>{problem}</li>
                ))}
              </ul>
            )}

            <div className="upload-controls">
              <label className="upload-category">
                <span>Category</span>
                <select
                  className="field"
                  value={state.category}
                  disabled={busy || choices.length === 0}
                  aria-describedby={choices.length === 0 ? 'upload-category-empty' : undefined}
                  onChange={(event) => dispatch({ type: 'category', category: event.target.value })}
                >
                  <option value="">Choose a category</option>
                  {choices.map((choice) => (
                    <option key={choice.value} value={choice.value}>
                      {choice.label}
                    </option>
                  ))}
                </select>
              </label>
              <button type="button" className="btn btn-primary" onClick={submit} disabled={!submittable}>
                <Upload size={16} aria-hidden="true" /> Upload and ingest
              </button>
            </div>

            {state.phase === 'uploading' && (
              <div className="upload-progress" role="status">
                {percent !== null && percent < 100 ? (
                  <>
                    <progress max="1" value={state.progress} aria-label="Upload progress" />
                    <span>Uploading {percent}%</span>
                  </>
                ) : (
                  <>
                    <progress aria-label="Upload progress" />
                    <span>{percent === 100 ? 'Checking the file and storing it in S3...' : 'Uploading...'}</span>
                  </>
                )}
              </div>
            )}
            {state.phase === 'ingesting' && (
              <div className="upload-progress" role="status">
                <progress aria-label="Starting the ingestion" />
                <span>Stored in S3. Starting the Knowledge Base ingestion...</span>
              </div>
            )}
            {state.phase === 'done' && (
              <Banner
                tone="info"
                title="Uploaded and ingestion started"
                actions={
                  <button type="button" className="btn btn-sm" onClick={() => dispatch({ type: 'reset' })}>
                    Upload another
                  </button>
                }
              >
                <p>{state.ingestion?.message ?? 'The Knowledge Base is ingesting the document.'}</p>
                <p className="small">The status of the document, with the AWS Context step shown separately, is in the panel beside the list.</p>
              </Banner>
            )}
            {failure && (
              <Banner
                tone="danger"
                title={failure.title}
                actions={
                  <>
                    {failure.canRetryIngestion && (
                      <button type="button" className="btn btn-sm" onClick={() => ingest(state.document)}>
                        <RefreshCw size={14} aria-hidden="true" /> Start ingestion
                      </button>
                    )}
                    {failure.existingDocumentId && (
                      <button type="button" className="btn btn-sm" onClick={() => onOpenDocument(failure.existingDocumentId)}>
                        Open the existing document
                      </button>
                    )}
                  </>
                }
              >
                <p>{failure.message}</p>
                {failure.hint && <p className="small">{failure.hint}</p>}
                {state.failure.error?.code && <p className="small muted">Code: {state.failure.error.code}</p>}
              </Banner>
            )}
          </>
        )}
      </div>
    </section>
  )
}
