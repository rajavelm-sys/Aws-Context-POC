/**
 * True only for an absolute http or https address with no spaces or control characters.
 *
 * The preview link comes from our own backend and is a presigned S3 URL, so this should always hold.
 * It is checked anyway before the link is put into an iframe or an <a href>: a `javascript:` or
 * `data:` address there would run code, and "should always hold" is not a reason to skip the check.
 */
export function isWebUrl(value) {
  if (typeof value !== 'string' || value.length === 0 || value.length > 8192) return false
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i)
    if (code <= 0x20 || code === 0x7f) return false
  }
  try {
    const url = new URL(value)
    return (url.protocol === 'https:' || url.protocol === 'http:') && url.hostname !== ''
  } catch {
    return false
  }
}
