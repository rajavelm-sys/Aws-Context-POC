import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  MAX_FILENAME_LENGTH,
  canSubmit,
  categoryChoices,
  categoryLabel,
  checkFile,
  describeFailure,
  hasPdfSignature,
  initialUpload,
  progressFraction,
  uploadReducer,
  validateFile,
} from '../src/lib/upload.js'

// Test-only files and options: the application itself never contains such data.
const OPTIONS = { categories: ['folder_b', 'folder_a'], accepted_extensions: ['.pdf'], accepted_content_types: ['application/pdf'], max_bytes: 1000 }
const pdf = (name = 'a.pdf', body = '%PDF-1.4 test', type = 'application/pdf') => new File([body], name, { type })

test('a good PDF has no problems', async () => {
  assert.deepEqual(checkFile(pdf(), OPTIONS), [])
  assert.deepEqual(await validateFile(pdf(), OPTIONS), [])
})

test('only .pdf names are accepted, in any case', () => {
  assert.equal(checkFile(pdf('A.PDF'), OPTIONS).length, 0)
  assert.match(checkFile(pdf('a.txt', '%PDF-1.4', ''), OPTIONS)[0], /Only PDF files/)
  assert.match(checkFile(pdf('a.pdf.exe', '%PDF-1.4', ''), OPTIONS)[0], /Only PDF files/)
  assert.match(checkFile(pdf('noextension', '%PDF-1.4', ''), OPTIONS)[0], /Only PDF files/)
})

test('a browser type other than PDF is refused, an unknown type is left to the other checks', () => {
  assert.ok(checkFile(pdf('a.pdf', '%PDF-1.4', 'text/plain'), OPTIONS).some((p) => /other than a PDF/.test(p)))
  assert.deepEqual(checkFile(pdf('a.pdf', '%PDF-1.4', ''), OPTIONS), [])
})

test('an empty file and a file over the size the BACKEND reports are refused', () => {
  assert.ok(checkFile(pdf('a.pdf', ''), OPTIONS).some((p) => /empty/.test(p)))
  const big = pdf('a.pdf', '%PDF-' + 'x'.repeat(2000))
  const problems = checkFile(big, OPTIONS)
  assert.ok(problems.some((p) => /limit is/.test(p)), problems.join('|'))
  assert.deepEqual(checkFile(big, { ...OPTIONS, max_bytes: 100000 }), [])
})

test('without options from the backend no size limit is invented', () => {
  assert.deepEqual(checkFile(pdf('a.pdf', '%PDF-' + 'x'.repeat(5000)), undefined), [])
  assert.deepEqual(checkFile(pdf('a.pdf', '%PDF-' + 'x'.repeat(5000)), { max_bytes: null }), [])
})

test('a name longer than the limit is refused', () => {
  assert.ok(checkFile(pdf('x'.repeat(MAX_FILENAME_LENGTH) + '.pdf'), OPTIONS).some((p) => /longer than/.test(p)))
})

test('the PDF signature is read from the first bytes', async () => {
  assert.equal(await hasPdfSignature(pdf()), true)
  assert.equal(await hasPdfSignature(pdf('a.pdf', 'hello %PDF-1.4')), false)
  assert.equal(await hasPdfSignature(pdf('a.pdf', '')), false)
  assert.ok((await validateFile(pdf('fake.pdf', 'MZ not a pdf'), OPTIONS)).some((p) => /does not start like a PDF/.test(p)))
  assert.equal(await hasPdfSignature({ slice: () => ({ text: () => Promise.reject(new Error('unreadable')) }) }), false)
})

test('no file is a problem of its own', () => {
  assert.deepEqual(checkFile(null, OPTIONS), ['Choose a PDF file.'])
})

test('the category choices are exactly the folders the backend returned, labelled and sorted', () => {
  assert.deepEqual(categoryChoices(OPTIONS).map((c) => c.value).sort(), ['folder_a', 'folder_b'])
  assert.deepEqual(categoryChoices({ categories: [] }), [])
  assert.deepEqual(categoryChoices(undefined), [])
  assert.deepEqual(categoryChoices({ categories: ['x', '', 5, null] }).map((c) => c.value), ['x'])
})

test('a folder is labelled from its own name, with the last word made singular', () => {
  assert.equal(categoryLabel('invoices'), 'Invoice')
  assert.equal(categoryLabel('contracts'), 'Contract')
  assert.equal(categoryLabel('payment_reports'), 'Payment Report')
  assert.equal(categoryLabel('payment_policies'), 'Payment Policy')
  assert.equal(categoryLabel('misc'), 'Misc')
  assert.equal(categoryLabel('glass'), 'Glass') // a word ending in ss stays as it is
})

test('the panel moves idle, ready, uploading, ingesting, done', () => {
  let s = uploadReducer(initialUpload, { type: 'choose', file: pdf(), problems: [] })
  assert.equal(s.phase, 'ready')
  assert.equal(canSubmit(s), false) // a category is still needed
  s = uploadReducer(s, { type: 'category', category: 'folder_a' })
  assert.equal(canSubmit(s), true)
  s = uploadReducer(s, { type: 'start' })
  assert.equal(s.phase, 'uploading')
  assert.equal(canSubmit(s), false)
  s = uploadReducer(s, { type: 'progress', fraction: 0.4 })
  assert.equal(s.progress, 0.4)
  s = uploadReducer(s, { type: 'uploaded', document: { document_id: 'id1' } })
  assert.equal(s.phase, 'ingesting')
  assert.equal(s.document.document_id, 'id1')
  s = uploadReducer(s, { type: 'done', ingestion: { status: 'INGESTION_IN_PROGRESS' } })
  assert.equal(s.phase, 'done')
})

test('a file with problems stays idle and cannot be submitted', () => {
  const s = uploadReducer({ ...initialUpload, category: 'folder_a' }, { type: 'choose', file: pdf(), problems: ['bad'] })
  assert.equal(s.phase, 'idle')
  assert.equal(canSubmit(s), false)
})

test('progress is ignored when nothing is being uploaded, and a failure keeps the stored document', () => {
  assert.equal(uploadReducer(initialUpload, { type: 'progress', fraction: 0.5 }), initialUpload)
  let s = { ...initialUpload, phase: 'ingesting', document: { document_id: 'id1' } }
  s = uploadReducer(s, { type: 'failed', step: 'ingest', error: { code: 'conflict' } })
  assert.equal(s.phase, 'failed')
  assert.equal(s.document.document_id, 'id1')
  assert.equal(s.failure.step, 'ingest')
})

test('choosing another file keeps the category and clears the earlier result', () => {
  let s = { ...initialUpload, category: 'folder_a', phase: 'failed', failure: { step: 'upload', error: {} } }
  s = uploadReducer(s, { type: 'choose', file: pdf('b.pdf'), problems: [] })
  assert.equal(s.category, 'folder_a')
  assert.equal(s.failure, null)
  assert.equal(s.phase, 'ready')
  assert.equal(uploadReducer(s, { type: 'reset' }).file, null)
})

test('progress is a fraction only when the browser knows the total', () => {
  assert.equal(progressFraction({ loaded: 50, total: 200 }), 0.25)
  assert.equal(progressFraction({ loaded: 300, total: 200 }), 1)
  assert.equal(progressFraction({ loaded: 5 }), null)
  assert.equal(progressFraction({ loaded: 5, total: 0 }), null)
  assert.equal(progressFraction(undefined), null)
})

test('a duplicate name and a duplicate content are explained differently', () => {
  const name = describeFailure('upload', { code: 'conflict', message: 'A document with this name already exists.', details: { reason: 'name_exists' } })
  assert.match(name.title, /name already exists/)
  assert.match(name.hint, /Rename/)
  assert.equal(name.existingDocumentId, null)
  const same = describeFailure('upload', { code: 'conflict', message: "This file is already stored as 'x.pdf'.", details: { reason: 'same_content', existing_document_id: 'abc123' } })
  assert.match(same.title, /already stored/)
  assert.equal(same.existingDocumentId, 'abc123')
  assert.equal(describeFailure('upload', { code: 'conflict', details: { reason: 'same_content', existing_document_id: 5 } }).existingDocumentId, null)
})

test('the backend message is what is shown for a refused file', () => {
  const refused = describeFailure('upload', { code: 'validation_error', message: 'The PDF contains JavaScript.', details: {} })
  assert.equal(refused.title, 'The file was refused')
  assert.equal(refused.message, 'The PDF contains JavaScript.')
  assert.equal(describeFailure('upload', { code: 'payload_too_large', message: 'Too big.', details: {} }).title, 'The file is too large')
  assert.equal(describeFailure('upload', { code: 'unsupported_media_type', message: 'No.', details: {} }).title, 'This file is not accepted as a PDF')
})

test('limits and network failures reuse the shared titles and the wait the backend gives', () => {
  const limited = describeFailure('upload', { code: 'rate_limited', message: 'Too many uploads.', details: { retry_after_seconds: 12 } })
  assert.equal(limited.title, 'Too many requests')
  assert.equal(limited.hint, 'Wait about 12 seconds, then try again.')
  assert.equal(describeFailure('upload', { code: 'upload_busy', message: 'Busy.', details: {} }).title, 'Another upload is in progress')
  assert.equal(describeFailure('upload', { code: 'network_error', message: 'Cannot reach the backend.', details: {} }).title, 'Cannot reach the backend')
})

test('a failed ingestion says the file is stored and can be retried; a busy job gets its own hint', () => {
  const busy = describeFailure('ingest', { code: 'conflict', message: 'Another job is running.', details: { reason: 'ingestion_busy', retry_after_seconds: 30 } })
  assert.match(busy.title, /stored, but ingestion did not start/)
  assert.match(busy.hint, /Another ingestion job is running/)
  assert.equal(busy.canRetryIngestion, true)
  const other = describeFailure('ingest', { code: 'aws_throttled', message: 'AWS throttled.', details: {} })
  assert.match(other.hint, /safe in S3/)
  assert.equal(other.canRetryIngestion, true)
  assert.equal(describeFailure('upload', { code: 'conflict', details: {} }).canRetryIngestion, false)
})

test('after a failed upload the same file can be sent again, after a failed ingestion it cannot (it is already stored)', () => {
  const ready = { ...initialUpload, phase: 'ready', file: pdf(), category: 'folder_a' }
  assert.equal(canSubmit(ready), true)
  assert.equal(canSubmit({ ...ready, phase: 'failed', failure: { step: 'upload', error: {} } }), true)
  assert.equal(canSubmit({ ...ready, phase: 'failed', failure: { step: 'ingest', error: {} } }), false)
  assert.equal(canSubmit({ ...ready, phase: 'uploading' }), false)
  assert.equal(canSubmit({ ...ready, phase: 'ingesting' }), false)
  assert.equal(canSubmit({ ...ready, phase: 'done' }), false)
  assert.equal(canSubmit({ ...ready, file: null }), false)
  assert.equal(canSubmit({ ...ready, category: '' }), false)
})
