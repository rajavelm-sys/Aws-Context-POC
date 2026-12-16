import { useCallback, useEffect, useRef, useState } from 'react'
import { LoaderCircle, RefreshCw, ShieldCheck } from 'lucide-react'
import { normalizeError } from '../../api/client.js'
import {
  createCleanupPlan,
  draftCleanupPlan,
  getCleanupPlan,
  getLatestCleanupPlan,
  getReconciliation,
  publishCleanupPlan,
  rejectCleanupPlan,
  runReconciliation,
} from '../../api/endpoints.js'
import { errorTitle } from '../../api/errors.js'
import { canRunReconciliation, cleanupActions, cleanupIsRunning, cleanupLabel, cleanupTone, findingText, groupByReason, isPlan, reasonTitle } from '../../lib/cleanup.js'
import Banner from '../ui/Banner.jsx'

const unexpected = { code: 'unexpected_response', message: 'The backend answered with something that is not a cleanup plan.', details: {}, status: null }

function Items({ items, withDocuments }) {
  return (
    <ul className="cleanup-items">
      {items.map((item) => (
        <li key={item.node_id}>
          <strong>{item.label}</strong> <span className="muted small">{item.node_type?.split('::').pop()}</span>
          {withDocuments && item.removed_documents.length > 0 && <span className="muted small"> &middot; from {item.removed_documents.join(', ')}</span>}
          {item.live_documents.length > 0 && <span className="muted small"> &middot; still used by {item.live_documents.join(', ')}</span>}
          <div className="muted small mono">{item.node_id}</div>
        </li>
      ))}
    </ul>
  )
}

/** The dry-run report and the two-step approval of the graph cleanup, and the check for documents deleted outside the app. */
export default function CleanupPanel({ deletionEnabled, onChanged }) {
  const [plan, setPlan] = useState(null)
  const [report, setReport] = useState(null)
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState(null)
  const [started, setStarted] = useState(null)
  const inFlight = useRef(false)

  const [open, setOpen] = useState(false)
  // Nothing is requested until the reader opens the panel, so the Documents page makes no extra call on its own.
  useEffect(() => {
    if (!open) return undefined
    let active = true
    getLatestCleanupPlan()
      .then((latest) => active && isPlan(latest) && setPlan(latest))
      .catch(() => {}) // no plan yet, or the backend is not reachable: the buttons below say so when used
    return () => {
      active = false
    }
  }, [open])

  const work = useCallback(async (name, action) => {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(name)
    setError(null)
    try {
      await action()
    } catch (caught) {
      setError(caught?.code === 'unexpected_response' ? caught : normalizeError(caught))
    } finally {
      setBusy(null)
      inFlight.current = false
    }
  }, [])

  const accept = (next) => {
    if (!isPlan(next)) throw unexpected
    setPlan(next)
  }
  const planId = plan?.plan_id
  const running = cleanupIsRunning(plan)
  const changed = useRef(onChanged)
  useEffect(() => {
    changed.current = onChanged
  })
  // While AWS applies the plan, ask again every few seconds. Each answer is a new `plan` object, so the next timer starts even
  // when the status has not changed yet.
  useEffect(() => {
    if (!running) return undefined
    let active = true
    const timer = setTimeout(() => {
      getCleanupPlan(planId)
        .then((next) => {
          if (!active || !isPlan(next)) return
          setPlan(next)
          if (next.status === 'verified') changed.current?.()
        })
        .catch(() => {}) // the next round asks again
    }, 5000)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [running, planId, plan])

  const actions = cleanupActions(plan)
  const groups = plan ? groupByReason(plan.to_retain) : []
  return (
    <details className="card cleanup-panel" aria-label="Graph cleanup and reconciliation" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cleanup-title">
        <ShieldCheck size={18} aria-hidden="true" /> Graph cleanup and sync
      </summary>
      <header className="cleanup-header">
        <div className="cleanup-buttons">
          <button type="button" className="btn btn-sm" disabled={busy !== null} onClick={() => work('scan', async () => setReport(await getReconciliation()))}>
            {busy === 'scan' ? <LoaderCircle size={14} className="spin" aria-hidden="true" /> : <RefreshCw size={14} aria-hidden="true" />} Check for documents deleted outside the app
          </button>
          <button type="button" className="btn btn-sm" disabled={busy !== null} onClick={() => work('plan', async () => accept(await createCleanupPlan()))}>
            {busy === 'plan' ? <LoaderCircle size={14} className="spin" aria-hidden="true" /> : null} Dry run: what would be removed from the graph
          </button>
        </div>
      </header>
      <p className="muted small">
        Nothing here changes AWS until graph deletion is switched on and you approve a plan twice. The dry run only reads.
      </p>
      {error && (
        <Banner tone="danger" title={errorTitle(error)}>
          <p>{error.message}</p>
        </Banner>
      )}
      {report && (
        <div aria-label="Reconciliation report">
          <h3 className="delete-subtitle">
            Documents deleted outside the app ({report.findings.length}) &middot; {report.orphan_entities} entity(ies) without a document
          </h3>
          {report.warnings.map((warning) => (
            <p key={warning} className="muted small">{warning}</p>
          ))}
          {report.findings.length === 0 ? (
            <p className="muted small">S3, the Knowledge Base and the graph agree: no document needs a sync.</p>
          ) : (
            <ul className="cleanup-items">
              {report.findings.map((finding) => (
                <li key={finding.key}>
                  <strong>{finding.name}</strong> <span className="muted small">Knowledge Base: {finding.knowledge_base} &middot; graph: {finding.context.replaceAll('_', ' ')}</span>
                  <div className="muted small">{findingText(finding)}</div>
                </li>
              ))}
            </ul>
          )}
          {canRunReconciliation(report) && (
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy !== null}
              onClick={() =>
                work('run', async () => {
                  const result = await runReconciliation()
                  setStarted(result)
                  onChanged?.()
                })
              }
            >
              {busy === 'run' ? 'Starting...' : 'Sync these documents (never deletes in S3)'}
            </button>
          )}
          {!report.deletion_enabled && report.findings.length > 0 && <p className="muted small">Document deletion is switched off, so nothing can be synced from here.</p>}
          {started && (
            <p className="muted small">
              Started {started.started.length} operation(s){started.skipped.length ? `, skipped ${started.skipped.length}` : ''}.
            </p>
          )}
        </div>
      )}
      {plan && (
        <div aria-label="Cleanup plan">
          <div className="cleanup-status">
            <span className={`badge badge-${cleanupTone(plan.status)}`}>{cleanupLabel(plan.status)}</span>
            {running && <LoaderCircle size={14} className="spin" aria-hidden="true" />}
            <span className="muted small">
              scope: {plan.scope} &middot; plan <span className="mono">{plan.plan_hash.slice(0, 12)}</span> &middot; {plan.change_sets_read} change sets read
            </span>
          </div>
          {plan.review_hold && (
            <p className="small" data-testid="review-hold">
              <strong>Review hold:</strong> {plan.review_hold.held ? 'a policy holds direct changes for review.' : 'no policy holds direct changes, so a change set would be applied at once.'}
            </p>
          )}
          {plan.blockers.map((blocker) => (
            <Banner key={blocker} tone="warning" title="Not ready to execute">
              <p>{blocker}</p>
            </Banner>
          ))}
          {plan.error_message && (
            <Banner tone={plan.status === 'failed' ? 'danger' : 'warning'} title={plan.error_code || 'Note'}>
              <p>{plan.error_message}</p>
            </Banner>
          )}
          <p className="small">
            Kept as they are: {plan.preserved.ontology_classes} ontology classes, {plan.preserved.ontology_properties} ontology properties, {plan.preserved.retrieval_instructions} retrieval
            instruction, {plan.preserved.other_system_nodes} other system node(s).
          </p>
          <h3 className="delete-subtitle">Would be deleted ({plan.to_delete.length})</h3>
          {plan.to_delete.length === 0 ? <p className="muted small">Nothing.</p> : <Items items={plan.to_delete} withDocuments />}
          <h3 className="delete-subtitle">Kept ({plan.to_retain.length})</h3>
          {groups.map((group) => (
            <details key={group.code}>
              <summary>
                {reasonTitle(group.code)} ({group.items.length})
              </summary>
              <Items items={group.items} withDocuments />
            </details>
          ))}
          {actions.why && <p className="muted small">{actions.why}</p>}
          {plan.backup_file && <p className="muted small">Backup: <span className="mono">{plan.backup_file}</span></p>}
          <div className="cleanup-buttons">
            {actions.draft && (
              <button type="button" className="btn btn-sm" disabled={busy !== null} onClick={() => work('draft', async () => accept(await draftCleanupPlan(plan.plan_id, plan.plan_hash)))}>
                {busy === 'draft' ? 'Creating...' : 'Back up and create the change set for review'}
              </button>
            )}
            {actions.publish && (
              <button type="button" className="btn btn-sm btn-danger" disabled={busy !== null} onClick={() => work('publish', async () => accept(await publishCleanupPlan(plan.plan_id, plan.plan_hash)))}>
                {busy === 'publish' ? 'Approving...' : `Approve and delete ${plan.to_delete.length} entity(ies)`}
              </button>
            )}
            {actions.reject && (
              <button type="button" className="btn btn-sm" disabled={busy !== null} onClick={() => work('reject', async () => accept(await rejectCleanupPlan(plan.plan_id)))}>
                {plan.status === 'dry_run' ? 'Discard this plan' : 'Reject the change set'}
              </button>
            )}
          </div>
          {plan.status === 'awaiting_approval' && (
            <p className="muted small">
              The change set {plan.change_set_id} is held. Every operation was compared with this plan and is a delete of one planned node. Approving applies it.
            </p>
          )}
        </div>
      )}
      {!deletionEnabled && <p className="muted small">Document deletion is switched off: syncing documents deleted outside the app is unavailable.</p>}
    </details>
  )
}
