/*
 * A small, dependency-free Markdown parser for assistant answers.
 *
 * Why it exists: the answers come from a language model, so the text is untrusted. This parser
 * only ever produces a plain data tree (see the node shapes below). The React component that
 * draws the tree creates elements for known node types and passes text through React, which
 * escapes it. There is no HTML output path at all:
 *   - raw HTML in the answer is shown as literal text;
 *   - links are kept only for http, https and mailto targets;
 *   - images are never loaded, only their alt text is kept.
 *
 * Supported: headings, paragraphs, bold, italic, bold-italic, strikethrough, inline code, fenced
 * code, bullet and numbered lists (nested by indentation), block quotes, horizontal rules,
 * GitHub-style tables, links. A single line break inside a paragraph is kept as a line break.
 * Not supported (shown as plain text): setext headings, indented code blocks, reference links,
 * footnotes, task lists, autolinks.
 *
 * Input size is capped and every scan is bounded or memoised, so hostile input cannot hang
 * the page (see tests/markdown.test.js).
 *
 * Block nodes:  { type: 'paragraph', children } | { type: 'heading', level, children }
 *   | { type: 'code', lang, value } | { type: 'hr' } | { type: 'blockquote', children: Block[] }
 *   | { type: 'list', ordered, start, items: [{ children: Inline[], lists: List[] }] }
 *   | { type: 'table', align: (null|'left'|'center'|'right')[], header: Inline[][], rows: Inline[][][] }
 * Inline nodes: { type: 'text', value } | { type: 'code', value } | { type: 'br' }
 *   | { type: 'strong' | 'em' | 'del', children } | { type: 'link', href, title, children }
 */

export const MAX_MARKDOWN_CHARS = 100_000
// Nesting limits keep the rendered tree shallow, so a hostile answer cannot overflow the stack.
export const MAX_BLOCK_DEPTH = 5 // block quotes inside block quotes
export const MAX_LIST_DEPTH = 6 // lists inside lists
export const MAX_INLINE_DEPTH = 6 // emphasis or links inside emphasis or links
const MAX_LINK_TEXT = 500
const MAX_LINK_TARGET = 2000

// ---------------------------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------------------------
const isBlank = (line) => line.trim() === ''
const isWhitespace = (ch) => ch === ' ' || ch === '\t' || ch === '\n'

function isAsciiPunctuation(ch) {
  const code = ch.charCodeAt(0)
  return (code >= 33 && code <= 47) || (code >= 58 && code <= 64) || (code >= 91 && code <= 96) || (code >= 123 && code <= 126)
}

function isWordChar(ch) {
  return ch !== undefined && /[\p{L}\p{N}]/u.test(ch)
}

function runLength(text, index, char) {
  let end = index
  while (text[end] === char) end += 1
  return end - index
}

function unescapeText(text) {
  let out = ''
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] === '\\' && i + 1 < text.length && isAsciiPunctuation(text[i + 1])) {
      out += text[i + 1]
      i += 1
    } else {
      out += text[i]
    }
  }
  return out
}

/**
 * Return the link target when it is safe to turn into a clickable link, otherwise null.
 * Allowed: http:, https:, mailto:. Whitespace and control characters are refused because
 * browsers ignore some of them inside a scheme ("java\nscript:").
 */
export function safeHref(raw) {
  const href = String(raw ?? '').trim()
  if (href === '') return null
  for (let i = 0; i < href.length; i += 1) {
    const code = href.charCodeAt(i)
    if (code <= 0x20 || code === 0x7f) return null
  }
  return /^(?:https?:\/\/|mailto:)/i.test(href) ? href : null
}

// ---------------------------------------------------------------------------------------------
// Inline parsing
// ---------------------------------------------------------------------------------------------

/** Find every code span in one pass: Map(start index of the opening run -> index after the closing run). */
function findCodeSpans(src) {
  const runs = []
  for (let i = 0; i < src.length; ) {
    if (src[i] === '\\') {
      i += 2
    } else if (src[i] === '`') {
      const length = runLength(src, i, '`')
      runs.push([i, length])
      i += length
    } else {
      i += 1
    }
  }
  const byLength = new Map()
  runs.forEach(([, length], index) => {
    if (!byLength.has(length)) byLength.set(length, [])
    byLength.get(length).push(index)
  })
  const pointer = new Map()
  const spans = new Map()
  let lastEnd = 0
  for (let a = 0; a < runs.length; a += 1) {
    const [start, length] = runs[a]
    if (start < lastEnd) continue // inside a span that is already closed
    const candidates = byLength.get(length)
    let p = pointer.get(length) ?? 0
    while (p < candidates.length && candidates[p] <= a) p += 1
    pointer.set(length, p)
    if (p < candidates.length) {
      const closing = runs[candidates[p]]
      spans.set(start, closing[0] + length)
      lastEnd = closing[0] + length
      pointer.set(length, p + 1)
    }
  }
  return spans
}

function normalizeCode(text) {
  const value = text.replace(/\n/g, ' ')
  return value.length > 2 && value.startsWith(' ') && value.endsWith(' ') && value.trim() !== '' ? value.slice(1, -1) : value
}

function canOpenEmphasis(src, index, run, marker) {
  const after = src[index + run]
  if (after === undefined || isWhitespace(after)) return false
  return !(marker === '_' && isWordChar(src[index - 1]))
}

function canCloseEmphasis(src, index, run, marker) {
  const before = src[index - 1]
  if (before === undefined || isWhitespace(before)) return false
  return !(marker === '_' && isWordChar(src[index + run]))
}

/** Index of the run that closes an emphasis opened just before `from`, or -1. Failures are memoised. */
function findEmphasisClose(src, from, marker, length, spans, failed) {
  const key = marker + length
  const known = failed.get(key)
  if (known !== undefined && from >= known) return -1
  let j = from
  while (j < src.length) {
    const ch = src[j]
    if (ch === '\\') {
      j += 2
    } else if (ch === '`') {
      const end = spans.get(j)
      j = end !== undefined ? end : j + runLength(src, j, '`')
    } else if (ch === marker) {
      const run = runLength(src, j, marker)
      if (run === length && canCloseEmphasis(src, j, run, marker)) return j
      j += run
    } else {
      j += 1
    }
  }
  if (known === undefined || from < known) failed.set(key, from)
  return -1
}

function wrapEmphasis(marker, length, children) {
  if (marker === '~') return { type: 'del', children }
  if (length === 1) return { type: 'em', children }
  if (length === 2) return { type: 'strong', children }
  return { type: 'strong', children: [{ type: 'em', children }] }
}

/** Parse "[label](target "title")" starting at src[start] === '['. Returns null when it is not a link. */
function parseLink(src, start, spans) {
  const limit = Math.min(src.length, start + MAX_LINK_TEXT + 2)
  let depth = 0
  let j = start
  for (; j < limit; j += 1) {
    const ch = src[j]
    if (ch === '\\') {
      j += 1
    } else if (ch === '`') {
      const end = spans.get(j)
      j = (end !== undefined ? end : j + runLength(src, j, '`')) - 1
    } else if (ch === '[') {
      depth += 1
    } else if (ch === ']') {
      depth -= 1
      if (depth === 0) break
    }
  }
  if (j >= limit || src[j] !== ']' || src[j + 1] !== '(') return null

  let k = j + 2
  while (src[k] === ' ') k += 1
  let href
  if (src[k] === '<') {
    const close = src.indexOf('>', k + 1)
    if (close === -1 || close - k > MAX_LINK_TARGET) return null
    href = src.slice(k + 1, close)
    k = close + 1
  } else {
    const from = k
    let paren = 0
    while (k < src.length && k - from <= MAX_LINK_TARGET) {
      const ch = src[k]
      if (ch === ' ' || ch === '\n' || ch === '\t') break
      if (ch === '\\' && k + 1 < src.length) {
        k += 2
        continue
      }
      if (ch === '(') {
        paren += 1
      } else if (ch === ')') {
        if (paren === 0) break
        paren -= 1
      }
      k += 1
    }
    href = src.slice(from, k)
  }
  while (src[k] === ' ') k += 1
  let title = null
  if (src[k] === '"' || src[k] === "'") {
    const close = src.indexOf(src[k], k + 1)
    if (close === -1 || close - k > MAX_LINK_TARGET) return null
    title = src.slice(k + 1, close)
    k = close + 1
    while (src[k] === ' ') k += 1
  }
  if (src[k] !== ')') return null
  return { label: src.slice(start + 1, j), href: unescapeText(href), title, end: k + 1 }
}

export function parseInline(src, depth = 0) {
  if (src === '') return []
  if (depth > MAX_INLINE_DEPTH) return [{ type: 'text', value: src }]

  const out = []
  const spans = findCodeSpans(src)
  const failedEmphasis = new Map()
  let buf = ''
  let i = 0
  const flush = () => {
    if (buf) {
      out.push({ type: 'text', value: buf })
      buf = ''
    }
  }

  while (i < src.length) {
    const ch = src[i]

    if (ch === '\\') {
      const next = src[i + 1]
      if (next === '\n') {
        flush()
        out.push({ type: 'br' })
        i += 2
      } else if (next !== undefined && isAsciiPunctuation(next)) {
        buf += next
        i += 2
      } else {
        buf += ch
        i += 1
      }
      continue
    }

    if (ch === '\n') {
      while (buf.endsWith(' ')) buf = buf.slice(0, -1)
      flush()
      out.push({ type: 'br' })
      i += 1
      continue
    }

    if (ch === '`') {
      const run = runLength(src, i, '`')
      const end = spans.get(i)
      if (end === undefined) {
        buf += '`'.repeat(run)
        i += run
      } else {
        flush()
        out.push({ type: 'code', value: normalizeCode(src.slice(i + run, end - run)) })
        i = end
      }
      continue
    }

    if (ch === '!' && src[i + 1] === '[') {
      const image = parseLink(src, i + 1, spans)
      if (image) {
        // Images are never loaded. Keep the alt text so the content is not lost.
        flush()
        const alt = unescapeText(image.label).trim()
        if (alt) out.push({ type: 'text', value: alt })
        i = image.end
      } else {
        buf += ch
        i += 1
      }
      continue
    }

    if (ch === '[') {
      const link = parseLink(src, i, spans)
      if (link) {
        flush()
        const children = parseInline(link.label, depth + 1)
        const href = safeHref(link.href)
        if (href) {
          out.push({ type: 'link', href, title: link.title, children })
        } else {
          out.push(...children) // unsupported or unsafe target: keep the words, drop the link
        }
        i = link.end
      } else {
        buf += ch
        i += 1
      }
      continue
    }

    if (ch === '*' || ch === '_' || ch === '~') {
      const run = runLength(src, i, ch)
      const length = ch === '~' ? (run === 2 ? 2 : 0) : run <= 3 ? run : 0
      if (length > 0 && canOpenEmphasis(src, i, run, ch)) {
        const close = findEmphasisClose(src, i + run, ch, length, spans, failedEmphasis)
        if (close !== -1) {
          flush()
          out.push(wrapEmphasis(ch, length, parseInline(src.slice(i + run, close), depth + 1)))
          i = close + length
          continue
        }
      }
      buf += ch.repeat(run)
      i += run
      continue
    }

    buf += ch
    i += 1
  }
  flush()
  return out
}

// ---------------------------------------------------------------------------------------------
// Block parsing
// ---------------------------------------------------------------------------------------------
function matchFence(line) {
  const m = /^( {0,3})(`{3,}|~{3,})(.*)$/.exec(line)
  if (!m) return null
  const [, indent, marker, info] = m
  if (marker[0] === '`' && info.includes('`')) return null
  return { indent: indent.length, char: marker[0], size: marker.length, lang: info.trim().split(/\s+/)[0] || '' }
}

function isClosingFence(line, fence) {
  const text = line.trim()
  if (text.length < fence.size) return false
  for (let i = 0; i < text.length; i += 1) if (text[i] !== fence.char) return false
  return true
}

function matchHeading(line) {
  let i = 0
  while (i < 3 && line[i] === ' ') i += 1
  let hashes = 0
  while (line[i + hashes] === '#') hashes += 1
  if (hashes < 1 || hashes > 6) return null
  const rest = line.slice(i + hashes)
  if (rest !== '' && rest[0] !== ' ' && rest[0] !== '\t') return null
  let text = rest.trim()
  let end = text.length
  while (end > 0 && text[end - 1] === '#') end -= 1
  if (end < text.length && (end === 0 || text[end - 1] === ' ')) text = text.slice(0, end).trim()
  return { level: hashes, text }
}

const HR = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/
const isHorizontalRule = (line) => HR.test(line)

function matchQuote(line) {
  let i = 0
  while (i < 3 && line[i] === ' ') i += 1
  if (line[i] !== '>') return null
  return line.slice(i + 1 + (line[i + 1] === ' ' ? 1 : 0))
}

function matchListMarker(line) {
  let indent = 0
  while (line[indent] === ' ') indent += 1
  const c = line[indent]
  if ((c === '-' || c === '*' || c === '+') && line[indent + 1] === ' ') {
    return { indent, ordered: false, start: 1, text: line.slice(indent + 2).trim() }
  }
  let j = indent
  while (j < line.length && j - indent < 9 && line[j] >= '0' && line[j] <= '9') j += 1
  if (j > indent && (line[j] === '.' || line[j] === ')') && line[j + 1] === ' ') {
    return { indent, ordered: true, start: Number(line.slice(indent, j)), text: line.slice(j + 2).trim() }
  }
  return null
}

function splitRow(line) {
  let text = line.trim()
  if (text.startsWith('|')) text = text.slice(1)
  if (text.endsWith('|') && !text.endsWith('\\|')) text = text.slice(0, -1)
  const cells = []
  let current = ''
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]
    if (ch === '\\' && text[i + 1] === '|') {
      current += '|'
      i += 1
    } else if (ch === '|') {
      cells.push(current.trim())
      current = ''
    } else {
      current += ch
    }
  }
  cells.push(current.trim())
  return cells
}

function parseSeparator(line) {
  if (!line.includes('-')) return null
  const align = []
  for (const cell of splitRow(line)) {
    if (!/^:?-+:?$/.test(cell)) return null
    const left = cell.startsWith(':')
    const right = cell.endsWith(':')
    align.push(left && right ? 'center' : right ? 'right' : left ? 'left' : null)
  }
  return align
}

function isTableStart(lines, index) {
  if (index + 1 >= lines.length || !lines[index].includes('|')) return false
  const align = parseSeparator(lines[index + 1])
  return align !== null && align.length === splitRow(lines[index]).length
}

/** True when the line at `index` starts a new block, so it ends a paragraph that is being collected. */
function startsBlock(lines, index) {
  const line = lines[index]
  const marker = matchListMarker(line)
  return (
    matchFence(line) !== null ||
    matchHeading(line) !== null ||
    isHorizontalRule(line) ||
    matchQuote(line) !== null ||
    // Like CommonMark, only a list that starts at 1 may interrupt a paragraph. A wrapped line such
    // as "2024. The ..." stays part of the sentence.
    (marker !== null && (!marker.ordered || marker.start === 1)) ||
    isTableStart(lines, index)
  )
}

function buildList(items) {
  const root = { type: 'list', ordered: items[0].ordered, start: items[0].start, items: [] }
  const stack = [{ indent: items[0].indent, list: root }]
  for (const item of items) {
    while (stack.length > 1 && item.indent < stack[stack.length - 1].indent) stack.pop()
    let top = stack[stack.length - 1]
    if (item.indent > top.indent && top.list.items.length > 0 && stack.length < MAX_LIST_DEPTH) {
      const sub = { type: 'list', ordered: item.ordered, start: item.start, items: [] }
      top.list.items[top.list.items.length - 1].lists.push(sub)
      top = { indent: item.indent, list: sub }
      stack.push(top)
    }
    top.list.items.push({ children: [], lists: [], text: item.text })
  }
  // Inline parsing happens last so every item's continuation lines are included.
  const fill = (list) => {
    for (const entry of list.items) {
      entry.children = parseInline(entry.text)
      delete entry.text
      entry.lists.forEach(fill)
    }
  }
  fill(root)
  return root
}

function parseList(lines, start) {
  const first = matchListMarker(lines[start])
  const items = []
  let i = start
  while (i < lines.length) {
    const line = lines[i]
    if (isBlank(line)) {
      let j = i + 1
      while (j < lines.length && isBlank(lines[j])) j += 1
      const next = j < lines.length ? matchListMarker(lines[j]) : null
      if (next && (next.indent > first.indent || (next.indent === first.indent && next.ordered === first.ordered))) {
        i = j
        continue
      }
      break
    }
    const marker = matchListMarker(line)
    if (marker) {
      if (marker.indent <= first.indent && marker.ordered !== first.ordered) break // a different list starts here
      items.push({ ...marker, indent: Math.max(marker.indent, 0) })
      i += 1
      continue
    }
    const last = items[items.length - 1]
    const indent = line.length - line.trimStart().length
    if (last && indent > last.indent && !startsBlock(lines, i)) {
      last.text += `\n${line.trim()}`
      i += 1
      continue
    }
    break
  }
  return { node: buildList(items), next: i }
}

function parseTable(lines, start) {
  const header = splitRow(lines[start])
  const align = parseSeparator(lines[start + 1])
  const rows = []
  let i = start + 2
  while (i < lines.length && !isBlank(lines[i]) && lines[i].includes('|') && matchFence(lines[i]) === null) {
    const cells = splitRow(lines[i])
    while (cells.length < header.length) cells.push('')
    rows.push(cells.slice(0, header.length).map((cell) => parseInline(cell)))
    i += 1
  }
  return { node: { type: 'table', align, header: header.map((cell) => parseInline(cell)), rows }, next: i }
}

function parseBlocks(lines, depth) {
  const blocks = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (isBlank(line)) {
      i += 1
      continue
    }

    const fence = matchFence(line)
    if (fence) {
      const body = []
      i += 1
      while (i < lines.length && !isClosingFence(lines[i], fence)) {
        body.push(lines[i].slice(Math.min(fence.indent, lines[i].length - lines[i].trimStart().length)))
        i += 1
      }
      if (i < lines.length) i += 1
      blocks.push({ type: 'code', lang: fence.lang, value: body.join('\n') })
      continue
    }

    const heading = matchHeading(line)
    if (heading) {
      blocks.push({ type: 'heading', level: heading.level, children: parseInline(heading.text) })
      i += 1
      continue
    }

    if (isHorizontalRule(line)) {
      blocks.push({ type: 'hr' })
      i += 1
      continue
    }

    if (matchQuote(line) !== null) {
      const inner = []
      while (i < lines.length && matchQuote(lines[i]) !== null) {
        inner.push(matchQuote(lines[i]))
        i += 1
      }
      blocks.push({
        type: 'blockquote',
        children: depth >= MAX_BLOCK_DEPTH ? [{ type: 'paragraph', children: [{ type: 'text', value: inner.join('\n') }] }] : parseBlocks(inner, depth + 1),
      })
      continue
    }

    if (isTableStart(lines, i)) {
      const table = parseTable(lines, i)
      blocks.push(table.node)
      i = table.next
      continue
    }

    if (matchListMarker(line) !== null) {
      const list = parseList(lines, i)
      blocks.push(list.node)
      i = list.next
      continue
    }

    const paragraph = [line.trim()]
    i += 1
    while (i < lines.length && !isBlank(lines[i]) && !startsBlock(lines, i)) {
      paragraph.push(lines[i].trim())
      i += 1
    }
    blocks.push({ type: 'paragraph', children: parseInline(paragraph.join('\n')) })
  }
  return blocks
}

export function parseMarkdown(source) {
  const text = String(source ?? '').replace(/\r\n?/g, '\n').replace(/\t/g, '    ')
  if (text.trim() === '') return []
  // Too large to parse safely: show it as preformatted text instead of risking a slow page.
  if (text.length > MAX_MARKDOWN_CHARS) return [{ type: 'code', lang: '', value: text }]
  return parseBlocks(text.split('\n'), 0)
}
