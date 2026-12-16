import { prettyLabel } from './format.js'

/** The name of a document's category: the one the backend sends ("Supplier Contract"), else one made from the folder name. */
export const categoryNameOf = (document) => (typeof document?.category_label === 'string' && document.category_label ? document.category_label : prettyLabel(document?.category))

/**
 * Client-side filtering of the document list. The backend returns every PDF in one response
 * (up to 5000), so searching and filtering need no extra request.
 */
export function filterDocuments(documents, { search = '', category = '' } = {}) {
  const needle = search.trim().toLowerCase()
  return documents.filter((document) => {
    if (category && document.category !== category) return false
    if (!needle) return true
    return [document.name, document.category, categoryNameOf(document), document.file_type].some(
      (value) => value && String(value).toLowerCase().includes(needle),
    )
  })
}

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

/** Group by category, then by name, with numbers in natural order (INV-2 before INV-10). */
export function sortDocuments(documents) {
  return [...documents].sort(
    (a, b) =>
      collator.compare(categoryNameOf(a), categoryNameOf(b)) ||
      collator.compare(a.name ?? '', b.name ?? '') ||
      collator.compare(String(a.document_id), String(b.document_id)),
  )
}

/** Categories that actually occur in the data, with counts. Nothing is hard-coded. */
export function categoriesOf(documents) {
  const counts = new Map()
  const labels = new Map()
  for (const document of documents) {
    counts.set(document.category, (counts.get(document.category) || 0) + 1)
    if (!labels.has(document.category)) labels.set(document.category, categoryNameOf(document))
  }
  return [...counts.entries()]
    .map(([value, count]) => ({ value, label: labels.get(value), count }))
    .sort((a, b) => a.label.localeCompare(b.label))
}
