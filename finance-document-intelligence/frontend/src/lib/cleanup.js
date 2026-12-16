// Pure helpers for the graph cleanup and reconciliation panel. No React and no browser globals, so Node can test them.
export const CLEANUP_LABELS = {
  dry_run: 'Dry run (nothing sent)',
  backed_up: 'Backup written',
  awaiting_approval: 'Held for review',
  publishing: 'Being applied',
  verified: 'Applied and verified',
  rejected: 'Rejected',
  failed: 'Failed',
  stale: 'Out of date',
}
export const cleanupLabel = (status) => CLEANUP_LABELS[status] || status || '\u2014'
export function cleanupTone(status) {
  if (status === 'verified') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'rejected' || status === 'stale') return 'warning'
  return 'info'
}
const RUNNING = new Set(['backed_up', 'publishing'])
/** True while the backend is working on the plan and the screen should keep asking. */
export const cleanupIsRunning = (plan) => RUNNING.has(plan?.status)

/** A response is usable when it has the fields the panel reads. */
export function isPlan(value) {
  return Boolean(
    value && typeof value === 'object' && typeof value.plan_id === 'string' && typeof value.plan_hash === 'string' && Array.isArray(value.to_delete) && Array.isArray(value.to_retain),
  )
}

/**
 * What the reader may do next. Nothing is offered that the backend would refuse:
 * `draft` needs a dry run that can be executed, `publish` needs the held change set, `reject` needs either.
 */
export function cleanupActions(plan) {
  if (!plan) return { draft: false, publish: false, reject: false, why: null }
  const dry = plan.status === 'dry_run'
  const held = plan.status === 'awaiting_approval'
  let why = null
  if (dry && plan.to_delete.length === 0) why = 'Nothing in the graph can be shown to belong only to deleted documents.'
  else if (dry && plan.blockers?.length) why = plan.blockers.join(' ')
  else if (dry && !plan.graph_deletion_enabled) why = 'Graph deletion is switched off (CONTEXT_GRAPH_DELETION_ENABLED). This is a dry run only.'
  else if (dry && plan.review_hold && !plan.review_hold.held) why = `${plan.review_hold.reason} Nothing can be created until one does.`
  else if (dry && !plan.review_hold) why = 'The curation policies could not be read, so it is not known whether a change set would be held for review.'
  else if (dry && !plan.review_hold_confirmed) why = 'A review hold is not confirmed (CONTEXT_REVIEW_HOLD_CONFIRMED), so a change set could not be inspected before it is applied.'
  return { draft: dry && Boolean(plan.executable), publish: held, reject: dry || held, why }
}

/** One line per reason, so the retained entities are explained and not just listed. */
export function groupByReason(items) {
  const groups = new Map()
  for (const item of items) {
    const list = groups.get(item.reason_code) ?? []
    list.push(item)
    groups.set(item.reason_code, list)
  }
  return [...groups.entries()].map(([code, list]) => ({ code, items: list }))
}

export const REASON_TITLES = {
  only_removed_documents: 'Only deleted documents referenced it',
  shared_with_live_document: 'Shared with a document that still exists',
  no_document_reference: 'No document it came from is recorded',
  not_extracted: 'Not written only by the extraction',
  linked_to_retained_entity: 'Related to an entity that is kept',
  live_relationship: 'The graph shows a relationship the history does not explain',
  unreadable: 'Relationships could not be read',
  out_of_scope: 'Belongs to another document',
  protected_type: 'System node (never deleted)',
}
export const reasonTitle = (code) => REASON_TITLES[code] || code

const ACTION_TEXT = {
  sync_knowledge_base: 'The Knowledge Base still lists it',
  check_context: 'The graph still has its Document node',
  in_progress: 'A deletion is already running',
  none: 'Nothing to do',
}
export const findingText = (finding) => ACTION_TEXT[finding?.action] || finding?.action || '\u2014'
/** The button that starts the sync is offered only when something needs it and deletion is on. */
export const canRunReconciliation = (report) => Boolean(report?.deletion_enabled && report.findings?.some((f) => f.action !== 'in_progress'))
