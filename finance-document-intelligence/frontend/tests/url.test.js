import assert from 'node:assert/strict'
import { test } from 'node:test'
import { isWebUrl } from '../src/lib/url.js'

test('https and http addresses are accepted, including a long signed query string', () => {
  assert.equal(isWebUrl('https://bucket.s3.amazonaws.com/folder/file.pdf'), true)
  assert.equal(isWebUrl('http://localhost:5173/favicon.svg?link=1'), true)
  assert.equal(isWebUrl(`https://b.s3.amazonaws.com/k.pdf?X-Amz-Signature=${'a'.repeat(64)}&X-Amz-Expires=300`), true)
})

test('every other kind of address is refused', () => {
  for (const bad of [
    'javascript:alert(1)',
    'JaVaScRiPt:alert(1)',
    'data:text/html;base64,PHNjcmlwdD4=',
    'vbscript:msgbox(1)',
    'file:///C:/Windows/win.ini',
    'blob:https://example.com/abc',
    'ftp://example.com/file.pdf',
    '//example.com/file.pdf',
    '/relative/file.pdf',
    'file.pdf',
    'https://',
  ]) {
    assert.equal(isWebUrl(bad), false, `should refuse: ${bad}`)
  }
})

test('spaces, tabs, new lines and control characters are refused, even inside an https address', () => {
  for (const bad of ['https://example.com/a b', 'https://example.com/\tx', 'https://example.com/\nx', ' https://example.com/', 'https://example.com/\u0000', 'java\nscript:alert(1)']) {
    assert.equal(isWebUrl(bad), false, JSON.stringify(bad))
  }
})

test('things that are not strings, empty strings and absurdly long strings are refused', () => {
  for (const bad of [undefined, null, 42, {}, [], '', `https://example.com/${'a'.repeat(9000)}`]) {
    assert.equal(isWebUrl(bad), false)
  }
})
