import { FileText } from 'lucide-react'
import { Link } from 'react-router-dom'

const nameOf = (source) => source.document_name || source.s3_uri || 'Unnamed document'
const keyOf = (source, index) => `${source.document_id ?? source.s3_uri ?? 'source'}-${source.page_number ?? 'x'}-${index}`

/**
 * The documents the model cited for an answer, as one compact row of chips under the answer.
 * A chip with a document id opens that PDF on the Documents screen. A source without one (AWS did not return a path
 * inside the configured bucket) is shown by name only. The retrieved passages sit behind one "Show excerpts" toggle,
 * so six sources take one or two lines instead of the whole screen.
 */
export default function SourceList({ sources, hideTitle = false }) {
  if (!Array.isArray(sources) || sources.length === 0) return null
  const withExcerpt = sources.filter((source) => source.excerpt)

  return (
    <section className="sources" aria-label="Sources">
      {!hideTitle && (
        <h4 className="sources-title">
          Sources <span className="sources-count">{sources.length}</span>
        </h4>
      )}

      <ul className="source-chips">
        {sources.map((source, index) => {
          const label = nameOf(source)
          const inner = (
            <>
              <FileText size={14} aria-hidden="true" />
              <span className="source-name">{label}</span>
              {source.page_number != null && <span className="source-page">p. {source.page_number}</span>}
            </>
          )
          return (
            <li key={keyOf(source, index)} className="source">
              {source.document_id ? (
                <Link className="source-chip" to={`/documents?doc=${encodeURIComponent(source.document_id)}&view=pdf`} title={`Open ${label}`}>
                  {inner}
                </Link>
              ) : (
                <span className="source-chip is-static" title={label}>
                  {inner}
                </span>
              )}
            </li>
          )
        })}
      </ul>

      {withExcerpt.length > 0 && (
        <details className="source-excerpts">
          <summary>Show excerpts ({withExcerpt.length})</summary>
          <ul>
            {withExcerpt.map((source, index) => (
              <li key={keyOf(source, index)} className="source-excerpt">
                <span className="source-excerpt-name">
                  {nameOf(source)}
                  {source.page_number != null && ` (p. ${source.page_number})`}
                </span>
                <p>{source.excerpt}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}
