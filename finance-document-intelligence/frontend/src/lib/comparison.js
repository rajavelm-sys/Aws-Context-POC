// Pure helpers for the retrieval comparison screen. No React and no browser globals, so Node can test them.
import { DASH, shortId } from './format.js'

export const PIPELINES = ['knowledge_base', 'aws_context']

export const PIPELINE_LABELS = {
  knowledge_base: 'AWS Knowledge Base',
  aws_context: 'AWS Context',
}

const STATUS = {
  answered_with_citations: { label: 'Answered with citations', tone: 'success' },
  answered_without_citations: { label: 'Answered without citations', tone: 'warning' },
  no_relevant_information: { label: 'No relevant information', tone: 'info' },
  error: { label: 'Failed', tone: 'danger' },
}

/** Label and badge tone for a retrieval status. An unknown status is shown as it is. */
export function describeStatus(status) {
  return STATUS[status] || { label: status || DASH, tone: 'muted' }
}

export function formatMs(ms) {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return DASH
  return `${Math.round(ms).toLocaleString('en-US')} ms`
}

// ------------------------------------------------------------------------------------------------------------------
// Live turn: what the screen knows while a question is still being answered
// ------------------------------------------------------------------------------------------------------------------

export function startLive(question) {
  return { question, turnId: null, conversationId: null, results: { knowledge_base: null, aws_context: null }, failure: null, turn: null }
}

/** Fold one stream event into the live turn. Returns a new object; unknown events change nothing. */
export function applyStreamEvent(live, event) {
  switch (event?.event) {
    case 'turn':
      return { ...live, turnId: event.turn_id, conversationId: event.conversation_id }
    case 'result':
      if (!PIPELINES.includes(event.pipeline)) return live
      return { ...live, results: { ...live.results, [event.pipeline]: event.result } }
    case 'complete':
      return { ...live, turn: event.turn }
    case 'error':
      return { ...live, failure: { status: null, code: event.error?.code || 'error', message: event.error?.message || 'The comparison failed.', details: {} } }
    default:
      return live
  }
}

// ------------------------------------------------------------------------------------------------------------------
// Technical summary of a conversation
// ------------------------------------------------------------------------------------------------------------------

/**
 * Plain counts for one conversation, per system: how many calls succeeded, how many failed, and the mean response time of the
 * successful ones (a call that timed out after minutes would distort a mean of all of them). No score, no ranking, no winner.
 */
export function describeRuns(turns) {
  const stats = {}
  for (const pipeline of PIPELINES) {
    const results = turns.map((turn) => turn[pipeline]).filter(Boolean)
    const times = results.filter((result) => result.status === 'success').map((result) => result.elapsed_ms).filter((ms) => Number.isFinite(ms))
    stats[pipeline] = {
      successful: results.filter((result) => result.status === 'success').length,
      failed: results.filter((result) => result.status === 'error').length,
      meanMs: times.length ? Math.round(times.reduce((sum, ms) => sum + ms, 0) / times.length) : null,
    }
  }
  return { questions: turns.length, systems: stats }
}
// ------------------------------------------------------------------------------------------------------------------
// Result details
// ------------------------------------------------------------------------------------------------------------------

/** A short readable name for what a citation reference points at. */
export function referenceLabel(reference) {
  if (!reference) return DASH
  const name = reference.source?.document_name
  const page = reference.source?.page_number
  switch (reference.kind) {
    case 'chunk':
      return `Chunk ${reference.result_index != null ? `#${reference.result_index + 1}` : ''}${name ? ` \u00b7 ${name}` : ''}${page != null ? ` p. ${page}` : ''}`.trim()
    case 'node':
      return `Node ${shortId(reference.node_id, 12)}`
    case 'edge':
      return `Edge ${shortId(reference.edge_from, 8)} \u2192 ${shortId(reference.edge_to, 8)}`
    case 'document':
      return name || shortId(reference.aws_document_id, 24)
    default:
      return DASH
  }
}

/** A one-line description of a retrieved item. */
export function describeItem(item) {
  switch (item.item_type) {
    case 'chunk':
      return item.source?.document_name || `Chunk #${item.index + 1}`
    case 'node':
      return `${item.node_type || 'Node'} \u00b7 ${shortId(item.node_id, 12)}`
    case 'edge':
      return `${item.edge_type || 'Edge'}: ${shortId(item.edge_from, 8)} \u2192 ${shortId(item.edge_to, 8)}`
    case 'document':
      return item.source?.document_name || shortId(item.aws_document_id, 24)
    default:
      return `Item #${item.index + 1}`
  }
}
