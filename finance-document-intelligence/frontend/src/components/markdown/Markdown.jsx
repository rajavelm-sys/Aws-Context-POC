import { useMemo } from 'react'
import { parseMarkdown } from '../../lib/markdown.js'
import './markdown.css'

/*
 * Draws the tree produced by lib/markdown.js.
 * Only the node types listed here are ever created. Text goes through React, which escapes it,
 * so nothing the model writes can become HTML, a script or an event handler.
 */

function Inline({ nodes }) {
  return nodes.map((node, index) => <InlineNode key={index} node={node} />)
}

function InlineNode({ node }) {
  switch (node.type) {
    case 'text':
      return node.value
    case 'code':
      return <code>{node.value}</code>
    case 'br':
      return <br />
    case 'strong':
      return (
        <strong>
          <Inline nodes={node.children} />
        </strong>
      )
    case 'em':
      return (
        <em>
          <Inline nodes={node.children} />
        </em>
      )
    case 'del':
      return (
        <del>
          <Inline nodes={node.children} />
        </del>
      )
    case 'link':
      return (
        <a href={node.href} title={node.title ?? undefined} target="_blank" rel="noopener noreferrer nofollow">
          <Inline nodes={node.children} />
        </a>
      )
    default:
      return null
  }
}

function List({ list }) {
  const Tag = list.ordered ? 'ol' : 'ul'
  return (
    <Tag start={list.ordered && list.start !== 1 ? list.start : undefined}>
      {list.items.map((item, index) => (
        <li key={index}>
          <Inline nodes={item.children} />
          {item.lists.map((sub, subIndex) => (
            <List key={subIndex} list={sub} />
          ))}
        </li>
      ))}
    </Tag>
  )
}

// Headings inside an answer stay below the page's own headings: levels 1 and 2 become h3, and so on.
const HEADING_TAG = { 1: 'h3', 2: 'h3', 3: 'h4', 4: 'h5', 5: 'h5', 6: 'h5' }

function Block({ block }) {
  switch (block.type) {
    case 'paragraph':
      return (
        <p>
          <Inline nodes={block.children} />
        </p>
      )
    case 'heading': {
      const Tag = HEADING_TAG[block.level] || 'h5'
      return (
        <Tag className={`md-h${block.level}`}>
          <Inline nodes={block.children} />
        </Tag>
      )
    }
    case 'code':
      return (
        <pre>
          <code>{block.value}</code>
        </pre>
      )
    case 'hr':
      return <hr />
    case 'blockquote':
      return (
        <blockquote>
          <Blocks blocks={block.children} />
        </blockquote>
      )
    case 'list':
      return <List list={block} />
    case 'table':
      return (
        <div className="md-table-wrap">
          <table>
            <thead>
              <tr>
                {block.header.map((cell, index) => (
                  <th key={index} style={block.align[index] ? { textAlign: block.align[index] } : undefined}>
                    <Inline nodes={cell} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {row.map((cell, index) => (
                    <td key={index} style={block.align[index] ? { textAlign: block.align[index] } : undefined}>
                      <Inline nodes={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )
    default:
      return null
  }
}

function Blocks({ blocks }) {
  return blocks.map((block, index) => <Block key={index} block={block} />)
}

/** Render Markdown text from an untrusted source (for example a model answer). */
export default function Markdown({ text }) {
  const blocks = useMemo(() => parseMarkdown(text), [text])
  return (
    <div className="md">
      <Blocks blocks={blocks} />
    </div>
  )
}
