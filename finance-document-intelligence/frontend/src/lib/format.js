// Small, pure formatting helpers shared by every screen. No React, no browser globals,
// so they can be unit tested with Node's built-in test runner (npm test).

export const DASH = '\u2014'

function toDate(value) {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatBytes(bytes) {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return DASH
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let value = bytes / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(value >= 100 ? 0 : 1)} ${units[unit]}`
}

export function formatDateTime(value, locale) {
  const date = toDate(value)
  if (!date) return DASH
  return new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

export function formatDate(value, locale) {
  const date = toDate(value)
  if (!date) return DASH
  return new Intl.DateTimeFormat(locale, { dateStyle: 'medium' }).format(date)
}

export function formatTime(value, locale) {
  const date = toDate(value)
  if (!date) return DASH
  return new Intl.DateTimeFormat(locale, { timeStyle: 'medium' }).format(date)
}

export function formatNumber(value, locale) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return DASH
  return new Intl.NumberFormat(locale).format(value)
}

export function formatCurrency(value, currency, locale) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return DASH
  try {
    return new Intl.NumberFormat(locale, { style: 'currency', currency }).format(value)
  } catch {
    // Not a currency code Intl understands: show the number and the unit as given.
    return `${formatNumber(value, locale)} ${currency}`
  }
}

const CURRENCY_CODE = /^[A-Z]{3}$/

/**
 * Turn a backend Metric ({ status, value, unit, reason }) into display text.
 * A metric that is not "available" is never shown as 0: the caller gets the reason instead.
 */
export function describeMetric(metric, locale) {
  const usable =
    metric && metric.status === 'available' && typeof metric.value === 'number' && Number.isFinite(metric.value)
  if (!usable) {
    return { available: false, text: null, caption: null, reason: metric?.reason || 'This figure is not available.' }
  }
  if (metric.unit && CURRENCY_CODE.test(metric.unit)) {
    return { available: true, text: formatCurrency(metric.value, metric.unit, locale), caption: metric.unit, reason: null }
  }
  return { available: true, text: formatNumber(metric.value, locale), caption: metric.unit || null, reason: null }
}

/** 'payment_policies' -> 'Payment Policies' */
export function prettyLabel(slug) {
  if (slug === null || slug === undefined || slug === '') return DASH
  return String(slug)
    .replace(/[_-]+/g, ' ')
    .trim()
    .replace(/\s+/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
}

/** The last readable segment of an identifier, for labels of entities that have no name. */
export function shortId(id, length = 8) {
  const text = String(id ?? '')
  const tail = text.split(/[:/#]/).filter(Boolean).pop() || text
  return tail.slice(0, length)
}

export function truncate(text, max) {
  const value = String(text ?? '')
  return value.length > max ? `${value.slice(0, Math.max(0, max - 1)).trimEnd()}\u2026` : value
}

export function pluralize(count, singular, plural = `${singular}s`) {
  return `${count} ${count === 1 ? singular : plural}`
}
