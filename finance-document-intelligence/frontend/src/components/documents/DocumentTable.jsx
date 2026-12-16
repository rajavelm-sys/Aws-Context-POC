import { Eye, Trash2 } from 'lucide-react'
import { categoryNameOf } from '../../lib/documents.js'
import { DASH, formatBytes, formatDateTime } from '../../lib/format.js'

/**
 * Table of documents, shared by the Overview (recent documents) and the Documents screen.
 * `onOpen(doc)` runs when the name is chosen; `onView(doc)` adds a "View PDF" button per row.
 *
 * On narrow screens every row turns into a small card (see .table-stack in index.css), which is why
 * each cell carries a data-label. On the Documents screen, the columns that the details panel shows
 * again are hidden while the panel is open (see documents.css).
 */
export default function DocumentTable({ documents, selectedId, onOpen, onView, onDelete, deleteEnabled = false, label = 'Documents' }) {
  return (
    <div className="table-wrap">
      <table className="table table-stack">
        <caption className="sr-only">{label}</caption>
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col" className="col-type">
              Type
            </th>
            <th scope="col" className="col-category">
              Category
            </th>
            <th scope="col" className="col-modified">
              Last modified
            </th>
            <th scope="col" className="col-size num">
              Size
            </th>
            {onView && (
              <th scope="col" className="col-action">
                <span className="sr-only">Actions</span>
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {documents.map((doc) => {
            const selected = doc.document_id === selectedId
            return (
              <tr key={doc.document_id} className={selected ? 'is-selected' : undefined}>
                <td className="cell-name">
                  <button type="button" className="link-button" onClick={() => onOpen(doc)} aria-current={selected ? 'true' : undefined}>
                    {doc.name}
                  </button>
                </td>
                <td className="col-type" data-label="Type">
                  <span className="badge badge-muted">{doc.file_type ? doc.file_type.toUpperCase() : DASH}</span>
                </td>
                <td className="col-category" data-label="Category">
                  {categoryNameOf(doc)}
                </td>
                <td className="col-modified" data-label="Last modified">
                  {formatDateTime(doc.last_modified)}
                </td>
                <td className="col-size num" data-label="Size">
                  {formatBytes(doc.size_bytes)}
                </td>
                {onView && (
                  <td className="col-action cell-action num">
                    <button type="button" className="btn btn-sm" onClick={() => onView(doc)} aria-label={`View PDF: ${doc.name}`} title="View PDF">
                      <Eye size={15} aria-hidden="true" /> <span className="btn-label">View PDF</span>
                    </button>
                    {onDelete && (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger-outline"
                        onClick={() => onDelete(doc)}
                        disabled={!deleteEnabled}
                        aria-label={`Delete document: ${doc.name}`}
                        title={deleteEnabled ? 'Delete this document permanently' : 'Deleting documents is switched off (DOCUMENT_DELETION_ENABLED)'}
                      >
                        <Trash2 size={15} aria-hidden="true" /> <span className="btn-label">Delete</span>
                      </button>
                    )}
                  </td>
                )}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
