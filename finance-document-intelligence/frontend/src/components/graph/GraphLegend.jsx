/**
 * Entity types of the whole graph, in their colours, with counts. A type can be turned off and on: a type that is
 * off (or that the ontology filter keeps out) is shown dimmed, with "shown / total" when only some of it is drawn.
 * `notes` are explanations from the backend (for example which ontology types have no entities), shown once, here.
 */
export default function GraphLegend({ types, shownCounts, hiddenTypes, onToggle, notes = [] }) {
  return (
    <section className="graph-legend" aria-label="Entity types">
      <ul className="legend-list">
        {types.map((type) => {
          const shown = shownCounts.get(type.label) || 0
          const off = hiddenTypes.has(type.label) || shown === 0
          return (
            <li key={type.label} className="legend-item">
              <button
                type="button"
                className={`legend-toggle${off ? ' is-off' : ''}`}
                style={{ '--type-color': type.color }}
                aria-pressed={!off}
                onClick={() => onToggle(type.label)}
                title={off ? `Show ${type.label}` : `Hide ${type.label}`}
              >
                <span className="legend-dot" aria-hidden="true" />
                <span>{type.label}</span>
                <span className="sr-only">: </span>
                <span className="legend-count">{shown === type.count || off ? type.count : `${shown}/${type.count}`}</span>
              </button>
            </li>
          )
        })}
      </ul>
      {notes.map((note) => (
        <p key={note} className="muted small">
          {note}
        </p>
      ))}
    </section>
  )
}
