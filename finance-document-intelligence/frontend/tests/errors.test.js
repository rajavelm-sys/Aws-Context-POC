import assert from 'node:assert/strict'
import { test } from 'node:test'
import { errorHint, errorTitle, missingPermission, normalizeError } from '../src/api/errors.js'

const withPayload = (status, error) => ({ response: { status, data: { error } } })

test('the backend error envelope is passed through', () => {
  const error = normalizeError(
    withPayload(403, { code: 'aws_access_denied', message: 'Denied.', details: { operation: 'GetObject', missing_permission: 's3:GetObject' } }),
  )
  assert.deepEqual(error, {
    status: 403,
    code: 'aws_access_denied',
    message: 'Denied.',
    details: { operation: 'GetObject', missing_permission: 's3:GetObject' },
  })
})

test('missing fields in the envelope get safe defaults', () => {
  const error = normalizeError(withPayload(500, {}))
  assert.deepEqual([error.status, error.code, error.details], [500, 'error', {}])
  assert.ok(error.message)
})

test('an HTTP answer that is not our error format still gives a clear error', () => {
  const html = normalizeError({ response: { status: 502, data: '<html>Bad gateway</html>' } })
  assert.equal(html.code, 'http_502')
  assert.match(html.message, /502/)
  const nullBody = normalizeError({ response: { status: 404, data: null } })
  assert.equal(nullBody.code, 'http_404')
})

test('timeouts, including axios ECONNABORTED', () => {
  assert.equal(normalizeError({ code: 'ECONNABORTED' }).code, 'timeout')
  assert.equal(normalizeError({ code: 'ETIMEDOUT' }).code, 'timeout')
})

test('no response at all is reported as the backend being unreachable, with its address', () => {
  const error = normalizeError({ request: {} }, 'http://127.0.0.1:8000')
  assert.equal(error.code, 'network_error')
  assert.match(error.message, /http:\/\/127\.0\.0\.1:8000/)
  assert.doesNotMatch(normalizeError({ request: {} }).message, / at \b/)
})

test('anything else is a client error with its own message', () => {
  assert.deepEqual(normalizeError(new Error('boom')), { status: null, code: 'client_error', message: 'boom', details: {} })
  assert.equal(normalizeError(undefined).code, 'client_error')
  assert.equal(normalizeError(null).message, 'Unexpected error.')
})

test('every backend error code has a title, and unknown codes get a generic one', () => {
  for (const code of [
    'network_error',
    'timeout',
    'aws_credentials_unavailable',
    'aws_access_denied',
    'aws_throttled',
    'aws_timeout',
    'aws_service_error',
    'not_found',
    'validation_error',
    'conflict',
  ]) {
    assert.notEqual(errorTitle({ code }), 'Something went wrong', code)
  }
  assert.equal(errorTitle({ code: 'brand_new' }), 'Something went wrong')
  assert.equal(errorTitle(null), 'Something went wrong')
})

test('hints exist only where there is something useful to say', () => {
  assert.match(errorHint({ code: 'network_error' }), /backend/i)
  assert.match(errorHint({ code: 'aws_credentials_unavailable' }), /sign in/i)
  assert.equal(errorHint({ code: 'validation_error' }), null)
})

test('the missing permission is only returned when the backend named one', () => {
  assert.equal(missingPermission({ details: { missing_permission: 's3:ListBucket' } }), 's3:ListBucket')
  assert.equal(missingPermission({ details: { missing_permission: '' } }), null)
  assert.equal(missingPermission({ details: {} }), null)
  assert.equal(missingPermission(null), null)
})

test('the limits of this application have their own titles, apart from AWS throttling', () => {
  assert.equal(errorTitle({ code: 'rate_limited' }), 'Too many requests')
  assert.equal(errorTitle({ code: 'upload_busy' }), 'Another upload is in progress')
  assert.equal(errorTitle({ code: 'aws_throttled' }), 'AWS is throttling requests')
})

test('the hint for a limit uses the number of seconds the backend gives, and never invents one', () => {
  assert.equal(errorHint({ code: 'rate_limited', details: { retry_after_seconds: 42 } }), 'Wait about 42 seconds, then try again.')
  assert.equal(errorHint({ code: 'upload_busy', details: { retry_after_seconds: 1 } }), 'Wait about 1 second, then try again.')
  for (const bad of [undefined, {}, { retry_after_seconds: 0 }, { retry_after_seconds: -3 }, { retry_after_seconds: '5' }, { retry_after_seconds: 2.5 }]) {
    assert.equal(errorHint({ code: 'rate_limited', details: bad }), 'Wait a moment, then try again.', JSON.stringify(bad))
  }
})

test('refusals for the address, the web site or the client each get a title and a hint', () => {
  for (const code of ['host_not_allowed', 'origin_not_allowed', 'client_not_allowed']) {
    assert.notEqual(errorTitle({ code }), 'Something went wrong', code)
    assert.ok(errorHint({ code }), code)
  }
})

test('a 403 or 429 from the new checks keeps its code and message through normalizeError', () => {
  const refused = normalizeError(withPayload(403, { code: 'origin_not_allowed', message: 'Requests from this web site are not allowed.', details: {} }))
  assert.equal(refused.code, 'origin_not_allowed')
  assert.equal(refused.status, 403)
  const limited = normalizeError(withPayload(429, { code: 'rate_limited', message: 'Too many questions.', details: { retry_after_seconds: 7 } }))
  assert.equal(limited.code, 'rate_limited')
  assert.equal(limited.details.retry_after_seconds, 7)
})
