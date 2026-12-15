import { Fragment, useMemo, useState } from 'react'
import { ArrowRight, Search, X } from 'lucide-react'
import { connectionsOf, propertyEntries } from '../../lib/graph.js'

const LIST_LIMIT = 300

function Details({ node, model, onSelect, onSelectEdge, onClear, incomplete }) {
  const connections = connectionsOf(model, node.id)
  const properties = propertyEntries(node.raw.properties)
  return (
    <>
      <div className="card-header">
        <span className="panel-type" style={{ '--type-color': node.color }}>
          <span className="legend-dot" aria-hidden="true" /> {node.type}
        </span>
        <button type="button" className="btn btn-ghost btn-icon" onClick={onClear} aria-label="Close the entity details">
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <div className="card-body panel-body">
        <h2 className="panel-title">{node.label}</h2>
        {!node.named && <p className="muted small">AWS Context returned no name for this entity, so its label is built from its type and ID.</p>}
        <dl className="kv">
          <dt>Type</dt>
          <dd>{node.type}</dd>
          <dt>ID</dt>
          <dd className="mono">{node.id}</dd>
        </dl>

        <section aria-labelledby="connections-title">
          <h3 id="connections-title">Connections ({connections.length})</h3>
          {connections.length === 0 ? (
            <p className="muted small">
              {incomplete
                ? 'No relationships were returned for this entity. The graph is incomplete, so some may be missing.'
                : 'This entity has no relationships.'}
            </p>
          ) : (
            <ul className="connection-list">
              {connections.map((connection) => (
                <li key={connection.edgeId}>
                  <span className={`connection-arrow${connection.direction === 'in' ? ' is-in' : ''}`} aria-hidden="true">
                    <ArrowRight size={14} />
                  </span>
                  <span className="sr-only">{connection.direction === 'in' ? 'Incoming: ' : connection.direction === 'out' ? 'Outgoing: ' : 'Itself: '}</span>
                  <button type="button" className="link-button connection-label" onClick={() => onSelectEdge(connection.edgeId)} title="Show this relationship">
                    {connection.label}
                  </button>
                  <button type="button" className="link-button" onClick={() => onSelect(connection.other.id)}>
                    {connection.other.label}
                  </button>
                  <span className="muted small">{connection.other.type}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section aria-labelledby="properties-title">
          <h3 id="properties-title">Properties ({properties.length})</h3>
          {properties.length === 0 ? (
            <p className="muted small">AWS Context returned no properties for this entity.</p>
          ) : (
            <dl className="props">
              {properties.map((property) => (
                <div key={property.key} className="prop">
                  <dt>{property.key}</dt>
                  <dd>{property.kind === 'json' ? <pre>{property.value}</pre> : property.value}</dd>
                </div>
              ))}
            </dl>
          )}
        </section>
      </div>
    </>
  )
}

function EdgeDetails({ edge, model, onSelect, onClear }) {
  const byId = new Map(model.nodes.map((node) => [node.id, node]))
  const ends = [
    ['From', byId.get(edge.source)],
    ['To', byId.get(edge.target)],
  ]
  const properties = propertyEntries(edge.raw.properties)
  return (
    <>
      <div className="card-header">
        <span className="panel-type">Relationship</span>
        <button type="button" className="btn btn-ghost btn-icon" onClick={onClear} aria-label="Close the relationship details">
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <div className="card-body panel-body">
        <h2 className="panel-title">{edge.label}</h2>
        <dl className="kv">
          <dt>Type</dt>
          <dd className="mono">{edge.raw.type ?? 'Not provided'}</dd>
          {ends.map(([title, node]) => (
            <Fragment key={title}>
              <dt>{title}</dt>
              <dd>
                {node ? (
                  <>
                    <button type="button" className="link-button" onClick={() => onSelect(node.id)}>
                      {node.label}
                    </button>{' '}
                    <span className="muted small">{node.type}</span>
                  </>
                ) : (
                  'Not returned'
                )}
              </dd>
            </Fragment>
          ))}
          <dt>Source ID</dt>
          <dd className="mono">{edge.source}</dd>
          <dt>Target ID</dt>
          <dd className="mono">{edge.target}</dd>
        </dl>
        <section aria-labelledby="edge-properties-title">
          <h3 id="edge-properties-title">Properties ({properties.length})</h3>
          {properties.length === 0 ? (
            <p className="muted small">AWS Context returned no properties for this relationship besides its type.</p>
          ) : (
            <dl className="props">
              {properties.map((property) => (
                <div key={property.key} className="prop">
                  <dt>{property.key}</dt>
                  <dd>{property.kind === 'json' ? <pre>{property.value}</pre> : property.value}</dd>
                </div>
              ))}
            </dl>
          )}
        </section>
      </div>
    </>
  )
}

function EntityList({ model, onSelect }) {
  const [query, setQuery] = useState('')
  const shown = useMemo(() => {
    const needle = query.trim().toLowerCase()
    const list = needle ? model.nodes.filter((node) => `${node.label} ${node.type}`.toLowerCase().includes(needle)) : model.nodes
    return list
  }, [model, query])

  return (
    <>
      <div className="card-header">
        <h2>Entities ({model.nodes.length})</h2>
      </div>
      <div className="card-body panel-body">
        <p className="muted small">Select an entity on the canvas, or choose one here, to see its properties and relationships.</p>
        <div className="input-with-icon">
          <Search size={16} aria-hidden="true" />
          <input type="search" className="field" placeholder="Find an entity" aria-label="Find an entity" value={query} onChange={(event) => setQuery(event.target.value)} />
        </div>
        {shown.length === 0 ? (
          <p className="muted small">No entity matches.</p>
        ) : (
          <ul className="entity-list">
            {shown.slice(0, LIST_LIMIT).map((node) => (
              <li key={node.id}>
                <button type="button" className="entity-list-item" onClick={() => onSelect(node.id)}>
                  <span className="legend-dot" style={{ background: node.color }} aria-hidden="true" />
                  <span className="entity-list-name">{node.label}</span>
                  <span className="muted small">{node.type}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {shown.length > LIST_LIMIT && <p className="muted small">Showing the first {LIST_LIMIT}. Type to narrow the list.</p>}
      </div>
    </>
  )
}

/** Right-hand panel: the selected relationship or entity, or the list of all entities when nothing is selected. */
export default function EntityPanel({ model, selected, selectedEdge = null, onSelect, onSelectEdge, onClear, incomplete = false }) {
  let content = <EntityList model={model} onSelect={onSelect} />
  if (selectedEdge) content = <EdgeDetails edge={selectedEdge} model={model} onSelect={onSelect} onClear={onClear} />
  else if (selected) content = <Details node={selected} model={model} onSelect={onSelect} onSelectEdge={onSelectEdge} onClear={onClear} incomplete={incomplete} />
  return (
    <aside className="card graph-panel" aria-label="Entity details">
      {content}
    </aside>
  )
}
