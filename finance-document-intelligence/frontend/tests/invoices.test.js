import assert from 'node:assert/strict'
import { test } from 'node:test'
import { INVOICE_FIELDS, NOT_AVAILABLE, fieldValue, invoiceRows, invoicesForDocument, notesFor } from '../src/lib/invoices.js'

// Fictional invoices in the shape of GET /api/invoices. The application itself never contains such data.
const full = {
  invoice_number: 'INV-T1', supplier: 'Test Supplier Ltd', invoice_date: '01 Jan 2030', due_date: '31 Jan 2030', purchase_order_number: 'PO-T1',
  amount: 1000, currency: 'USD', amount_paid: 0, outstanding_amount: 1000, payment_status: 'Unpaid',
  sources: [{ document_id: 'doc-1' }], missing_fields: [], warnings: [],
}
const sparse = { invoice_number: 'INV-T2', supplier: null, invoice_date: '', due_date: '  ', purchase_order_number: null, amount: null, currency: null, amount_paid: undefined, outstanding_amount: Number.NaN, payment_status: null, sources: [{ document_id: 'doc-2' }], warnings: ['Amounts are inconsistent.'] }
const list = { invoices: [full, sparse], notes: ['INV-T2: could not extract payment_status.', 'A note about something else.'] }

test('the nine fields asked for are shown, in order', () => {
  assert.deepEqual(INVOICE_FIELDS.map((f) => f.label), ['Invoice number', 'Supplier', 'Invoice date', 'Due date', 'Purchase order', 'Total amount', 'Paid amount', 'Outstanding amount', 'Payment status'])
})

test('an invoice is found by the document it was read from', () => {
  assert.deepEqual(invoicesForDocument(list, 'doc-1').map((i) => i.invoice_number), ['INV-T1'])
  assert.deepEqual(invoicesForDocument(list, 'doc-9'), [])
  assert.deepEqual(invoicesForDocument(undefined, 'doc-1'), [])
  assert.deepEqual(invoicesForDocument({ invoices: [{ sources: null }, null] }, 'doc-1'), [])
})

test('text is shown as written and amounts with their currency', () => {
  const rows = invoiceRows(full)
  assert.equal(rows[0].value, 'INV-T1')
  assert.equal(rows[2].value, '01 Jan 2030')
  assert.match(rows[5].value, /1,000\.00/)
  assert.ok(rows.every((r) => r.available))
})

test('0 is a real amount and is not "Not available"', () => {
  const paid = fieldValue(full, INVOICE_FIELDS.find((f) => f.key === 'amount_paid'))
  assert.equal(paid.available, true)
  assert.match(paid.value, /0\.00/)
})

test('every missing, empty or non-numeric value is "Not available", never a guess', () => {
  const rows = invoiceRows(sparse)
  assert.equal(rows[0].value, 'INV-T2')
  for (const row of rows.slice(1)) {
    assert.equal(row.value, NOT_AVAILABLE, row.label)
    assert.equal(row.available, false)
  }
})

test('an amount without a currency is shown as a plain number, not with a made-up currency', () => {
  const value = fieldValue({ amount: 12.5, currency: null }, INVOICE_FIELDS.find((f) => f.key === 'amount'))
  assert.equal(value.value, '12.5')
})

test('only the backend notes that name the invoice are attached to it', () => {
  assert.deepEqual(notesFor(list, sparse), ['INV-T2: could not extract payment_status.'])
  assert.deepEqual(notesFor(list, full), [])
  assert.deepEqual(notesFor(list, { invoice_number: null }), [])
})
