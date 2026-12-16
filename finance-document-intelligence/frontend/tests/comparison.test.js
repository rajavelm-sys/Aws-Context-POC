import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  applyStreamEvent,
  describeItem,
  describeRuns,
  describeStatus,
  formatMs,
  referenceLabel,
  startLive,
} from '../src/lib/comparison.js'
import { createNdjsonParser } from '../src/lib/ndjson.js'

test('the NDJSON parser handles lines split across chunks and a last line without a newline', () => {
  const seen = []
  const parser = createNdjsonParser((value) => seen.push(value))
  parser.push('{"event":"tu')
  parser.push('rn","seq":1}\n{"event":"result"')
  assert.deepEqual(seen, [{ event: 'turn', seq: 1 }])
  parser.push('}\n\n')
  parser.end('{"event":"complete"}')
  assert.deepEqual(seen.map((value) => value.event), ['turn', 'result', 'complete'])
})

test('the NDJSON parser keeps multi-byte text intact and rejects a line that is not JSON', () => {
  const seen = []
  const parser = createNdjsonParser((value) => seen.push(value))
  parser.push('{"text":"\u00e9\u20ac\u4e2d"}\n')
  assert.equal(seen[0].text, '\u00e9\u20ac\u4e2d')
  assert.throws(() => parser.push('not json\n'))
})

test('each pipeline result fills only its own panel, in whatever order they arrive', () => {
  let live = startLive('What is INV-001?')
  live = applyStreamEvent(live, { event: 'turn', turn_id: 't1', conversation_id: 'c1' })
  assert.equal(live.turnId, 't1')
  live = applyStreamEvent(live, { event: 'result', pipeline: 'aws_context', result: { answer: 'ctx' } })
  assert.equal(live.results.aws_context.answer, 'ctx')
  assert.equal(live.results.knowledge_base, null) // the other panel keeps loading
  live = applyStreamEvent(live, { event: 'result', pipeline: 'knowledge_base', result: { status: 'error' } })
  assert.equal(live.results.knowledge_base.status, 'error')
  assert.equal(live.results.aws_context.answer, 'ctx') // a failure on one side does not touch the other
  live = applyStreamEvent(live, { event: 'complete', turn: { turn_id: 't1' } })
  assert.equal(live.turn.turn_id, 't1')
})

test('unknown events and unknown pipelines change nothing, and an error event becomes a failure', () => {
  const live = startLive('q')
  assert.equal(applyStreamEvent(live, { event: 'surprise' }), live)
  assert.equal(applyStreamEvent(live, { event: 'result', pipeline: 'other', result: {} }), live)
  assert.equal(applyStreamEvent(live, undefined), live)
  const failed = applyStreamEvent(live, { event: 'error', error: { code: 'internal_error', message: 'not saved' } })
  assert.equal(failed.failure.message, 'not saved')
})

test('the technical summary counts successful and failed calls per system and averages only the successful response times', () => {
  const turns = [
    { knowledge_base: { status: 'success', elapsed_ms: 1000 }, aws_context: { status: 'error', elapsed_ms: 140000 } },
    { knowledge_base: { status: 'success', elapsed_ms: 2000 }, aws_context: { status: 'success', elapsed_ms: 500 } },
    { knowledge_base: { status: 'error', elapsed_ms: 90 }, aws_context: { status: 'success', elapsed_ms: 300 } },
  ]
  const { questions, systems } = describeRuns(turns)
  assert.equal(questions, 3)
  assert.deepEqual(systems.knowledge_base, { successful: 2, failed: 1, meanMs: 1500 })
  assert.deepEqual(systems.aws_context, { successful: 2, failed: 1, meanMs: 400 }) // the 140 s timeout is not in the mean
})

test('the summary has no score, rating, preference or winner, and handles a conversation with no answers', () => {
  const summary = describeRuns([{ knowledge_base: { status: 'error', elapsed_ms: 5 }, aws_context: null }])
  assert.deepEqual(Object.keys(summary).sort(), ['questions', 'systems'])
  for (const system of Object.values(summary.systems)) assert.deepEqual(Object.keys(system).sort(), ['failed', 'meanMs', 'successful'])
  assert.equal(summary.systems.knowledge_base.meanMs, null)
  assert.equal(summary.systems.aws_context.successful, 0)
  assert.deepEqual(describeRuns([]).questions, 0)
})
test('labels for statuses, times, citation references and retrieved items', () => {
  assert.equal(describeStatus('answered_with_citations').tone, 'success')
  assert.equal(describeStatus('error').label, 'Failed')
  assert.equal(describeStatus('something_new').label, 'something_new')
  assert.equal(formatMs(1234), '1,234 ms')
  assert.equal(formatMs(null), '\u2014')
  assert.equal(referenceLabel({ kind: 'chunk', result_index: 0, source: { document_name: 'inv.pdf', page_number: 2 } }), 'Chunk #1 \u00b7 inv.pdf p. 2')
  assert.equal(referenceLabel({ kind: 'document', source: { document_name: 'inv.pdf' } }), 'inv.pdf')
  assert.match(referenceLabel({ kind: 'edge', edge_from: 'a:1', edge_to: 'b:2' }), /1 \u2192 2/)
  assert.equal(describeItem({ item_type: 'node', node_type: 'Invoice', node_id: 'x/abcdef' }), 'Invoice \u00b7 abcdef')
})
