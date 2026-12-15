import { getInvoices } from '../../api/endpoints.js'
import { useApi } from '../../hooks/useApi.js'
import { invoiceRows, invoicesForDocument, notesFor } from '../../lib/invoices.js'
import ErrorState from '../ui/ErrorState.jsx'
import LoadingState from '../ui/LoadingState.jsx'

/**
 * The invoice fields the backend extracted from this document (GET /api/invoices, read-only). Shown for documents in the
 * invoices folder. A value the backend could not extract is shown as "Not available"; nothing is calculated here.
 */
export default function InvoiceFields({ documentId }) {
  const { data, error, loading, reload } = useApi(getInvoices)
  const matches = data ? invoicesForDocument(data, documentId) : []

  return (
    <section className="invoice-fields" aria-labelledby="invoice-title">
      <h3 id="invoice-title" className="ingest-title">
        Invoice details
      </h3>
      {loading && !data && <LoadingState>Reading the invoice fields...</LoadingState>}
      {error && <ErrorState error={error} onRetry={reload} compact title="The invoice fields could not be read" />}
      {data && matches.length === 0 && (
        <p className="small muted">
          No invoice fields were extracted from this document. A document that was uploaded recently appears here once the Knowledge Base has indexed
          it.
        </p>
      )}
      {matches.map((invoice, index) => {
        const notes = notesFor(data, invoice)
        return (
          <div className="invoice-block" key={invoice.invoice_number ?? index}>
            <dl className="kv">
              {invoiceRows(invoice).map((row) => (
                <div className="kv-row" key={row.label} style={{ display: 'contents' }}>
                  <dt>{row.label}</dt>
                  <dd className={row.available ? undefined : 'muted'}>{row.value}</dd>
                </div>
              ))}
            </dl>
            {(invoice.warnings?.length > 0 || notes.length > 0) && (
              <ul className="invoice-warnings small">
                {[...(invoice.warnings ?? []), ...notes].map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
            )}
          </div>
        )
      })}
    </section>
  )
}
