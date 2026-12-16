// Reads newline-delimited JSON that arrives in arbitrary pieces. Pure, so it can be unit tested.

/**
 * `push(text)` takes the next piece of the body; every complete line is parsed and passed to `onObject`.
 * `end(text)` takes the last piece and handles a final line that has no newline. A line that is not JSON throws.
 */
export function createNdjsonParser(onObject) {
  let buffer = ''
  const flush = (line) => {
    const trimmed = line.trim()
    if (trimmed) onObject?.(JSON.parse(trimmed))
  }
  return {
    push(text) {
      buffer += text
      let newline = buffer.indexOf('\n')
      while (newline !== -1) {
        flush(buffer.slice(0, newline))
        buffer = buffer.slice(newline + 1)
        newline = buffer.indexOf('\n')
      }
    },
    end(text = '') {
      buffer += text
      flush(buffer)
      buffer = ''
    },
  }
}
