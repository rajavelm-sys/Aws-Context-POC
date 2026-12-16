import { LoaderCircle } from 'lucide-react'
import { errorHint, errorTitle, missingPermission } from '../../api/errors.js'
import { describeItem, describeStatus, formatMs, referenceLabel } from '../../lib/comparison.js'
import { pluralize, truncate } from '../../lib/format.js'
import SourceList from '../assistant/SourceList.jsx'
import Markdown from '../markdown/Markdown.jsx'
import Banner from '../ui/Banner.jsx'

/** While this pipeline is still working. The other panel can already be showing its result. */
function Pending({ label }) {
  return (
    <div className="result-pending" role="status">
      <LoaderCircle size={18} className="spin" aria-hidden="true" />
      <span>{label} is searching the documents...</span>
    </div>
  )
}

function Citations({ citations }) {
  if (!citations?.length) return null
  return (
    <details className="result-details">
      <summary>
        Citations<span className="section-count">{citations.length}</span>
      </summary>
      <ol className="citation-list">
        {citations.map((citation, index) => (
          <li key={index}>
            {citation.answer_span && <q className="citation-span">{truncate(citation.answer_span, 160)}</q>}
            {citation.span_start != null && (
              <span className="muted small">
                {' '}
                characters {citation.span_start} to {citation.span_end}
              </span>
            )}
            <ul>
              {citation.references.map((reference, position) => (
                <li key={position}>
                  <span className={`ref-kind ref-${reference.kind}`}>{reference.kind}</span> {referenceLabel(reference)}
                  {reference.kind !== 'chunk' && reference.result_index == null && <span className="muted small"> (not in the retrieved context)</span>}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ol>
    </details>
  )
}

function RetrievedContext({ items }) {
  if (!items?.length) return null
  return (
    <details className="result-details">
      <summary>
        Retrieved context<span className="section-count">{items.length}</span>
      </summary>
      <ul className="retrieved-list">
        {items.map((item) => (
          <li key={item.index} className={item.cited ? 'is-cited' : undefined}>
            <div className="retrieved-head">
              <span className={`ref-kind ref-${item.item_type}`}>{item.item_type}</span>
              <strong>{describeItem(item)}</strong>
              {item.source?.page_number != null && <span className="muted small">p. {item.source.page_number}</span>}
              {item.cited && <span className="badge badge-info">cited</span>}
            </div>
            {(item.text || item.summary) && <p className="retrieved-text">{truncate(item.text || item.summary, 500)}</p>}
          </li>
        ))}
      </ul>
    </details>
  )
}

function Graph({ nodes, edges, documents }) {
  if (!nodes?.length && !edges?.length && !documents?.length) return null
  return (
    <details className="result-details">
      <summary>
        Graph: {pluralize(nodes?.length ?? 0, 'node')}, {pluralize(edges?.length ?? 0, 'relationship')}, {pluralize(documents?.length ?? 0, 'document')}
      </summary>
      {nodes?.length > 0 && (
        <>
          <h5>Nodes</h5>
          <ul className="graph-list">
            {nodes.map((node) => (
              <li key={node.id}>
                <strong>{node.node_type || 'Node'}</strong> <code>{node.id}</code>
                <span className="muted small"> {summarizeProperties(node.properties)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {edges?.length > 0 && (
        <>
          <h5>Relationships</h5>
          <ul className="graph-list">
            {edges.map((edge, index) => (
              <li key={index}>
                <code>{edge.source}</code> <span aria-hidden="true">&rarr;</span>
                <span className="sr-only"> to </span> <code>{edge.target}</code> <strong>{edge.type || 'relationship'}</strong>
              </li>
            ))}
          </ul>
        </>
      )}
      {documents?.length > 0 && (
        <>
          <h5>Documents</h5>
          <ul className="graph-list">
            {documents.map((document) => (
              <li key={document.aws_document_id}>{document.source?.document_name || document.aws_document_id}</li>
            ))}
          </ul>
        </>
      )}
    </details>
  )
}

/** The first few property values of a node, for a one-line description. */
function summarizeProperties(properties) {
  const entries = Object.entries(properties || {}).filter(([key, value]) => key !== 'nodeType' && ['string', 'number', 'boolean'].includes(typeof value))
  return entries
    .slice(0, 4)
    .map(([key, value]) => `${key}: ${truncate(String(value), 40)}`)
    .join(' \u00b7 ')
}

function Trace({ trace }) {
  if (!trace?.length) return null
  return (
    <details className="result-details">
      <summary>
        Retrieval trace<span className="section-count">{trace.length}</span>
      </summary>
      <ol className="trace-list">
        {trace.map((event, index) => (
          <li key={event.id || index}>
            <strong>{event.step || 'Step'}</strong> <span className="muted small">{event.status}</span>
            {event.message && <p>{truncate(event.message, 240)}</p>}
            {event.queries?.length > 0 && <p className="muted small">Query: {event.queries.map((q) => truncate(typeof q === 'string' ? q : JSON.stringify(q), 120)).join(' | ')}</p>}
            {event.warnings?.map((warning, position) => (
              <p key={`w${position}`} className="trace-warning">
                {warning}
              </p>
            ))}
            {event.failures?.map((failure, position) => (
              <p key={`f${position}`} className="trace-failure">
                {failure}
              </p>
            ))}
          </li>
        ))}
      </ol>
    </details>
  )
}

/** A collapsed-by-default section: one line with a count, opened on demand. */
function Section({ title, count, children }) {
  return (
    <details className="result-details">
      <summary>
        {title}
        {count !== undefined && <span className="section-count">{count}</span>}
      </summary>
      <div className="section-body">{children}</div>
    </details>
  )
}

/**
 * One system's answer to one question, as a chat panel: a header (system, status, response time), the answer, and collapsed
 * sections for the sources, citations, retrieved context, graph and trace. `tone` is "kb" (blue) or "ctx" (teal).
 * `result` is null while the system is still working (`pending`) or when no result was saved for the turn.
 */
export default function ResultCard({ label, tone, result, pending }) {
  if (!result) {
    return (
      <article className={`result-card result-${tone}`} aria-label={`${label} result`}>
        <header className="result-head">
          <h3 className="result-label">{label}</h3>
        </header>
        <div className="result-body">{pending ? <Pending label={label} /> : <p className="muted">No result was saved for this question.</p>}</div>
      </article>
    )
  }
  const status = describeStatus(result.retrieval_status)
  const permission = missingPermission(result.error)
  const hint = result.error ? errorHint(result.error) : null
  return (
    <article className={`result-card result-${tone}`} aria-label={`${label} result`}>
      <header className="result-head">
        <h3 className="result-label">{label}</h3>
        <span className={`badge badge-${status.tone}`}>{status.label}</span>
        <span className="result-time" title="Time of this system's AWS call, measured on its own">
          {formatMs(result.elapsed_ms)}
        </span>
      </header>
      <div className="result-body">
        {result.history_turns_sent > 0 && <p className="muted small">{pluralize(result.history_turns_sent, 'earlier turn')} of this conversation sent with the question</p>}
        {result.error && (
          <Banner tone="danger" title={errorTitle(result.error)}>
            <p>{result.error.message}</p>
            {permission && (
              <p>
                Missing permission: <code>{permission}</code>
              </p>
            )}
            {hint && <p>{hint}</p>}
            <p className="muted small">Code: {result.error.code}</p>
          </Banner>
        )}
        {!result.error && result.message && (
          <Banner tone={result.retrieval_status === 'answered_without_citations' ? 'warning' : 'info'}>
            <p>{result.message}</p>
          </Banner>
        )}
        {result.warnings?.length > 0 && (
          <Banner tone="warning" title="Warnings">
            {result.warnings.map((warning, index) => (
              <p key={index}>{warning}</p>
            ))}
          </Banner>
        )}
        {result.answer && <Markdown text={result.answer} />}
        {result.sources?.length > 0 && (
          <Section title="Source documents" count={result.sources.length}>
            <SourceList sources={result.sources} hideTitle />
          </Section>
        )}
        <Citations citations={result.citations} />
        <RetrievedContext items={result.retrieved} />
        <Graph nodes={result.graph_nodes} edges={result.graph_edges} documents={result.document_references} />
        <Trace trace={result.trace} />
      </div>
    </article>
  )
}