import { Eye, X } from 'lucide-react'
import { categoryNameOf } from '../../lib/documents.js'
import { DASH, formatBytes, formatDateTime } from '../../lib/format.js'
import IngestionStatus from './IngestionStatus.jsx'
import InvoiceFields from './InvoiceFields.jsx'
import PreviewPane from './PreviewPane.jsx'

/** Side panel for one document: its metadata, and the PDF preview once "View PDF" was chosen. */
export default function DocumentDetails({ document, showPreview, onView, onClose, onStatusChange, statusEpoch = 0, invoiceEpoch = 0 }) {
  return (
    <aside className="card details" aria-labelledby="details-title">
      <div className="card-header">
        <h2 id="details-title" className="details-title">
          {document.name}
        </h2>
        <button type="button" className="btn btn-ghost btn-icon" onClick={onClose} aria-label="Close the details panel">
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <div className="card-body details-body">
        <dl className="kv">
          <dt>Category</dt>
          <dd>{categoryNameOf(document)}</dd>
          <dt>Type</dt>
          <dd>{document.file_type ? document.file_type.toUpperCase() : DASH}</dd>
          <dt>Size</dt>
          <dd title={`${document.size_bytes} bytes`}>{formatBytes(document.size_bytes)}</dd>
          <dt>Last modified</dt>
          <dd title={document.last_modified ?? undefined}>{formatDateTime(document.last_modified)}</dd>
          <dt>S3 key</dt>
          <dd className="mono">{document.s3_key}</dd>
        </dl>

        <IngestionStatus key={`status-${document.document_id}-${statusEpoch}`} documentId={document.document_id} onChange={onStatusChange} />
        {document.category === 'invoices' && <InvoiceFields key={`invoice-${document.document_id}-${invoiceEpoch}`} documentId={document.document_id} />}
        {showPreview ? (
          <PreviewPane key={document.document_id} document={document} />
        ) : (
          <button type="button" className="btn btn-primary" onClick={onView}>
            <Eye size={16} aria-hidden="true" /> View PDF
          </button>
        )}
      </div>
    </aside>
  )
}
