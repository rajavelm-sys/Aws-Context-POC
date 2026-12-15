/**
 * Entity types found in the graph, in their colours, with counts. `notes` are explanations from the
 * backend (for example which ontology types have no entities) and are shown once, here.
 */
export default function GraphLegend({ types, notes = [] }) {
  return (
    <section className="card graph-legend" aria-label="Entity types">
      <ul className="legend-list">
        {types.map((type) => (
          <li key={type.label} className="legend-item">
            <span className="legend-dot" style={{ background: type.color }} aria-hidden="true" />
            <span>{type.label}</span>
            <span className="sr-only">: </span>
            <span className="legend-count">{type.count}</span>
          </li>
        ))}
      </ul>
      {notes.map((note) => (
        <p key={note} className="muted small">
          {note}
        </p>
      ))}
    </section>
  )
}
