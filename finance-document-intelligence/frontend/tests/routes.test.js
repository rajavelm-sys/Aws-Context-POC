import assert from 'node:assert/strict'
import { test } from 'node:test'
import { assistantAddressFor } from '../src/lib/routes.js'

test('the old /compare address goes to the AI Assistant and keeps the conversation id', () => {
  assert.equal(assistantAddressFor('?c=0123abcd'), '/assistant?c=0123abcd')
  assert.equal(assistantAddressFor('?new=1'), '/assistant?new=1')
})

test('the redirect adds nothing when there is no query, and never changes the path', () => {
  assert.equal(assistantAddressFor(''), '/assistant')
  assert.equal(assistantAddressFor('?'), '/assistant')
  assert.equal(assistantAddressFor(undefined), '/assistant')
  assert.equal(assistantAddressFor(null), '/assistant')
})
