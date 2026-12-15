import { useCallback, useEffect, useState } from 'react'
import { normalizeError } from '../api/client.js'

/**
 * Load data from the backend and track loading and failure.
 *
 *   const { data, error, loading, reload, version } = useApi(getOverview)
 *   const { data } = useApi(getGraph, fresh)          // one argument, a string/number/boolean
 *   const { data } = useApi(getX, id, { enabled })    // wait until `enabled` is true
 *
 * `load` must be a stable function (the ones in api/endpoints.js are) and `arg` a primitive, so
 * the request only runs again when `reload()` is called or the argument changes.
 * While a reload runs the previous data stays available, so the screen does not flash empty.
 * `version` changes with every finished load; use it as a React key to reset child state.
 */
export function useApi(load, arg, { enabled = true } = {}) {
  const [nonce, setNonce] = useState(0)
  const [result, setResult] = useState({ key: null, data: null, error: null })
  const key = enabled ? `${nonce}:${JSON.stringify(arg ?? null)}` : null

  useEffect(() => {
    if (key === null) return undefined
    let active = true
    Promise.resolve()
      .then(() => load(arg))
      .then(
        (data) => {
          if (active) setResult({ key, data, error: null })
        },
        (error) => {
          if (active) setResult({ key, data: null, error: normalizeError(error) })
        },
      )
    return () => {
      active = false
    }
  }, [key, load, arg])

  const reload = useCallback(() => setNonce((value) => value + 1), [])
  const settled = key !== null && result.key === key
  return {
    data: result.data,
    error: settled ? result.error : null,
    loading: key !== null && !settled,
    version: result.key,
    reload,
  }
}
