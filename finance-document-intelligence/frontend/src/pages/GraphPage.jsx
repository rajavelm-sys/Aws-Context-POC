import { useEffect, useMemo, useState } from 'react'
import { RefreshCw, Waypoints } from 'lucide-react'
import { getGraph } from '../api/endpoints.js'
import GraphWorkspace from '../components/graph/GraphWorkspace.jsx'
import Banner from '../components/ui/Banner.jsx'
import EmptyState from '../components/ui/EmptyState.jsx'
import ErrorState from '../components/ui/ErrorState.jsx'
import LoadingState from '../components/ui/LoadingState.jsx'
import PageHeader from '../components/ui/PageHeader.jsx'
import { useApi } from '../hooks/useApi.js'
import { usePageTitle } from '../hooks/usePageTitle.js'
import { clearGraphChanged, isGraphChanged } from '../lib/freshness.js'
import { buildGraphModel } from '../lib/graph.js'
import { pluralize } from '../lib/format.js'
import './graph.css'

export default function GraphPage() {
  usePageTitle('Knowledge Graph')
  // A document reached the graph while the Documents screen was open: skip the backend's 2 minute cache (refresh=true).
  const [fresh, setFresh] = useState(isGraphChanged)
  const { data, error, loading, reload, version } = useApi(getGraph, fresh)
  useEffect(() => {
    if (data && fresh) clearGraphChanged()
  }, [data, fresh])
  const model = useMemo(() => (data ? buildGraphModel(data) : null), [data])

  // "Reload from AWS" asks the backend to skip its 2 minute cache; the first load may use it.
  const refresh = () => (fresh ? reload() : setFresh(true))
  const incomplete = data ? data.complete === false || data.truncated : false

  // Everything the backend and this screen have to say about the data. A complete graph shows it quietly
  // under the legend; an incomplete one shows it in a warning that cannot be missed.
  const notes = []
  if (data) notes.push(...data.notes)
  if (model && model.droppedEdges > 0) {
    notes.push(`${pluralize(model.droppedEdges, 'relationship')} point to entities that AWS Context did not return, so they are not drawn.`)
  }

  return (
    <div className="page graph-page">
      <PageHeader
        title="Knowledge Graph"
        description={model ? `${pluralize(model.nodes.length, 'entity', 'entities')} and ${pluralize(model.edges.length, 'relationship')} read from AWS Context.` : 'Entities and relationships read from AWS Context.'}
        actions={
          <button type="button" className="btn" onClick={refresh} disabled={loading}>
            <RefreshCw size={16} className={loading ? 'spin' : undefined} aria-hidden="true" /> Reload from AWS
          </button>
        }
      />

      {error && (
        <section className="card">
          <ErrorState error={error} onRetry={reload} />
        </section>
      )}

      {!error && !data && (
        <section className="card">
          <LoadingState>Reading entities and relationships from AWS Context. The first load can take about 30 seconds.</LoadingState>
        </section>
      )}

      {data && (
        <>
          {incomplete && (
            <Banner tone="warning" title="The graph may be incomplete">
              {notes.map((note) => (
                <p key={note}>{note}</p>
              ))}
            </Banner>
          )}

          {model.nodes.length === 0 ? (
            <section className="card">
              <EmptyState
                icon={Waypoints}
                title="No entities found"
                action={
                  <button type="button" className="btn" onClick={refresh}>
                    Reload from AWS
                  </button>
                }
              >
                The Agent Context returned no entities to draw.
              </EmptyState>
            </section>
          ) : (
            <GraphWorkspace key={version} model={model} notes={incomplete ? [] : notes} incomplete={incomplete} />
          )}
        </>
      )}
    </div>
  )
}
