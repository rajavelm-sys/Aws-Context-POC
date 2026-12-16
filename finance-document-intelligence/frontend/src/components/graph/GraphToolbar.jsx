import { useState } from 'react'
import { Eye, Info, RefreshCw, RotateCcw, Search, X } from 'lucide-react'
import { LAYOUTS, ONTOLOGY_FILTERS, hiddenReason } from '../../lib/graphView.js'

/**
 * Search, filters, layout, the entity count and the refresh action, in one row above the canvas.
 * Everything here works on the real graph: the search looks through every entity (also the ones a filter hides) and
 * choosing a hidden entity brings it onto the canvas.
 */
export default function GraphToolbar({
  model,
  query,
  onQuery,
  results,
  visibleIds,
  view,
  onPick,
  onOntology,
  onType,
  layout,
  onLayout,
  counts,
  isDefaultView,
  onShowAll,
  onResetView,
  onReload,
  loading,
}) {
  const [open, setOpen] = useState(false)
  const [help, setHelp] = useState(false)
  const showResults = open && query.trim() !== ''
  return (
    <section className="card graph-toolbar" aria-label="Graph toolbar">
      <div
        className="toolbar-search"
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
        }}
      >
        <div className="input-with-icon">
          <Search size={16} aria-hidden="true" />
          <input
            type="search"
            className="field"
            placeholder="Search entities by name"
            aria-label="Search entities by name"
            value={query}
            onChange={(event) => {
              onQuery(event.target.value)
              setOpen(true)
            }}
            onFocus={() => setOpen(true)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                onQuery('')
                setOpen(false)
              } else if (event.key === 'Enter' && results[0]) {
                event.preventDefault()
                onPick(results[0].id)
                setOpen(false)
              }
            }}
          />
        </div>
        {showResults && (
          <ul className="search-results" role="listbox" aria-label="Matching entities">
            {results.length === 0 ? (
              <li className="search-empty muted small">No entity matches &ldquo;{query.trim()}&rdquo;.</li>
            ) : (
              results.slice(0, 8).map((node) => {
                const reason = hiddenReason(node, visibleIds, view)
                return (
                  <li key={node.id} role="option" aria-selected="false">
                    <button
                      type="button"
                      className="search-result"
                      onClick={() => {
                        onPick(node.id)
                        setOpen(false)
                      }}
                    >
                      <span className="legend-dot" style={{ background: node.color }} aria-hidden="true" />
                      <span className="search-result-name">{node.label}</span>
                      <span className="muted small">{node.type}</span>
                      {reason && <span className="search-hidden small">hidden: {reason}</span>}
                    </button>
                  </li>
                )
              })
            )}
            {results.length > 8 && <li className="search-empty muted small">{results.length - 8} more. Type more to narrow the search.</li>}
          </ul>
        )}
      </div>

      <label className="toolbar-field">
        <span>Ontology</span>
        <select className="field" value={view.ontology} onChange={(event) => onOntology(event.target.value)} aria-label="Ontology filter">
          {ONTOLOGY_FILTERS.map((option) => (
            <option key={option.id} value={option.id}>
              {option.label}
            </option>
          ))}
        </select>
      </label>
      <label className="toolbar-field">
        <span>Entity type</span>
        <select className="field" value={view.type} onChange={(event) => onType(event.target.value)} aria-label="Entity type filter">
          <option value="all">All types</option>
          {model.types.map((type) => (
            <option key={type.label} value={type.label}>
              {type.label} ({type.count})
            </option>
          ))}
        </select>
      </label>
      <label className="toolbar-field">
        <span>Layout</span>
        <select className="field" value={layout} onChange={(event) => onLayout(event.target.value)} aria-label="Layout">
          {LAYOUTS.map((option) => (
            <option key={option.id} value={option.id}>
              {option.label}
            </option>
          ))}
        </select>
      </label>

      <div className="toolbar-counts" role="status" aria-live="polite">
        <strong>
          {counts.nodes} of {counts.totalNodes}
        </strong>{' '}
        entities
        <span className="muted small">
          {' '}
          &middot; {counts.edges} of {counts.totalEdges} relationships
        </span>
      </div>

      <div className="toolbar-actions">
        <button type="button" className="btn btn-sm" onClick={onShowAll} disabled={counts.nodes === counts.totalNodes && counts.edges === counts.totalEdges}>
          <Eye size={15} aria-hidden="true" /> Show all
        </button>
        <button type="button" className="btn btn-sm" onClick={onResetView} disabled={isDefaultView} title="Back to the default view">
          <RotateCcw size={15} aria-hidden="true" /> Reset
        </button>
        <button type="button" className="btn btn-sm" onClick={onReload} disabled={loading}>
          <RefreshCw size={15} className={loading ? 'spin' : undefined} aria-hidden="true" /> Refresh graph
        </button>
        <button type="button" className="btn btn-ghost btn-icon" onClick={() => setHelp((value) => !value)} aria-expanded={help} aria-label="How to use the graph">
          {help ? <X size={16} aria-hidden="true" /> : <Info size={16} aria-hidden="true" />}
        </button>
      </div>
      {help && (
        <div className="toolbar-help" role="note">
          <p>
            <strong>Click</strong> an entity to see its relationships and properties. <strong>Double-click</strong> it to reveal its neighbours.
            <strong> Focus</strong> shows only one entity and the ones next to it. Hover a line, or select an entity, to read the relationship names.
          </p>
          <p>
            The ontology schema (classes and properties that describe the data) is hidden at first so the business entities stand out. Choose{' '}
            <em>All entities</em> or <em>Show all</em> to see everything. Nothing is removed from the graph: the counts above always show how much is drawn.
          </p>
        </div>
      )}
    </section>
  )
}
