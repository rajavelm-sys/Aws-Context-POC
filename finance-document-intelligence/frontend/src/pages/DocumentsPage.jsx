import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Files, RefreshCw, Search, Upload } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { getDeletionOptions, getDocuments } from '../api/endpoints.js'
import CleanupPanel from '../components/documents/CleanupPanel.jsx'
import DeleteDocumentDialog from '../components/documents/DeleteDocumentDialog.jsx'
import DocumentDetails from '../components/documents/DocumentDetails.jsx'
import DocumentTable from '../components/documents/DocumentTable.jsx'
import UploadPanel from '../components/documents/UploadPanel.jsx'
import Banner from '../components/ui/Banner.jsx'
import EmptyState from '../components/ui/EmptyState.jsx'
import ErrorState from '../components/ui/ErrorState.jsx'
import LoadingState from '../components/ui/LoadingState.jsx'
import PageHeader from '../components/ui/PageHeader.jsx'
import { useApi } from '../hooks/useApi.js'
import { usePageTitle } from '../hooks/usePageTitle.js'
import { graphJustUpdated } from '../lib/ingestionStatus.js'
import { markGraphChanged } from '../lib/freshness.js'
import { categoriesOf, filterDocuments, sortDocuments } from '../lib/documents.js'
import { pluralize } from '../lib/format.js'
import './documents.css'

export default function DocumentsPage() {
  usePageTitle('Documents')
  const [params, setParams] = useSearchParams()
  const { data, error, loading, reload } = useApi(getDocuments)
  // Whether deleting is switched on is decided by the backend (DOCUMENT_DELETION_ENABLED). If it cannot be read, deleting stays off.
  const { data: deletion } = useApi(getDeletionOptions)
  const [deleting, setDeleting] = useState(null)
  // The invoice fields are read again after a status change (a newly indexed invoice then has fields).
  const [invoiceEpoch, setInvoiceEpoch] = useState(0)
  // When the status of the open document changes, read the list again (the previous list stays on screen while it loads).
  // A document that has just reached the knowledge graph also makes the Knowledge Graph screen read AWS again.
  const onStatusChange = useCallback(
    (next, previous) => {
      if (graphJustUpdated(previous, next)) markGraphChanged()
      setInvoiceEpoch((value) => value + 1)
      reload()
    },
    [reload],
  )
  const [uploadOpen, setUploadOpen] = useState(false)
  // The document that was just uploaded is selected at once, before the reloaded list contains it, without the
  // "not found" notice. The epoch restarts the status panel when an ingestion was started afterwards (see UploadPanel).
  const [pendingId, setPendingId] = useState(null)
  const [statusEpoch, setStatusEpoch] = useState(0)
  const onDocumentReady = useCallback(
    (document) => {
      setPendingId(document.document_id)
      setStatusEpoch((value) => value + 1)
      reload()
      setParams({ doc: document.document_id })
    },
    [reload, setParams],
  )
  // The object has left S3 (or the deletion reached its final status): read the list again, make the graph screen read AWS again,
  // and close the details of the document that is gone.
  const onDeletionChanged = useCallback(
    (operation) => {
      markGraphChanged()
      reload()
      setInvoiceEpoch((value) => value + 1)
      setParams((current) => (current.get('doc') === operation.document_id ? {} : current))
    },
    [reload, setParams],
  )
  const openExisting = useCallback((documentId) => setParams({ doc: documentId }), [setParams])
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('')

  const documents = useMemo(() => sortDocuments(data?.documents ?? []), [data])
  const categories = useMemo(() => categoriesOf(documents), [documents])
  const visible = useMemo(() => filterDocuments(documents, { search, category }), [documents, search, category])

  // The selected document lives in the address (?doc=...&view=pdf), so links can open it directly.
  const selectedId = params.get('doc')
  const showPreview = params.get('view') === 'pdf'
  const selected = documents.find((doc) => doc.document_id === selectedId) ?? null
  const notFound = Boolean(selectedId) && Boolean(data) && !selected && selectedId !== pendingId

  // Once a preview is open it follows the selection, so documents can be compared one after another.
  const open = (doc) => setParams(showPreview ? { doc: doc.document_id, view: 'pdf' } : { doc: doc.document_id })
  const view = (doc) => setParams({ doc: doc.document_id, view: 'pdf' })
  const close = () => setParams({})
  const clearFilters = () => {
    setSearch('')
    setCategory('')
  }

  // On narrow screens the panel sits below the table: bring it into view when a document is chosen.
  const panelRef = useRef(null)
  const hasSelection = Boolean(selected)
  useEffect(() => {
    if (hasSelection && window.matchMedia('(max-width: 1199px)').matches) {
      panelRef.current?.scrollIntoView({ block: 'nearest' })
    }
  }, [hasSelection, selectedId])

  return (
    <div className="page">
      <PageHeader
        title="Documents"
        description={data ? `${pluralize(data.total, 'PDF')} stored under ${data.prefix}` : 'PDF files stored in Amazon S3.'}
        actions={
          <>
            <button type="button" className="btn" onClick={reload} disabled={loading}>
            <RefreshCw size={16} className={loading ? 'spin' : undefined} aria-hidden="true" /> Refresh
          </button>
            <button type="button" className="btn btn-primary" onClick={() => setUploadOpen((open) => !open)} aria-expanded={uploadOpen}>
              <Upload size={16} aria-hidden="true" /> Upload document
            </button>
          </>
        }
      />

      {data?.truncated && (
        <Banner tone="warning" title="The list is not complete">
          The bucket holds more files than the backend lists at once, so some documents are not shown.
        </Banner>
      )}
      {notFound && (
        <Banner
          tone="warning"
          title="Document not found"
          actions={
            <button type="button" className="btn btn-sm" onClick={close}>
              Dismiss
            </button>
          }
        >
          The document in this link is not in the current list. It may have been removed or renamed.
        </Banner>
      )}

      {deleting && deletion && <DeleteDocumentDialog document={deleting} options={deletion} onClose={() => setDeleting(null)} onChanged={onDeletionChanged} />}
      {deletion && <CleanupPanel deletionEnabled={deletion.enabled} onChanged={reload} />}
      {uploadOpen && <UploadPanel onClose={() => setUploadOpen(false)} onDocumentReady={onDocumentReady} onOpenDocument={openExisting} />}
      <div className={`docs-layout${hasSelection ? ' has-selection' : ''}`}>
        <section className="card" aria-label="Document list">
          {!data && !error && (
            <LoadingState>Loading documents...</LoadingState>
          )}
          {error && <ErrorState error={error} onRetry={reload} />}
          {data && (
            <>
              <div className="toolbar">
                <div className="input-with-icon">
                  <Search size={16} aria-hidden="true" />
                  <input
                    type="search"
                    className="field"
                    placeholder="Search by name or category"
                    aria-label="Search documents"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                  />
                </div>
                <select className="field" aria-label="Filter by category" value={category} onChange={(event) => setCategory(event.target.value)}>
                  <option value="">All categories ({documents.length})</option>
                  {categories.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label} ({item.count})
                    </option>
                  ))}
                </select>
                <span className="result-count muted small" role="status">
                  {visible.length} of {documents.length} shown
                </span>
              </div>

              {documents.length === 0 && (
                <EmptyState icon={Files} title="No documents found">
                  Nothing was found under the configured S3 prefix.
                </EmptyState>
              )}
              {documents.length > 0 && visible.length === 0 && (
                <EmptyState
                  icon={Search}
                  title="No documents match"
                  action={
                    <button type="button" className="btn" onClick={clearFilters}>
                      Clear search and filter
                    </button>
                  }
                >
                  Try a different word or choose another category.
                </EmptyState>
              )}
              {visible.length > 0 && <DocumentTable documents={visible} selectedId={selectedId} onOpen={open} onView={view} onDelete={setDeleting} deleteEnabled={deletion?.enabled === true} label="Documents" />}
            </>
          )}
        </section>

        {selected && (
          <div className="details-slot" ref={panelRef}>
            <DocumentDetails document={selected} showPreview={showPreview} onView={() => view(selected)} onClose={close} onStatusChange={onStatusChange} statusEpoch={statusEpoch} invoiceEpoch={invoiceEpoch} />
          </div>
        )}
      </div>
    </div>
  )
}
