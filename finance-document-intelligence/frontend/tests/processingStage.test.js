import assert from 'node:assert/strict'
import { test } from 'node:test'
import { STAGES, contextRow, graphJustUpdated, isFinal, nextPollDelay, processingStage, stageId, stageSteps } from '../src/lib/ingestionStatus.js'

const answer = (changes = {}) => ({ status: 'UPLOADED', ingestion_status: 'UPLOADED', context_status: null, poll_after_seconds: null, ...changes })
const labels = (data) => processingStage(data).label

test('the seven labels are exactly the ones the dashboard promises', () => {
  assert.deepEqual(STAGES.map((s) => s.label), [
    'Uploaded',
    'Waiting for Knowledge Base sync',
    'Knowledge Base processing',
    'Waiting for Context ingestion',
    'Extracting entities and relationships',
    'Completed',
  ])
  assert.equal(processingStage(answer({ status: 'FAILED' })).label, 'Failed')
})

test('a document that is only in S3 is Uploaded, never Completed', () => {
  const stage = processingStage(answer())
  assert.equal(stage.label, 'Uploaded')
  assert.notEqual(stage.id, 'completed')
})

test('a starting job, or a job that started before this upload, is waiting for the Knowledge Base sync', () => {
  assert.equal(labels(answer({ status: 'INGESTION_IN_PROGRESS', ingestion_status: 'INGESTION_IN_PROGRESS', ingestion_job_status: 'STARTING' })), 'Waiting for Knowledge Base sync')
  assert.equal(labels(answer({ reason: 'ingestion_busy' })), 'Waiting for Knowledge Base sync')
})

test('a running job is Knowledge Base processing, and so is a finished job whose document is still being indexed', () => {
  assert.equal(labels(answer({ status: 'INGESTION_IN_PROGRESS', ingestion_status: 'INGESTION_IN_PROGRESS', ingestion_job_status: 'IN_PROGRESS' })), 'Knowledge Base processing')
  assert.equal(labels(answer({ status: 'INGESTION_IN_PROGRESS', ingestion_status: 'INGESTION_IN_PROGRESS', ingestion_job_status: 'COMPLETE', reason: 'waiting_for_index' })), 'Knowledge Base processing')
})

test('an indexed document is waiting for Context ingestion until its Document node is found', () => {
  assert.equal(labels(answer({ status: 'INGESTION_COMPLETED', ingestion_status: 'INGESTION_COMPLETED' })), 'Waiting for Context ingestion')
  assert.equal(labels(answer({ status: 'CONTEXT_PROCESSING', ingestion_status: 'INGESTION_COMPLETED', context_status: 'PROCESSING' })), 'Waiting for Context ingestion')
})

test('a Document node without extracted entities is Extracting, not Completed', () => {
  const data = answer({ status: 'CONTEXT_EXTRACTING', ingestion_status: 'INGESTION_COMPLETED', context_status: 'EXTRACTING', poll_after_seconds: 10 })
  assert.equal(labels(data), 'Extracting entities and relationships')
  assert.equal(isFinal(data), false)
  assert.equal(nextPollDelay(data), 10_000)
  assert.equal(contextRow(data).label, 'Extracting')
})

test('Completed needs the Context step to be completed', () => {
  const data = answer({ status: 'GRAPH_UPDATED', ingestion_status: 'INGESTION_COMPLETED', context_status: 'COMPLETED', entities_extracted: 3, relationships_extracted: 5 })
  const stage = processingStage(data)
  assert.equal(stage.label, 'Completed')
  assert.equal(stage.tone, 'success')
  assert.match(stage.detail, /3 connected entities and 5 relationships/)
  assert.equal(isFinal(data), true)
  assert.equal(nextPollDelay(data), null)
})

test('singular counts read correctly', () => {
  const data = answer({ status: 'GRAPH_UPDATED', ingestion_status: 'INGESTION_COMPLETED', context_status: 'COMPLETED', entities_extracted: 1, relationships_extracted: 1 })
  assert.match(processingStage(data).detail, /1 connected entity and 1 relationship/)
})

test('a document with nothing extracted is Completed but marked with a warning and says so', () => {
  const data = answer({
    status: 'GRAPH_UPDATED', ingestion_status: 'INGESTION_COMPLETED', context_status: 'COMPLETED', entities_extracted: 0, relationships_extracted: 0,
    message: 'AWS Context extracted no entities or relationships from it.',
  })
  const stage = processingStage(data)
  assert.equal(stage.label, 'Completed')
  assert.equal(stage.tone, 'warning')
  assert.match(stage.detail, /no entities/)
})

test('an older answer without counts still completes with the original text', () => {
  const data = answer({ status: 'GRAPH_UPDATED', ingestion_status: 'INGESTION_COMPLETED', context_status: 'COMPLETED' })
  assert.equal(processingStage(data).tone, 'success')
  assert.equal(contextRow(data).message, 'Knowledge graph updated successfully.')
})

test('a failure is Failed wherever it happened, with the reason', () => {
  const kb = answer({ status: 'FAILED', ingestion_status: 'FAILED', error_message: 'The ingestion job failed.' })
  assert.equal(labels(kb), 'Failed')
  assert.equal(processingStage(kb).detail, 'The ingestion job failed.')
  const context = answer({ status: 'FAILED', ingestion_status: 'INGESTION_COMPLETED', context_status: 'FAILED', error_message: 'The Agent Context is not ACTIVE.' })
  assert.equal(labels(context), 'Failed')
  assert.equal(stageId(context), 'failed')
})

test('the progress list marks where the document is, and where it failed', () => {
  const states = (data) => stageSteps(data).map((s) => s.state)
  assert.deepEqual(states(answer()), ['current', 'pending', 'pending', 'pending', 'pending', 'pending'])
  assert.deepEqual(states(answer({ status: 'CONTEXT_EXTRACTING', context_status: 'EXTRACTING', ingestion_status: 'INGESTION_COMPLETED' })), ['done', 'done', 'done', 'done', 'current', 'pending'])
  assert.deepEqual(states(answer({ status: 'GRAPH_UPDATED', context_status: 'COMPLETED', ingestion_status: 'INGESTION_COMPLETED' })), ['done', 'done', 'done', 'done', 'done', 'done'])
  assert.deepEqual(states(answer({ status: 'FAILED', ingestion_status: 'FAILED' })), ['done', 'done', 'failed', 'pending', 'pending', 'pending'])
  assert.deepEqual(states(answer({ status: 'FAILED', ingestion_status: 'INGESTION_COMPLETED', context_status: 'FAILED' })), ['done', 'done', 'done', 'failed', 'pending', 'pending'])
})

test('the graph is marked out of date when extraction completes, not when the Document node first appears', () => {
  const extracting = answer({ status: 'CONTEXT_EXTRACTING', context_status: 'EXTRACTING' })
  const completed = answer({ status: 'GRAPH_UPDATED', context_status: 'COMPLETED' })
  assert.equal(graphJustUpdated(answer({ context_status: 'PROCESSING' }), extracting), false)
  assert.equal(graphJustUpdated(extracting, completed), true)
})
