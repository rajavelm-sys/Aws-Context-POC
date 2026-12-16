// Addresses of the screens, as pure functions so they can be unit tested.

/** Where the old "/compare" address goes: the AI Assistant, with the same query string (?c=<conversation id> or ?new=1). */
export function assistantAddressFor(search = '') {
  const query = String(search ?? '')
  return `/assistant${query.startsWith('?') && query.length > 1 ? query : ''}`
}
