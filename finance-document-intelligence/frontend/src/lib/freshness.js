// Remembers that the knowledge graph changed while the Documents screen was watching a document, so the
// Knowledge Graph screen asks the backend for a new read (refresh=true) instead of its 2 minute cache.
// Kept in memory only: a page reload starts empty, and the backend cache then expires on its own.

let graphChanged = false

export const markGraphChanged = () => {
  graphChanged = true
}

export const isGraphChanged = () => graphChanged

export const clearGraphChanged = () => {
  graphChanged = false
}
