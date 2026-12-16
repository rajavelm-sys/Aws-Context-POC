import { useCallback, useEffect, useRef, useState } from 'react'
import { CircleCheck, CircleDashed, CircleX, LoaderCircle, RefreshCw, TriangleAlert, X } from 'lucide-react'
import { normalizeError } from '../../api/client.js'
import { getDeletion, retryDeletion, startDeletion } from '../../api/endpoints.js'
import { errorHint, errorTitle } from '../../api/errors.js'
import {
  canConfirmDeletion,
  documentIsGone,
  isFinal,
  isOperation,
  nextPollDelay,
  retryLabel,
  statusLabel,
  statusTone,
  stepRows,
} from '../../lib/deletion.js'
import Banner from '../ui/Banner.jsx'

const unexpectedResponse = () => ({ code: 'unexpected_response', message: 'The backend answered with something that is not a deletion status.', details: {}, status: null })

const ICONS = { success: CircleCheck, danger: CircleX, warning: TriangleAlert, info: LoaderCircle, muted: CircleDashed }

function StepRow({ step }) {
  const Icon = ICONS[step.tone] || CircleDashed
  return (
    <li className={`delete-step delete-step-${step.tone}`}>
      <Icon size={18} className={step.tone === 'info' ? 'spin' : undefined} aria-hidden="true" />
      <span className="delete-step-label">{step.label}</span>
      <span className="delete-step-text">{step.text}</span>
    </li>
  )
}

/** Where the deletion stands: the overall status, each step, what is left to do, and a retry for a failed step. */
function Progress({ operation, retrying, onRetry, pollError }) {
  const tone = statusTone(operation.status)
  const retry = retryLabel(operation)
  const pending = operation.context.status === 'pending_reconciliation'
  const candidates = operation.context.orphan_candidates ?? []
  return (
    <div className="delete-progress" aria-live="polite">
      <div className="delete-overall">
        <span className={`badge badge-${tone}`}>{statusLabel(operation.status)}</span>
        {!isFinal(operation.status) && <LoaderCircle size={16} className="spin" aria-hidden="true" />}
        <span className="muted small mono" title="Deletion operation id">
          {operation.operation_id}
        </span>
      </div>
      <p>{operation.message}</p>
      <ol className="delete-steps" aria-label="Deletion steps">
        {stepRows(operation).map((step) => (
          <StepRow key={step.id} step={step} />
        ))}
      </ol>
      {operation.knowledge_base.ingestion_job_id && (
        <p className="muted small">
          Knowledge Base ingestion job <span className="mono">{operation.knowledge_base.ingestion_job_id}</span>
          {operation.knowledge_base.ingestion_job_status ? ` (${operation.knowledge_base.ingestion_job_status})` : ''}
        </p>
      )}
      {operation.error && !pending && (
        <Banner tone="danger" title={`The ${operation.error.step.replace('_', ' ')} step did not finish`}>
          <p>{operation.error.message}</p>
        </Banner>
      )}
      {pending && (
        <Banner tone="warning" title="Pending reconciliation">
          <p>
            The document is deleted from S3 and the Knowledge Base, but its Document node is <strong>still in the AWS Context graph</strong>. This
            application does not change the graph. Check again later, or reconcile it in AWS Context.
          </p>
        </Banner>
      )}
      {operation.context.status === 'cleanup_pending' && operation.context.cleanup && (
        <Banner tone="warning" title="Graph cleanup waits for your approval">
          <p>
            The Document node is gone, but {operation.context.cleanup.to_delete} entity(ies) that only this document referenced are still stored in AWS Context
            ({operation.context.cleanup.to_retain} others are kept). Nothing was deleted. Review the dry run under &quot;Graph cleanup and sync&quot; at the top of the page.
          </p>
        </Banner>
      )}
      {operation.context.reconciliation_note && operation.context.status === 'verified' && <p className="muted small">{operation.context.reconciliation_note}</p>}
      {candidates.length > 0 && (
        <section aria-label="Entities to review">
          <h3 className="delete-subtitle">Entities to review ({candidates.length})</h3>
          <p className="muted small">
            These were connected only to this document. Nothing was deleted: shared suppliers, contracts and policies are never removed automatically.
          </p>
          <ul className="delete-candidates">
            {candidates.map((candidate) => (
              <li key={candidate.node_id}>
                <strong>{candidate.label}</strong> {candidate.node_type && <span className="muted small">{candidate.node_type}</span>}
                <span className="muted small"> &middot; {candidate.reason}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {pollError && (
        <Banner tone="warning" title="The status could not be read">
          <p>{pollError.message} The deletion keeps running in the backend. It is checked again in a moment.</p>
        </Banner>
      )}
      {retry && (
        <button type="button" className="btn" onClick={onRetry} disabled={retrying}>
          <RefreshCw size={15} className={retrying ? 'spin' : undefined} aria-hidden="true" /> {retry}
        </button>
      )}
      {retry && <p className="muted small">The S3 object is not touched again.</p>}
    </div>
  )
}

/**
 * Confirm and follow the permanent deletion of one document.
 * The reader sees the name, the bucket and the exact S3 key, and must type the file name before the button works. The request
 * carries only that name: the backend takes the bucket and the key from the document id and its own configuration.
 * `onChanged()` runs when the object has left S3, and once more when the operation reaches a final status.
 */
export default function DeleteDocumentDialog({ document, options, onClose, onChanged }) {
  const dialog = useRef(null)
  const [typed, setTyped] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState(null)
  const [operation, setOperation] = useState(null)
  const [pollError, setPollError] = useState(null)
  const [retrying, setRetrying] = useState(false)
  const [pollNonce, setPollNonce] = useState(0)
  const changed = useRef(onChanged)
  useEffect(() => {
    changed.current = onChanged
  })
  const goneNotified = useRef(false)
  // State updates are not instant, so a quick double click would pass the "submitting" check twice. A ref changes at once.
  const inFlight = useRef(false)

  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
  }, [])

  const operationId = operation?.operation_id ?? null
  useEffect(() => {
    if (!operationId) return undefined
    let active = true
    let timer = null
    const poll = async () => {
      try {
        const next = await getDeletion(operationId)
        if (!active) return
        if (!isOperation(next)) throw unexpectedResponse()
        setPollError(null)
        setOperation(next)
        if (documentIsGone(next) && !goneNotified.current) {
          goneNotified.current = true
          changed.current?.(next)
        }
        const delay = nextPollDelay(next)
        if (delay === null) changed.current?.(next)
        else timer = setTimeout(poll, delay)
      } catch (error) {
        if (!active) return
        setPollError(error?.code === 'unexpected_response' ? error : normalizeError(error))
        timer = setTimeout(poll, 4000)
      }
    }
    timer = setTimeout(poll, nextPollDelay(operation) ?? 0)
    return () => {
      active = false
      if (timer !== null) clearTimeout(timer)
    }
    // The poll restarts when the operation id changes or a retry is started; `operation` itself is read only for the first delay.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [operationId, pollNonce])

  const running = operation !== null && !isFinal(operation.status)
  const close = useCallback(() => {
    if (submitting) return
    dialog.current?.close()
    onClose()
  }, [submitting, onClose])

  const confirm = async () => {
    if (inFlight.current || submitting || operation || !canConfirmDeletion(typed, document.name)) return
    inFlight.current = true
    setSubmitting(true)
    setSubmitError(null)
    try {
      const started = await startDeletion(document.document_id, typed)
      if (!isOperation(started)) throw unexpectedResponse()
      setOperation(started)
      if (documentIsGone(started)) {
        goneNotified.current = true
        changed.current?.(started)
      }
    } catch (error) {
      setSubmitError(error?.code === 'unexpected_response' ? error : normalizeError(error))
    } finally {
      setSubmitting(false)
      inFlight.current = false
    }
  }

  const retry = async () => {
    if (inFlight.current) return
    inFlight.current = true
    setRetrying(true)
    try {
      setOperation(await retryDeletion(operation.operation_id))
      setPollError(null)
      setPollNonce((value) => value + 1)
    } catch (error) {
      setPollError(normalizeError(error))
    } finally {
      setRetrying(false)
      inFlight.current = false
    }
  }

  const matches = canConfirmDeletion(typed, document.name)
  return (
    <dialog
      ref={dialog}
      className="delete-dialog"
      aria-labelledby="delete-title"
      onCancel={(event) => {
        if (submitting || running) event.preventDefault() // Esc must not hide a deletion that is running
        else onClose()
      }}
    >
      <header className="delete-header">
        <h2 id="delete-title">{operation ? 'Deleting document' : 'Delete this document permanently?'}</h2>
        <button type="button" className="btn btn-ghost btn-icon" onClick={close} aria-label="Close" disabled={submitting}>
          <X size={18} aria-hidden="true" />
        </button>
      </header>
      <div className="delete-body">
        <dl className="kv delete-facts">
          <dt>Document</dt>
          <dd>{document.name}</dd>
          <dt>S3 bucket</dt>
          <dd className="mono">{options.s3_bucket}</dd>
          <dt>S3 object key</dt>
          <dd className="mono">{document.s3_key}</dd>
        </dl>
        {!operation && (
          <>
            <Banner tone="danger" title="This cannot be undone">
              <p>
                The file is <strong>permanently deleted from Amazon S3</strong>, and then removed from the Bedrock Knowledge Base index. The AWS Context
                graph is checked afterwards, and the entities that only this document referenced are listed in a dry-run plan that you approve
                separately. The bucket has no versioning, so the file cannot be restored.
              </p>
            </Banner>
            <label className="delete-confirm">
              <span>
                Type the file name <code>{document.name}</code> to confirm
              </span>
              <input
                className="field"
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault()
                    confirm()
                  }
                }}
                autoComplete="off"
                spellCheck="false"
                aria-invalid={typed !== '' && !matches}
                disabled={submitting}
              />
            </label>
            {submitError && (
              <Banner tone="danger" title={errorTitle(submitError)}>
                <p>{submitError.message}</p>
                {errorHint(submitError) && <p>{errorHint(submitError)}</p>}
                <p>Nothing was deleted.</p>
              </Banner>
            )}
          </>
        )}
        {operation && <Progress operation={operation} retrying={retrying} onRetry={retry} pollError={pollError} />}
      </div>
      <footer className="delete-footer">
        {!operation ? (
          <>
            <button type="button" className="btn" onClick={close} disabled={submitting}>
              Cancel
            </button>
            <button type="button" className="btn btn-danger" onClick={confirm} disabled={!matches || submitting}>
              {submitting ? 'Starting...' : 'Delete permanently'}
            </button>
          </>
        ) : (
          <button type="button" className="btn" onClick={close}>
            {running ? 'Close (keeps running)' : 'Close'}
          </button>
        )}
      </footer>
    </dialog>
  )
}
