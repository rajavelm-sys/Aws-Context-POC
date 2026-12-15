import assert from 'node:assert/strict'
import { test } from 'node:test'
import { categoriesOf, filterDocuments, sortDocuments } from '../src/lib/documents.js'

// Fictional list: the application itself never contains document data.
const docs = [
  { document_id: '1', name: 'INV-100_invoice.pdf', category: 'invoices', file_type: 'pdf' },
  { document_id: '2', name: 'INV-200_invoice.pdf', category: 'invoices', file_type: 'pdf' },
  { document_id: '3', name: 'POL-1_late_fee_policy.pdf', category: 'payment_policies', file_type: 'pdf' },
  { document_id: '4', name: 'CNT-9_master_agreement.pdf', category: 'contracts', file_type: 'pdf' },
]

const ids = (list) => list.map((d) => d.document_id)

test('no filter returns everything, in the original order', () => {
  assert.deepEqual(ids(filterDocuments(docs)), ['1', '2', '3', '4'])
  assert.deepEqual(ids(filterDocuments(docs, { search: '   ', category: '' })), ['1', '2', '3', '4'])
})

test('search matches the name, ignoring case and surrounding spaces', () => {
  assert.deepEqual(ids(filterDocuments(docs, { search: '  inv-1 ' })), ['1'])
  assert.deepEqual(ids(filterDocuments(docs, { search: 'AGREEMENT' })), ['4'])
})

test('search also matches the readable category', () => {
  assert.deepEqual(ids(filterDocuments(docs, { search: 'payment policies' })), ['3'])
  assert.deepEqual(ids(filterDocuments(docs, { search: 'contracts' })), ['4'])
})

test('category filter is exact, and combines with search', () => {
  assert.deepEqual(ids(filterDocuments(docs, { category: 'invoices' })), ['1', '2'])
  assert.deepEqual(ids(filterDocuments(docs, { category: 'invoices', search: '200' })), ['2'])
  assert.deepEqual(ids(filterDocuments(docs, { category: 'contracts', search: '200' })), [])
})

test('a search with no match returns an empty list', () => {
  assert.deepEqual(filterDocuments(docs, { search: 'zzz' }), [])
})

test('categories come from the data, with counts, sorted by label', () => {
  assert.deepEqual(categoriesOf(docs), [
    { value: 'contracts', label: 'Contracts', count: 1 },
    { value: 'invoices', label: 'Invoices', count: 2 },
    { value: 'payment_policies', label: 'Payment Policies', count: 1 },
  ])
  assert.deepEqual(categoriesOf([]), [])
})

test('documents are grouped by category, then sorted by name with numbers in natural order', () => {
  const list = [
    { document_id: 'a', name: 'INV-10.pdf', category: 'invoices' },
    { document_id: 'b', name: 'INV-2.pdf', category: 'invoices' },
    { document_id: 'c', name: 'CNT-1.pdf', category: 'contracts' },
    { document_id: 'd', name: 'POL-1.pdf', category: 'payment_policies' },
  ]
  assert.deepEqual(sortDocuments(list).map((d) => d.name), ['CNT-1.pdf', 'INV-2.pdf', 'INV-10.pdf', 'POL-1.pdf'])
  assert.deepEqual(list.map((d) => d.document_id), ['a', 'b', 'c', 'd'], 'the input must not be changed')
})

test('sorting tolerates missing names', () => {
  const list = [{ document_id: '2', name: null, category: 'x' }, { document_id: '1', name: 'a', category: 'x' }]
  assert.equal(sortDocuments(list).length, 2)
})

test('a document with missing fields does not break filtering', () => {
  const odd = [{ document_id: '9', name: null, category: 'uncategorized' }]
  assert.deepEqual(filterDocuments(odd, { search: 'unc' }).length, 1)
  assert.deepEqual(filterDocuments(odd, { search: 'xyz' }).length, 0)
})
