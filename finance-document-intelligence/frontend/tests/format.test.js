import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  DASH,
  describeMetric,
  formatBytes,
  formatCurrency,
  formatDate,
  formatDateTime,
  formatNumber,
  pluralize,
  prettyLabel,
  shortId,
  truncate,
} from '../src/lib/format.js'

test('bytes use 1024 steps and sensible precision', () => {
  assert.equal(formatBytes(0), '0 B')
  assert.equal(formatBytes(2767), '2.7 KB')
  assert.equal(formatBytes(1023), '1023 B')
  assert.equal(formatBytes(1024), '1.0 KB')
  assert.equal(formatBytes(1024 * 1024 * 5), '5.0 MB')
  assert.equal(formatBytes(150 * 1024), '150 KB')
  assert.equal(formatBytes(1024 ** 5), '1024 TB')
})

test('bytes that are not a usable number show a dash, never "NaN B"', () => {
  for (const value of [null, undefined, NaN, -1, '12', Infinity]) assert.equal(formatBytes(value), DASH)
})

test('dates: invalid or missing values show a dash', () => {
  for (const value of [null, undefined, '', 'not a date']) {
    assert.equal(formatDate(value), DASH)
    assert.equal(formatDateTime(value), DASH)
  }
  assert.match(formatDateTime('2026-12-09T06:56:02Z', 'en-US'), /2026/)
  assert.match(formatDate('2026-12-09T06:56:02Z', 'en-US'), /Dec/)
})

test('numbers and currency', () => {
  assert.equal(formatNumber(12, 'en-US'), '12')
  assert.equal(formatNumber(1234567, 'en-US'), '1,234,567')
  assert.equal(formatNumber(NaN), DASH)
  assert.equal(formatCurrency(17200, 'USD', 'en-US'), '$17,200.00')
  assert.equal(formatCurrency(17200, 'ZZZZ', 'en-US'), '17,200 ZZZZ') // not a currency code Intl accepts
  assert.equal(formatCurrency('17200', 'USD', 'en-US'), DASH)
})

test('an available metric is formatted with its unit', () => {
  const count = describeMetric({ status: 'available', value: 12, unit: 'documents', reason: null }, 'en-US')
  assert.deepEqual(count, { available: true, text: '12', caption: 'documents', reason: null })
  const money = describeMetric({ status: 'available', value: 17200, unit: 'USD', reason: null }, 'en-US')
  assert.equal(money.text, '$17,200.00')
  assert.equal(money.caption, 'USD')
})

test('a zero is shown as 0 when the metric is available', () => {
  const zero = describeMetric({ status: 'available', value: 0, unit: 'USD', reason: null }, 'en-US')
  assert.equal(zero.available, true)
  assert.equal(zero.text, '$0.00')
})

test('an unavailable metric is never shown as a number, and keeps its reason', () => {
  const metric = describeMetric({ status: 'unavailable', value: null, unit: 'USD', reason: 'Two invoices share a number.' }, 'en-US')
  assert.deepEqual(metric, { available: false, text: null, caption: null, reason: 'Two invoices share a number.' })
})

test('a metric that claims to be available but has no number is treated as unavailable', () => {
  for (const bad of [{ status: 'available', value: null }, { status: 'available', value: 'x' }, { status: 'available' }, null, undefined]) {
    const metric = describeMetric(bad, 'en-US')
    assert.equal(metric.available, false)
    assert.equal(metric.text, null)
    assert.ok(metric.reason)
  }
})

test('category slugs become readable labels', () => {
  assert.equal(prettyLabel('payment_policies'), 'Payment Policies')
  assert.equal(prettyLabel('invoices'), 'Invoices')
  assert.equal(prettyLabel('some-new  category'), 'Some New Category')
  assert.equal(prettyLabel(''), DASH)
  assert.equal(prettyLabel(null), DASH)
})

test('short ids use the last segment', () => {
  assert.equal(shortId('canonical:3cc86d14bb839d73e90db772c99807b8'), '3cc86d14')
  assert.equal(shortId('https://ontology.example/api:Finance-Agent#7d8739f5'), '7d8739f5')
  assert.equal(shortId('plain'), 'plain')
  assert.equal(shortId(null), '')
})

test('truncate and pluralize', () => {
  assert.equal(truncate('short', 10), 'short')
  assert.equal(truncate('a very long sentence indeed', 10).length, 10)
  assert.ok(truncate('a very long sentence indeed', 10).endsWith('\u2026'))
  assert.equal(pluralize(1, 'document'), '1 document')
  assert.equal(pluralize(0, 'document'), '0 documents')
  assert.equal(pluralize(2, 'policy', 'policies'), '2 policies')
})
