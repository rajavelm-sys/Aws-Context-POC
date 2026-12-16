// Logic of the upload panel, kept free of React and the browser so it can be unit tested.
//
// The backend decides what is accepted (POST /api/documents/upload). The checks here only spare the person a round trip
// for a file that is obviously wrong; the backend repeats every one of them and adds the ones that need the file's
// content (scripts, embedded files, a complete PDF) and the list of documents (duplicates).
import { errorHint, errorTitle } from '../api/errors.js'
import { formatBytes, prettyLabel } from './format.js'

export const MAX_FILENAME_LENGTH = 255
export const PDF_SIGNATURE = '%PDF-'

// The label of a document folder is made from its own name ("daily_reports" -> "Daily Report"): the folders always
// come from the backend (GET /api/documents/upload/options) and no folder name is written into the frontend.
const singular = (word) => (/ies$/i.test(word) ? word.slice(0, -3) + 'y' : /[^s]s$/i.test(word) ? word.slice(0, -1) : word)

export function categoryLabel(folder) {
  const words = prettyLabel(folder).split(' ')
  words[words.length - 1] = singular(words[words.length - 1])
  return words.join(' ')
}

/**
 * The choices for the category select, in the order the backend gives them. The backend sends `category_options`
 * ({ id, label, has_documents }); the value sent with the upload is the `id` (the S3 folder), never the label. An answer that only has
 * the older `categories` list (folder names) still works, with labels made from the folder names.
 */
export function categoryChoices(options) {
  if (Array.isArray(options?.category_options)) {
    const seen = new Set()
    const choices = []
    for (const option of options.category_options) {
      if (!option || typeof option.id !== 'string' || !option.id || seen.has(option.id)) continue
      seen.add(option.id)
      choices.push({ value: option.id, label: typeof option.label === 'string' && option.label ? option.label : categoryLabel(option.id), hasDocuments: option.has_documents === true })
    }
    return choices
  }
  const folders = Array.isArray(options?.categories) ? options.categories.filter((c) => typeof c === 'string' && c) : []
  return folders.map((value) => ({ value, label: categoryLabel(value), hasDocuments: true })).sort((a, b) => a.label.localeCompare(b.label))
}

/** True when the chosen value is one of the offered categories. A value that is not offered can never be submitted. */
export const isOfferedCategory = (choices, value) => Boolean(value) && choices.some((choice) => choice.value === value)

/** Problems that can be seen without reading the file. An empty list means "nothing wrong so far". */
export function checkFile(file, options) {
  if (!file) return ['Choose a PDF file.']
  const problems = []
  const name = typeof file.name === 'string' ? file.name : ''
  if (!name.toLowerCase().endsWith('.pdf')) problems.push('Only PDF files (.pdf) can be uploaded.')
  if (name.length > MAX_FILENAME_LENGTH) problems.push(`The file name is longer than ${MAX_FILENAME_LENGTH} characters.`)
  const type = typeof file.type === 'string' ? file.type.toLowerCase() : ''
  if (type && type !== 'application/pdf') problems.push('The browser reports this file as something other than a PDF.')
  if (!Number.isFinite(file.size) || file.size <= 0) problems.push('The file is empty.')
  const max = options?.max_bytes
  if (Number.isFinite(max) && Number.isFinite(file.size) && file.size > max) {
    problems.push(`The file is ${formatBytes(file.size)}; the limit is ${formatBytes(max)}.`)
  }
  return problems
}

/** Whether the first bytes are the PDF signature. A file that is not readable counts as "no". */
export async function hasPdfSignature(file) {
  try {
    return (await file.slice(0, PDF_SIGNATURE.length).text()) === PDF_SIGNATURE
  } catch {
    return false
  }
}

/** Every problem with a chosen file, including the one that needs to read it. */
export async function validateFile(file, options) {
  const problems = checkFile(file, options)
  if (problems.length === 0 && !(await hasPdfSignature(file))) problems.push('The file does not start like a PDF, so it was not accepted.')
  return problems
}

// ------------------------------------------------------------------ state of the panel
export const initialUpload = {
  phase: 'idle', // idle | ready | uploading | ingesting | done | failed
  file: null,
  problems: [],
  category: '',
  progress: null, // 0..1 while uploading; null when the size is not known
  document: null, // the stored document, once S3 confirmed it
  ingestion: null, // the answer of the ingest call
  failure: null, // { step: 'upload' | 'ingest', error }
}

export function uploadReducer(state, action) {
  switch (action.type) {
    case 'choose':
      return { ...initialUpload, category: state.category, file: action.file, problems: action.problems, phase: action.problems.length ? 'idle' : 'ready' }
    case 'category':
      return { ...state, category: action.category }
    case 'start':
      return { ...state, phase: 'uploading', progress: 0, failure: null }
    case 'progress':
      return state.phase === 'uploading' ? { ...state, progress: action.fraction } : state
    case 'uploaded':
      return { ...state, phase: 'ingesting', progress: 1, document: action.document }
    case 'ingesting':
      return { ...state, phase: 'ingesting', failure: null }
    case 'done':
      return { ...state, phase: 'done', ingestion: action.ingestion }
    case 'failed':
      return { ...state, phase: 'failed', failure: { step: action.step, error: action.error } }
    case 'reset':
      return { ...initialUpload, category: state.category }
    default:
      return state
  }
}

// A file can be sent when it was chosen and checked, and again after an UPLOAD failed (the same file, for example after a
// network error). After the ingestion failed the file is already stored, so it is not sent a second time: the person starts
// the ingestion again instead.
export const canSubmit = (state, choices) =>
  (state.phase === 'ready' || (state.phase === 'failed' && state.failure?.step === 'upload')) &&
  Boolean(state.file) &&
  (choices === undefined ? Boolean(state.category) : isOfferedCategory(choices, state.category)) &&
  state.problems.length === 0

/** Fraction of the upload that has been sent, or null when the browser does not know the total. */
export const progressFraction = (event) => (event && Number.isFinite(event.total) && event.total > 0 ? Math.min(event.loaded / event.total, 1) : null)

// ------------------------------------------------------------------ what to tell the person
/**
 * { title, message, hint, existingDocumentId, canRetryIngestion } for a failed step.
 * `error` is what normalizeError produced: { status, code, message, details }.
 */
export function describeFailure(step, error) {
  const details = error?.details ?? {}
  if (step === 'ingest') {
    const busy = details.reason === 'ingestion_busy'
    return {
      title: 'The document is stored, but ingestion did not start',
      message: error?.message ?? 'The ingestion could not be started.',
      hint: busy
        ? 'Another ingestion job is running and it started before this upload, so it will not include this document. Start ingestion again when it has finished.'
        : 'The file is safe in S3. Start ingestion again, or try later.',
      existingDocumentId: null,
      canRetryIngestion: true,
    }
  }
  if (error?.code === 'conflict' && details.reason === 'name_exists') {
    return { title: 'A document with this name already exists', message: error.message, hint: 'Rename the file and upload it again. The existing document was not changed.', existingDocumentId: null, canRetryIngestion: false }
  }
  if (error?.code === 'conflict' && details.reason === 'same_content') {
    const existing = typeof details.existing_document_id === 'string' ? details.existing_document_id : null
    return { title: 'This file is already stored', message: error.message, hint: 'The same content cannot be uploaded twice. Nothing was uploaded.', existingDocumentId: existing, canRetryIngestion: false }
  }
  const titles = {
    payload_too_large: 'The file is too large',
    unsupported_media_type: 'This file is not accepted as a PDF',
    validation_error: 'The file was refused',
  }
  return {
    title: titles[error?.code] ?? errorTitle(error),
    message: error?.message ?? 'The upload failed.',
    hint: errorHint(error),
    existingDocumentId: null,
    canRetryIngestion: false,
  }
}
