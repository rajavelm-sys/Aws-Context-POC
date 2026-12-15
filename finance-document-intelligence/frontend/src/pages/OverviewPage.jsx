import { ArrowRight, Banknote, Building2, Files, MessagesSquare, Receipt, RefreshCw, Waypoints } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'
import { getOverview } from '../api/endpoints.js'
import DocumentTable from '../components/documents/DocumentTable.jsx'
import CategoryChart from '../components/overview/CategoryChart.jsx'
import Banner from '../components/ui/Banner.jsx'
import EmptyState from '../components/ui/EmptyState.jsx'
import ErrorState from '../components/ui/ErrorState.jsx'
import LoadingState from '../components/ui/LoadingState.jsx'
import MetricCard from '../components/ui/MetricCard.jsx'
import PageHeader from '../components/ui/PageHeader.jsx'
import { useApi } from '../hooks/useApi.js'
import { usePageTitle } from '../hooks/usePageTitle.js'
import { formatDateTime } from '../lib/format.js'
import './overview.css'

const QUICK_LINKS = [
  { to: '/documents', icon: Files, title: 'Browse documents', text: 'Search the PDFs and preview them.' },
  { to: '/assistant', icon: MessagesSquare, title: 'Ask the AI Assistant', text: 'Get answers from the documents, with sources.' },
  { to: '/graph', icon: Waypoints, title: 'Explore the knowledge graph', text: 'See the entities found in AWS Context and how they relate.' },
]

export default function OverviewPage() {
  usePageTitle('Overview')
  const navigate = useNavigate()
  const { data, error, loading, reload } = useApi(getOverview)

  const openDocument = (doc, view) => navigate(`/documents?doc=${encodeURIComponent(doc.document_id)}${view ? '&view=pdf' : ''}`)

  return (
    <div className="page">
      <PageHeader
        title="Overview"
        description={data ? `Figures read from AWS at ${formatDateTime(data.generated_at)}.` : 'Figures read live from the documents in AWS.'}
        actions={
          <button type="button" className="btn" onClick={reload} disabled={loading}>
            <RefreshCw size={16} className={loading ? 'spin' : undefined} aria-hidden="true" /> Refresh
          </button>
        }
      />

      {error ? (
        <section className="card">
          <ErrorState error={error} onRetry={reload} />
        </section>
      ) : (
        <>
          <section className="metrics" aria-label="Key figures">
            <MetricCard icon={Files} label="Total documents" metric={data?.total_documents} />
            <MetricCard icon={Receipt} label="Invoices" metric={data?.invoice_count} />
            <MetricCard icon={Building2} label="Suppliers" metric={data?.supplier_count} />
            <MetricCard icon={Banknote} label="Outstanding amount" metric={data?.outstanding_amount} />
          </section>

          {data?.notes?.length > 0 && (
            <Banner tone="info">
              {data.notes.map((note) => (
                <p key={note}>{note}</p>
              ))}
            </Banner>
          )}

          <div className="overview-grid">
            <section className="card" aria-labelledby="chart-title">
              <div className="card-header">
                <h2 id="chart-title">Documents by category</h2>
              </div>
              <div className="card-body">
                {!data && <LoadingState>Loading categories...</LoadingState>}
                {data && data.categories.length === 0 && <EmptyState title="No categories">No documents were found under the configured S3 prefix.</EmptyState>}
                {data && data.categories.length > 0 && <CategoryChart categories={data.categories} />}
              </div>
            </section>

            <section className="card" aria-labelledby="quick-title">
              <div className="card-header">
                <h2 id="quick-title">Quick navigation</h2>
              </div>
              <div className="card-body">
                <ul className="quick-links">
                  {QUICK_LINKS.map(({ to, icon: Icon, title, text }) => (
                    <li key={to}>
                      <Link to={to} className="quick-link">
                        <span className="quick-icon" aria-hidden="true">
                          <Icon size={18} />
                        </span>
                        <span className="quick-text">
                          <strong>{title}</strong>
                          <span className="muted small">{text}</span>
                        </span>
                        <ArrowRight size={16} className="muted" aria-hidden="true" />
                      </Link>
                    </li>
                  ))}
                </ul>
              </div>
            </section>
          </div>

          <section className="card" aria-labelledby="recent-title">
            <div className="card-header">
              <h2 id="recent-title">Recent documents</h2>
              <Link to="/documents" className="small">
                View all documents
              </Link>
            </div>
            <div className="card-body table-card">
              {!data && <LoadingState>Loading documents...</LoadingState>}
              {data && data.recent_documents.length === 0 && <EmptyState title="No documents yet">Nothing was found under the configured S3 prefix.</EmptyState>}
              {data && data.recent_documents.length > 0 && (
                <DocumentTable
                  documents={data.recent_documents}
                  label="Recently modified documents"
                  onOpen={(doc) => openDocument(doc, false)}
                  onView={(doc) => openDocument(doc, true)}
                />
              )}
            </div>
          </section>
        </>
      )}
    </div>
  )
}
