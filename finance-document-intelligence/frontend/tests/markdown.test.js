import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  MAX_BLOCK_DEPTH,
  MAX_INLINE_DEPTH,
  MAX_LIST_DEPTH,
  MAX_MARKDOWN_CHARS,
  parseInline,
  parseMarkdown,
  safeHref,
} from '../src/lib/markdown.js'

const BLOCK_TYPES = new Set(['paragraph', 'heading', 'code', 'hr', 'blockquote', 'list', 'table'])
const INLINE_TYPES = new Set(['text', 'code', 'br', 'strong', 'em', 'del', 'link'])

/** Every node in a parsed tree, with the kind (block or inline) it was found as. */
function walk(blocks) {
  const found = []
  const inline = (nodes) => {
    for (const node of nodes) {
      found.push(['inline', node])
      if (node.children) inline(node.children)
    }
  }
  const block = (nodes) => {
    for (const node of nodes) {
      found.push(['block', node])
      if (node.type === 'paragraph' || node.type === 'heading') inline(node.children)
      if (node.type === 'blockquote') block(node.children)
      if (node.type === 'list') {
        const items = (list) =>
          list.items.forEach((item) => {
            inline(item.children)
            item.lists.forEach((sub) => {
              found.push(['block', sub])
              items(sub)
            })
          })
        items(node)
      }
      if (node.type === 'table') {
        node.header.forEach(inline)
        node.rows.forEach((row) => row.forEach(inline))
      }
    }
  }
  block(blocks)
  return found
}

const textOf = (nodes) =>
  nodes
    .map((node) => (node.type === 'text' || node.type === 'code' ? node.value : node.type === 'br' ? '\n' : textOf(node.children || [])))
    .join('')

function assertOnlyKnownNodes(blocks) {
  for (const [kind, node] of walk(blocks)) {
    assert.ok((kind === 'block' ? BLOCK_TYPES : INLINE_TYPES).has(node.type), `unexpected ${kind} node type: ${node.type}`)
  }
}

// ------------------------------------------------------------------------------------------
// Supported syntax
// ------------------------------------------------------------------------------------------
test('headings keep their level and text', () => {
  const [h2, h3] = parseMarkdown('## Outstanding amounts\n### By supplier')
  assert.equal(h2.type, 'heading')
  assert.equal(h2.level, 2)
  assert.equal(textOf(h2.children), 'Outstanding amounts')
  assert.equal(h3.level, 3)
})

test('seven hashes or no space after the hashes is not a heading', () => {
  assert.equal(parseMarkdown('####### x')[0].type, 'paragraph')
  assert.equal(parseMarkdown('#hashtag')[0].type, 'paragraph')
})

test('bold, italic, bold-italic, strikethrough and inline code', () => {
  const nodes = parseInline('**bold** *it* ***both*** ~~gone~~ `x < y`')
  const types = nodes.filter((n) => n.type !== 'text').map((n) => n.type)
  assert.deepEqual(types, ['strong', 'em', 'strong', 'del', 'code'])
  assert.equal(nodes.find((n) => n.type === 'code').value, 'x < y')
  const both = nodes[4]
  assert.equal(both.children[0].type, 'em')
})

test('arithmetic stars and snake_case words are not emphasis', () => {
  assert.equal(textOf(parseInline('2 * 3 * 4')), '2 * 3 * 4')
  assert.deepEqual(parseInline('INV_001_final'), [{ type: 'text', value: 'INV_001_final' }])
  assert.equal(parseInline('a * b').some((n) => n.type === 'em'), false)
})

test('an underscore inside a word cannot close emphasis', () => {
  // The opening "_" is fine, but the "_" in "foo_bar" sits between letters, so it cannot end the emphasis.
  assert.deepEqual(parseInline('_foo_bar'), [{ type: 'text', value: '_foo_bar' }])
  assert.equal(parseInline('_foo_ bar').some((n) => n.type === 'em'), true)
})

test('an underscore inside a word cannot open emphasis, even when a closer follows', () => {
  // "_bar_" would close properly (space after), so only the "cannot open inside a word" rule keeps this literal.
  assert.deepEqual(parseInline('foo_bar_ baz'), [{ type: 'text', value: 'foo_bar_ baz' }])
  // At the start of a word it still works.
  assert.equal(parseInline('see _this_ now').some((n) => n.type === 'em'), true)
})

test('bold text containing a money amount', () => {
  const [p] = parseMarkdown('**Total outstanding:** $17,200.00 (USD)')
  assert.equal(p.children[0].type, 'strong')
  assert.equal(textOf(p.children), 'Total outstanding: $17,200.00 (USD)')
})

test('backslash escapes produce literal characters', () => {
  assert.equal(textOf(parseInline('\\*not italic\\* and \\[not a link\\]')), '*not italic* and [not a link]')
})

test('fenced code keeps its content exactly and ignores markdown inside', () => {
  const [code] = parseMarkdown('```json\n{"a": **1**}\n  indented\n```')
  assert.equal(code.type, 'code')
  assert.equal(code.lang, 'json')
  assert.equal(code.value, '{"a": **1**}\n  indented')
})

test('an unclosed fence runs to the end instead of throwing', () => {
  const [code] = parseMarkdown('```\nline 1\nline 2')
  assert.equal(code.value, 'line 1\nline 2')
})

test('bullet and numbered lists, with a start number and nesting', () => {
  const [bullets, numbers] = parseMarkdown('- one\n- two\n  - nested\n\n3. three\n4. four')
  assert.equal(bullets.type, 'list')
  assert.equal(bullets.ordered, false)
  assert.equal(bullets.items.length, 2)
  assert.equal(bullets.items[1].lists.length, 1)
  assert.equal(textOf(bullets.items[1].lists[0].items[0].children), 'nested')
  assert.equal(numbers.ordered, true)
  assert.equal(numbers.start, 3)
  assert.equal(numbers.items.length, 2)
})

test('a list item can contain bold text and a continuation line', () => {
  const [list] = parseMarkdown('1. **INV-002**: partially paid,\n   balance overdue\n2. **INV-001**: pending')
  assert.equal(list.items.length, 2)
  assert.equal(list.items[0].children[0].type, 'strong')
  assert.match(textOf(list.items[0].children), /partially paid,\nbalance overdue/)
})

test('a year at the start of a wrapped line stays part of the sentence', () => {
  const blocks = parseMarkdown('The release was planned for\n2026. Later it moved.')
  assert.equal(blocks.length, 1)
  assert.equal(blocks[0].type, 'paragraph')
})

test('a bullet list may follow a paragraph without a blank line', () => {
  const blocks = parseMarkdown('Suppliers:\n- ABC\n- BluePeak')
  assert.deepEqual(
    blocks.map((b) => b.type),
    ['paragraph', 'list'],
  )
})

test('tables: header, alignment, escaped pipes and short rows', () => {
  const [table] = parseMarkdown(
    '| Supplier | Outstanding |\n|:--|--:|\n| ABC \\| Co | 15,000.00 |\n| BluePeak |\n| Nova | 0.00 |',
  )
  assert.equal(table.type, 'table')
  assert.deepEqual(table.align, ['left', 'right'])
  assert.equal(textOf(table.header[0]), 'Supplier')
  assert.equal(table.rows.length, 3)
  assert.equal(textOf(table.rows[0][0]), 'ABC | Co')
  assert.equal(table.rows[1].length, 2)
  assert.equal(textOf(table.rows[1][1]), '')
})

test('a header row without a matching separator is plain text, not a table', () => {
  const blocks = parseMarkdown('a | b\n--- | --- | ---')
  assert.equal(blocks.some((b) => b.type === 'table'), false)
})

test('block quotes and horizontal rules', () => {
  const blocks = parseMarkdown('> quoted **text**\n> second line\n\n---\n\nafter')
  assert.deepEqual(
    blocks.map((b) => b.type),
    ['blockquote', 'hr', 'paragraph'],
  )
  assert.equal(blocks[0].children[0].type, 'paragraph')
})

test('single line breaks inside a paragraph are kept', () => {
  const [p] = parseMarkdown('line one\nline two')
  assert.deepEqual(p.children.map((n) => n.type), ['text', 'br', 'text'])
})

test('windows line endings and tabs are handled', () => {
  const blocks = parseMarkdown('## Title\r\n\r\n- a\r\n- b\r\n')
  assert.deepEqual(blocks.map((b) => b.type), ['heading', 'list'])
})

test('empty, blank and non-string input give no blocks', () => {
  assert.deepEqual(parseMarkdown(''), [])
  assert.deepEqual(parseMarkdown('   \n\n  '), [])
  assert.deepEqual(parseMarkdown(null), [])
  assert.deepEqual(parseMarkdown(undefined), [])
})

// ------------------------------------------------------------------------------------------
// Safety: untrusted model output
// ------------------------------------------------------------------------------------------
test('raw HTML is kept as literal text and never becomes a node', () => {
  const source = '<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n\n<b>bold</b> and <a href="javascript:alert(1)">x</a>'
  const blocks = parseMarkdown(source)
  assertOnlyKnownNodes(blocks)
  const text = blocks.map((b) => textOf(b.children)).join('|')
  assert.ok(text.includes('<script>alert(1)</script>'))
  assert.ok(text.includes('<img src=x onerror=alert(1)>'))
  assert.ok(text.includes('<b>bold</b>'))
})

test('only http, https and mailto links are clickable', () => {
  assert.equal(safeHref('https://example.com/a?b=1'), 'https://example.com/a?b=1')
  assert.equal(safeHref('HTTP://EXAMPLE.COM'), 'HTTP://EXAMPLE.COM')
  assert.equal(safeHref('mailto:ap@example.com'), 'mailto:ap@example.com')
  for (const bad of [
    'javascript:alert(1)',
    ' JaVaScRiPt:alert(1)',
    'java\nscript:alert(1)',
    'java\tscript:alert(1)',
    'data:text/html;base64,PHNjcmlwdD4=',
    'vbscript:msgbox(1)',
    'file:///C:/Windows/win.ini',
    '//evil.example/x',
    '/relative/path',
    '#anchor',
    'ftp://example.com',
    '',
    null,
    undefined,
  ]) {
    assert.equal(safeHref(bad), null, `should refuse: ${JSON.stringify(bad)}`)
  }
})

test('a link with an unsafe target keeps its words but is not a link', () => {
  const nodes = parseInline('[click here](javascript:alert(1)) now')
  assert.equal(nodes.some((n) => n.type === 'link'), false)
  assert.equal(textOf(nodes), 'click here now')
})

test('a safe link becomes a link node with its title', () => {
  const [link] = parseInline('[AWS](https://aws.amazon.com/ "Amazon Web Services")')
  assert.equal(link.type, 'link')
  assert.equal(link.href, 'https://aws.amazon.com/')
  assert.equal(link.title, 'Amazon Web Services')
  assert.equal(textOf(link.children), 'AWS')
})

test('links may contain formatting, and parentheses in the target', () => {
  const [link] = parseInline('[**bold** text](https://en.wikipedia.org/wiki/Foo_(bar))')
  assert.equal(link.href, 'https://en.wikipedia.org/wiki/Foo_(bar)')
  assert.equal(link.children[0].type, 'strong')
})

test('images are never loaded: only the alt text survives', () => {
  const nodes = parseInline('before ![a tracking pixel](https://evil.example/p.png?x=1) after')
  assert.equal(nodes.some((n) => n.type === 'link' || n.type === 'image'), false)
  assert.equal(textOf(nodes), 'before a tracking pixel after')
  assert.equal(textOf(parseInline('![](https://evil.example/p.png)')), '')
})

test('nothing in the output tree is outside the known node types', () => {
  const nasty = [
    '# <img src=x onerror=1>',
    '| <script> | `<b>` |\n|--|--|\n| [x](javascript:1) | ![y](http://z) |',
    '> <iframe src="javascript:1"></iframe>',
    '- <svg onload=alert(1)>',
    '`<script>`',
    '[a](<javascript:alert(1)>)',
  ].join('\n\n')
  assertOnlyKnownNodes(parseMarkdown(nasty))
})

// ------------------------------------------------------------------------------------------
// Hostile input must stay fast (no quadratic or exponential behaviour)
// ------------------------------------------------------------------------------------------
const HOSTILE = {
  'many asterisks': '*'.repeat(60_000),
  'asterisk word pairs that never close': '*a '.repeat(20_000),
  'unclosed bold openers': '**a '.repeat(20_000),
  'underscore words': '_a '.repeat(20_000),
  'tildes': '~~a '.repeat(20_000),
  'many open brackets': '['.repeat(40_000),
  'bracket pairs without a target': '[a]'.repeat(20_000),
  'many backticks': '`'.repeat(40_000),
  'alternating backtick runs': '`a``b```c````'.repeat(5_000),
  'link openers with long targets': '[a](' + 'x'.repeat(30_000),
  'deep block quote on one line': '> '.repeat(20_000) + 'x',
  'deeply indented list': Array.from({ length: 3_000 }, (_, i) => ' '.repeat(i + 1) + '- item').join('\n'),
  'very long table row': '|' + 'a|'.repeat(20_000) + '\n|' + '-|'.repeat(20_000),
  'many blank lines after a list': '- a\n' + '\n'.repeat(50_000) + 'x',
  'many short paragraphs': 'word\n\n'.repeat(20_000),
  'many list markers': '- a\n'.repeat(20_000),
  'backslashes': '\\'.repeat(60_000),
}

for (const [name, input] of Object.entries(HOSTILE)) {
  test(`hostile input stays fast: ${name}`, () => {
    const started = performance.now()
    const blocks = parseMarkdown(input)
    const elapsed = performance.now() - started
    assertOnlyKnownNodes(blocks)
    assert.ok(elapsed < 1500, `${name} took ${elapsed.toFixed(0)} ms`)
  })
}

// ------------------------------------------------------------------------------------------
// Nesting limits: the rendered tree must stay shallow, whatever the answer contains
// ------------------------------------------------------------------------------------------
const listDepth = (list) => {
  let deepest = 1
  for (const item of list.items) for (const sub of item.lists) deepest = Math.max(deepest, 1 + listDepth(sub))
  return deepest
}
const quoteDepth = (blocks) => {
  let deepest = 0
  for (const block of blocks) if (block.type === 'blockquote') deepest = Math.max(deepest, 1 + quoteDepth(block.children))
  return deepest
}
const inlineDepth = (nodes) => {
  let deepest = 0
  for (const node of nodes) if (node.children) deepest = Math.max(deepest, 1 + inlineDepth(node.children))
  return deepest
}

test('lists nested deeper than the limit are flattened to the limit', () => {
  const source = Array.from({ length: 200 }, (_, i) => `${' '.repeat(i + 1)}- level ${i}`).join('\n')
  const [list] = parseMarkdown(source)
  assert.equal(list.type, 'list')
  assert.ok(listDepth(list) <= MAX_LIST_DEPTH, `list depth ${listDepth(list)}`)
  const countItems = (node) => node.items.reduce((sum, item) => sum + 1 + item.lists.reduce((s, sub) => s + countItems(sub), 0), 0)
  assert.equal(countItems(list), 200, 'flattening must not lose any item')
})

test('block quotes nested deeper than the limit stop nesting', () => {
  const blocks = parseMarkdown(`${'> '.repeat(60)}deep`)
  assert.ok(quoteDepth(blocks) <= MAX_BLOCK_DEPTH + 1, `quote depth ${quoteDepth(blocks)}`)
  assert.ok(textOf(blocks[0].children.flatMap((b) => b.children || [])).length >= 0)
})

test('links nested deeper than the limit stop nesting', () => {
  let source = 'core'
  for (let i = 0; i < 30; i += 1) source = `[${source}](https://e${i}.example)`
  const nodes = parseInline(source)
  assert.ok(inlineDepth(nodes) <= MAX_INLINE_DEPTH + 1, `inline depth ${inlineDepth(nodes)}`)
  assert.match(textOf(nodes), /core/)
})

test('input above the size cap is shown as preformatted text, unparsed', () => {
  const huge = '**bold** '.repeat(Math.ceil((MAX_MARKDOWN_CHARS + 10) / 9))
  const blocks = parseMarkdown(huge)
  assert.equal(blocks.length, 1)
  assert.equal(blocks[0].type, 'code')
})
