import assert from 'node:assert/strict'
import { test } from 'node:test'
import { categoriesOf, categoryNameOf, filterDocuments, sortDocuments } from '../src/lib/documents.js'
import { canSubmit, categoryChoices, initialUpload, isOfferedCategory, uploadReducer } from '../src/lib/upload.js'

// The answer of GET /api/documents/upload/options when the bucket holds no document (the situation that left the dropdown empty).
const EMPTY_BUCKET = {
  categories: ['invoices', 'contracts', 'payment_reports', 'payment_policies'],
  category_options: [
    { id: 'invoices', label: 'Invoice', has_documents: false, predefined: true },
    { id: 'contracts', label: 'Supplier Contract', has_documents: false, predefined: true },
    { id: 'payment_reports', label: 'Payment Report', has_documents: false, predefined: true },
    { id: 'payment_policies', label: 'Payment Policy', has_documents: false, predefined: true },
  ],
  max_bytes: 10485760,
}

test('an empty bucket still offers the four finance categories, in the backend order', () => {
  const choices = categoryChoices(EMPTY_BUCKET)
  assert.deepEqual(choices.map((c) => c.label), ['Invoice', 'Supplier Contract', 'Payment Report', 'Payment Policy'])
  assert.deepEqual(choices.map((c) => c.value), ['invoices', 'contracts', 'payment_reports', 'payment_policies'])
})

test('Other and Purchase Order are not offered', () => {
  const choices = categoryChoices(EMPTY_BUCKET)
  assert.equal(choices.some((c) => /other|purchase/i.test(c.value) || /other|purchase/i.test(c.label)), false)
  assert.equal(isOfferedCategory(choices, 'other'), false)
  assert.equal(isOfferedCategory(choices, 'purchase_orders'), false)
})

test('the value of a choice is the folder id, never the label', () => {
  for (const choice of categoryChoices(EMPTY_BUCKET)) assert.notEqual(choice.value, choice.label)
})

test('an option without an id, a repeated id or a non-object is skipped, so a category is never listed twice', () => {
  const choices = categoryChoices({
    category_options: [{ id: 'invoices', label: 'Invoice' }, { id: 'invoices', label: 'Invoice again' }, { label: 'No id' }, null, 'x', { id: '' }, { id: 'other', label: 'Other' }],
  })
  assert.deepEqual(choices.map((c) => c.value), ['invoices', 'other'])
})

test('an option without a label gets one made from its folder name', () => {
  assert.equal(categoryChoices({ category_options: [{ id: 'payment_reports' }] })[0].label, 'Payment Report')
})

test('an older answer with only folder names still produces choices', () => {
  const choices = categoryChoices({ categories: ['contracts', 'invoices'] })
  assert.deepEqual(choices.map((c) => c.value), ['contracts', 'invoices'])
})

test('no answer, or an answer without categories, gives no choices (the panel then says so)', () => {
  assert.deepEqual(categoryChoices(undefined), [])
  assert.deepEqual(categoryChoices({}), [])
  assert.deepEqual(categoryChoices({ category_options: [] }), [])
})

test('isOfferedCategory only accepts an offered id', () => {
  const choices = categoryChoices(EMPTY_BUCKET)
  assert.equal(isOfferedCategory(choices, 'invoices'), true)
  assert.equal(isOfferedCategory(choices, 'Invoice'), false)
  assert.equal(isOfferedCategory(choices, ''), false)
  assert.equal(isOfferedCategory(choices, 'receipts'), false)
  assert.equal(isOfferedCategory([], 'invoices'), false)
})

const PDF = { name: 'INV-004.pdf', size: 1000, type: 'application/pdf' }

test('Upload and ingest becomes available only after a PDF AND an offered category are chosen', () => {
  const choices = categoryChoices(EMPTY_BUCKET)
  let state = initialUpload
  assert.equal(canSubmit(state, choices), false)
  state = uploadReducer(state, { type: 'choose', file: PDF, problems: [] })
  assert.equal(state.phase, 'ready')
  assert.equal(canSubmit(state, choices), false, 'a PDF without a category')
  state = uploadReducer(state, { type: 'category', category: 'payment_reports' })
  assert.equal(canSubmit(state, choices), true, 'a PDF with an offered category')
  state = uploadReducer(state, { type: 'category', category: 'not-offered' })
  assert.equal(canSubmit(state, choices), false, 'a category that is not offered')
})

test('a category with no PDF chosen does not enable the button, and neither does a refused file', () => {
  const choices = categoryChoices(EMPTY_BUCKET)
  let state = uploadReducer(initialUpload, { type: 'category', category: 'invoices' })
  assert.equal(canSubmit(state, choices), false)
  state = uploadReducer(state, { type: 'choose', file: PDF, problems: ['Only PDF files (.pdf) can be uploaded.'] })
  assert.equal(canSubmit(state, choices), false)
})

test('with no choices at all nothing can be submitted, even with a file and a typed category', () => {
  let state = uploadReducer(initialUpload, { type: 'choose', file: PDF, problems: [] })
  state = uploadReducer(state, { type: 'category', category: 'invoices' })
  assert.equal(canSubmit(state, []), false)
})

test('the category survives choosing another file, so a second upload does not ask again', () => {
  let state = uploadReducer(initialUpload, { type: 'category', category: 'contracts' })
  state = uploadReducer(state, { type: 'choose', file: PDF, problems: [] })
  assert.equal(state.category, 'contracts')
})

// ---------------------------------------------------------------- the document list and its filter
const doc = (category, name, label) => ({ document_id: name, name, category, ...(label ? { category_label: label } : {}) })

test('a document shows the category name the backend sends, and falls back to the folder name', () => {
  assert.equal(categoryNameOf(doc('contracts', 'a.pdf', 'Supplier Contract')), 'Supplier Contract')
  assert.equal(categoryNameOf(doc('payment_reports', 'b.pdf', 'Payment Report')), 'Payment Report')
  assert.equal(categoryNameOf(doc('payment_reports', 'b.pdf')), 'Payment Reports')
})

test('the category filter lists the categories that occur, with the backend names and counts', () => {
  const documents = [doc('contracts', 'a.pdf', 'Supplier Contract'), doc('contracts', 'b.pdf', 'Supplier Contract'), doc('invoices', 'c.pdf', 'Invoice')]
  assert.deepEqual(categoriesOf(documents), [
    { value: 'invoices', label: 'Invoice', count: 1 },
    { value: 'contracts', label: 'Supplier Contract', count: 2 },
  ])
})

test('after an upload the filter gains the new category (the list is read again)', () => {
  const before = [doc('invoices', 'a.pdf', 'Invoice')]
  const after = [...before, doc('payment_policies', 'pol.pdf', 'Payment Policy')]
  assert.deepEqual(categoriesOf(before).map((c) => c.value), ['invoices'])
  assert.deepEqual(categoriesOf(after).map((c) => c.value).sort(), ['invoices', 'payment_policies'])
  assert.equal(filterDocuments(after, { category: 'payment_policies' }).length, 1)
})

test('search finds a document by its category name, and the sort groups by that name', () => {
  const documents = [doc('contracts', 'z.pdf', 'Supplier Contract'), doc('invoices', 'a.pdf', 'Invoice')]
  assert.equal(filterDocuments(documents, { search: 'supplier contract' }).length, 1)
  assert.deepEqual(sortDocuments(documents).map((d) => d.name), ['a.pdf', 'z.pdf']) // Invoice before Supplier Contract
})
