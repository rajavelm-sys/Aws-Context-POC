import { prettyLabel } from './format.js'

/**
 * Client-side filtering of the document list. The backend returns every PDF in one response
 * (up to 5000), so searching and filtering need no extra request.
 */
export function filterDocuments(documents, { search = '', category = '' } = {}) {
  const needle = search.trim().toLowerCase()
  return documents.filter((document) => {
    if (category && document.category !== category) return false
    if (!needle) return true
    return [document.name, document.category, prettyLabel(document.category), document.file_type].some(
      (value) => value && String(value).toLowerCase().includes(needle),
    )
  })
}

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

/** Group by category, then by name, with numbers in natural order (INV-2 before INV-10). */
export function sortDocuments(documents) {
  return [...documents].sort(
    (a, b) =>
      collator.compare(prettyLabel(a.category), prettyLabel(b.category)) ||
      collator.compare(a.name ?? '', b.name ?? '') ||
      collator.compare(String(a.document_id), String(b.document_id)),
  )
}

/** Categories that actually occur in the data, with counts. Nothing is hard-coded. */
export function categoriesOf(documents) {
  const counts = new Map()
  for (const document of documents) {
    counts.set(document.category, (counts.get(document.category) || 0) + 1)
  }
  return [...counts.entries()]
    .map(([value, count]) => ({ value, label: prettyLabel(value), count }))
    .sort((a, b) => a.label.localeCompare(b.label))
}
