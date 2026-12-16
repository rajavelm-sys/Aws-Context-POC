/**
 * The entity types of the graph, in their colours, with the number of entities of each, in a white card over the bottom-left corner of
 * the canvas. A type can be turned off and on: a type that is off (or that a filter keeps out) is shown dimmed, with "shown / total"
 * when only some of it is drawn.
 */
export default function GraphLegend({ types, shownCounts, hiddenTypes, onToggle }) {
  return (
    <section className="graph-legend" aria-label="Entity types">
      <h3 className="legend-title">Entity types</h3>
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
                <span className="legend-name">{type.label}</span>
                <span className="sr-only">: </span>
                <span className="legend-count">{shown === type.count || off ? type.count : `${shown}/${type.count}`}</span>
              </button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
