import { Fragment, useMemo, useState } from 'react'
import { ArrowRight, Crosshair, Expand, Minimize2, Search, X } from 'lucide-react'
import { connectionsOf, propertyEntries } from '../../lib/graph.js'

const LIST_LIMIT = 300

/** A collapsible block of the panel. */
function Section({ title, count, open = false, children }) {
  return (
    <details className="panel-section" open={open}>
      <summary>
        {title}
        {count !== undefined && <span className="panel-count">{count}</span>}
      </summary>
      <div className="panel-section-body">{children}</div>
    </details>
  )
}

function PropertyList({ properties, empty }) {
  if (properties.length === 0) return <p className="muted small">{empty}</p>
  return (
    <dl className="props">
      {properties.map((property) => (
        <div key={property.key} className="prop">
          <dt>{property.key}</dt>
          <dd>{property.kind === 'json' ? <pre>{property.value}</pre> : property.value}</dd>
        </div>
      ))}
    </dl>
  )
}

function ConnectionList({ items, onSelect, onSelectEdge, visibleIds, empty }) {
  if (items.length === 0) return <p className="muted small">{empty}</p>
  return (
    <ul className="connection-list">
      {items.map((connection) => (
        <li key={connection.edgeId}>
          {/* An arrow only for a relationship that has a direction: it then points from its source to its target. */}
          {connection.directional ? (
            <>
              <span className={`connection-arrow${connection.direction === 'in' ? ' is-in' : ''}`} aria-hidden="true">
                <ArrowRight size={14} />
              </span>
              <span className="sr-only">{connection.direction === 'in' ? 'Incoming: ' : connection.direction === 'out' ? 'Outgoing: ' : 'Itself: '}</span>
            </>
          ) : (
            <span className="connection-arrow is-plain" aria-hidden="true" />
          )}
          <button type="button" className="link-button connection-label" onClick={() => onSelectEdge(connection.edgeId)} title="Show this relationship">
            {connection.label}
          </button>
          <button type="button" className="link-button" onClick={() => onSelect(connection.other.id)}>
            {connection.other.label}
          </button>
          <span className="muted small">{connection.other.type}</span>
          {!visibleIds.has(connection.other.id) && <span className="panel-hidden small">not on the canvas</span>}
        </li>
      ))}
    </ul>
  )
}

function Details({ node, model, visibleIds, focused, onSelect, onSelectEdge, onClear, onFocus, onExitFocus, onExpand, incomplete }) {
  const connections = connectionsOf(model, node.id)
  const properties = propertyEntries(node.raw.properties)
  const connected = useMemo(() => {
    const unique = new Map()
    for (const connection of connections) if (connection.other.id !== node.id) unique.set(connection.other.id, connection.other)
    return [...unique.values()]
  }, [connections, node.id])
  const documents = connected.filter((other) => other.category === 'document')
  const none = incomplete
    ? 'No relationships were returned for this entity. The graph is incomplete, so some may be missing.'
    : 'This entity has no relationships.'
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
        {node.id.startsWith('canonical:') && (
          <p className="muted small">
            Its ID starts with <code>canonical:</code>: AWS Context creates these entities itself, not from a document, to stand for entities that are the same as
            each other (the relationship &ldquo;Same As&rdquo;).
          </p>
        )}
        <div className="panel-actions">
          {focused ? (
            <button type="button" className="btn btn-sm" onClick={onExitFocus}>
              <Minimize2 size={15} aria-hidden="true" /> Leave focus
            </button>
          ) : (
            <button type="button" className="btn btn-sm" onClick={() => onFocus(node.id)}>
              <Crosshair size={15} aria-hidden="true" /> Focus
            </button>
          )}
          <button type="button" className="btn btn-sm" onClick={() => onExpand(node.id)} title="Show the entities one more step away">
            <Expand size={15} aria-hidden="true" /> Expand
          </button>
        </div>
        <Section title="Overview" open>
          <dl className="kv">
            <dt>Type</dt>
            <dd>{node.type}</dd>
            <dt>Category</dt>
            <dd>{node.categoryLabel}</dd>
            <dt>ID</dt>
            <dd className="mono">{node.id}</dd>
            <dt>Ontology</dt>
            <dd data-testid="ontology">
              {model.ontologies.length === 0
                ? 'Not reported by the API'
                : model.ontologies.map((ontology, index) => (
                    <span key={ontology.id} title={ontology.arn ?? undefined}>
                      {index > 0 && ', '}
                      {ontology.id}
                    </span>
                  ))}
            </dd>
          </dl>
        </Section>
        <Section title="Relationships" count={connections.length} open>
          <ConnectionList items={connections} onSelect={onSelect} onSelectEdge={onSelectEdge} visibleIds={visibleIds} empty={none} />
        </Section>
        <Section title="Connected entities" count={connected.length}>
          {connected.length === 0 ? (
            <p className="muted small">No connected entities.</p>
          ) : (
            <ul className="entity-list">
              {connected.map((other) => (
                <li key={other.id}>
                  <button type="button" className="entity-list-item" onClick={() => onSelect(other.id)}>
                    <span className="legend-dot" style={{ background: other.color }} aria-hidden="true" />
                    <span className="entity-list-name">{other.label}</span>
                    <span className="muted small">{other.type}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Section>
        <Section title="Source documents" count={documents.length}>
          {documents.length === 0 ? (
            <p className="muted small">
              {node.category === 'document' ? 'This entity is itself a document.' : 'No document entity is connected to this entity in the graph.'}
            </p>
          ) : (
            <ul className="entity-list">
              {documents.map((document) => (
                <li key={document.id}>
                  <button type="button" className="entity-list-item" onClick={() => onSelect(document.id)}>
                    <span className="legend-dot" style={{ background: document.color }} aria-hidden="true" />
                    <span className="entity-list-name">{document.label}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Section>
        <Section title="Properties" count={properties.length} open>
          <PropertyList properties={properties} empty="AWS Context returned no properties for this entity." />
        </Section>
      </div>
    </>
  )
}

function EdgeDetails({ edge, model, onSelect, onClear }) {
  const byId = new Map(model.nodes.map((node) => [node.id, node]))
  // Only a relationship type that has a direction is shown as "from" and "to"; for the others the two ends are just the two entities.
  const ends = edge.directional
    ? [
        ['From', byId.get(edge.source)],
        ['To', byId.get(edge.target)],
      ]
    : [
        ['Entity', byId.get(edge.source)],
        ['Entity', byId.get(edge.target)],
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
          {ends.map(([title, node], position) => (
            <Fragment key={`${title}${position}`}>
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
          <dt>Direction</dt>
          <dd>{edge.directional ? 'From the first entity to the second' : 'None: this relationship type is not directional'}</dd>
          <dt>{edge.directional ? 'Source ID' : 'First ID'}</dt>
          <dd className="mono">{edge.source}</dd>
          <dt>{edge.directional ? 'Target ID' : 'Second ID'}</dt>
          <dd className="mono">{edge.target}</dd>
        </dl>
        <Section title="Properties" count={properties.length} open>
          <PropertyList properties={properties} empty="AWS Context returned no properties for this relationship besides its type." />
        </Section>
      </div>
    </>
  )
}

function EntityList({ model, visibleIds, onSelect }) {
  const [query, setQuery] = useState('')
  const shown = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return needle ? model.nodes.filter((node) => `${node.label} ${node.type}`.toLowerCase().includes(needle)) : model.nodes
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
                  {!visibleIds.has(node.id) && <span className="panel-hidden small">hidden</span>}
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
export default function EntityPanel({ model, selected, selectedEdge = null, visibleIds, focused, onSelect, onSelectEdge, onClear, onFocus, onExitFocus, onExpand, incomplete = false }) {
  let content = <EntityList model={model} visibleIds={visibleIds} onSelect={onSelect} />
  if (selectedEdge) content = <EdgeDetails edge={selectedEdge} model={model} onSelect={onSelect} onClear={onClear} />
  else if (selected) {
    content = (
      <Details
        node={selected}
        model={model}
        visibleIds={visibleIds}
        focused={focused}
        onSelect={onSelect}
        onSelectEdge={onSelectEdge}
        onClear={onClear}
        onFocus={onFocus}
        onExitFocus={onExitFocus}
        onExpand={onExpand}
        incomplete={incomplete}
      />
    )
  }
  return (
    <aside className="card graph-panel" aria-label="Entity details">
      {content}
    </aside>
  )
}
