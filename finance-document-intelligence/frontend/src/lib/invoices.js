// The invoice fields of one document, as GET /api/invoices extracted them. Display only: nothing is computed, filled in or
// guessed here. A field the backend could not extract stays empty and is shown as "Not available".
import { formatCurrency, formatNumber } from './format.js'

export const NOT_AVAILABLE = 'Not available'

// The nine fields shown, in the order a finance reader expects them.
export const INVOICE_FIELDS = [
  { key: 'invoice_number', label: 'Invoice number' },
  { key: 'supplier', label: 'Supplier' },
  { key: 'invoice_date', label: 'Invoice date' },
  { key: 'due_date', label: 'Due date' },
  { key: 'purchase_order_number', label: 'Purchase order' },
  { key: 'amount', label: 'Total amount', money: true },
  { key: 'amount_paid', label: 'Paid amount', money: true },
  { key: 'outstanding_amount', label: 'Outstanding amount', money: true },
  { key: 'payment_status', label: 'Payment status' },
]

/** The invoices whose source is this document (normally one). */
export function invoicesForDocument(list, documentId) {
  const invoices = Array.isArray(list?.invoices) ? list.invoices : []
  return invoices.filter((invoice) => Array.isArray(invoice?.sources) && invoice.sources.some((source) => source?.document_id === documentId))
}

/** One field ready to show: { label, value, available }. 0 is a real amount and is shown as such. */
export function fieldValue(invoice, field) {
  const raw = invoice?.[field.key]
  if (field.money) {
    if (typeof raw !== 'number' || !Number.isFinite(raw)) return { label: field.label, value: NOT_AVAILABLE, available: false }
    const currency = typeof invoice.currency === 'string' && invoice.currency ? invoice.currency : null
    return { label: field.label, value: currency ? formatCurrency(raw, currency) : formatNumber(raw), available: true }
  }
  if (typeof raw !== 'string' || !raw.trim()) return { label: field.label, value: NOT_AVAILABLE, available: false }
  return { label: field.label, value: raw.trim(), available: true }
}

export const invoiceRows = (invoice) => INVOICE_FIELDS.map((field) => fieldValue(invoice, field))

/** The backend's own notes that name this invoice, so a caveat about it is not lost. */
export function notesFor(list, invoice) {
  const notes = Array.isArray(list?.notes) ? list.notes : []
  const number = invoice?.invoice_number
  return typeof number === 'string' && number ? notes.filter((note) => typeof note === 'string' && note.includes(number)) : []
}
