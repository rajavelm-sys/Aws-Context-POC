import { useCallback, useEffect, useRef, useState } from 'react'
import { getIngestionStatus } from '../api/endpoints.js'
import { normalizeError } from '../api/client.js'
import { hasChanged, isStatusResponse, nextPollDelay, unexpectedResponseError } from '../lib/ingestionStatus.js'

/**
 * Follow the processing status of one document.
 *
 *   const { data, error, loading, retry } = useIngestionStatus(documentId, { onChange })
 *
 * It asks once, then again after the number of seconds the backend returns in `poll_after_seconds`, and stops when the
 * backend has nothing more to wait for (context COMPLETED or FAILED, ingestion FAILED, or no delay given).
 * After an error it does not keep trying: `retry()` starts again. Changing the document or leaving the screen cancels
 * the timer, and an answer that arrives late is ignored.
 * `onChange(next, previous)` runs when a later answer differs from the one before it.
 */
export function useIngestionStatus(documentId, { onChange } = {}) {
  const [nonce, setNonce] = useState(0)
  const [result, setResult] = useState({ key: null, data: null, error: null })
  const onChangeRef = useRef(onChange)
  useEffect(() => {
    onChangeRef.current = onChange
  })
  const key = documentId ? `${documentId}:${nonce}` : null

  useEffect(() => {
    if (key === null) return undefined
    let active = true
    let timer = null
    let previous = null

    const poll = async () => {
      let data
      try {
        data = await getIngestionStatus(documentId)
        if (!isStatusResponse(data)) throw unexpectedResponseError()
      } catch (error) {
        if (active) setResult({ key, data: null, error: error?.code === 'unexpected_response' ? error : normalizeError(error) })
        return
      }
      if (!active) return
      const before = previous
      previous = data
      setResult({ key, data, error: null })
      if (hasChanged(before, data)) onChangeRef.current?.(data, before)
      const delay = nextPollDelay(data)
      if (delay !== null) timer = setTimeout(poll, delay)
    }
    poll()

    return () => {
      active = false
      if (timer !== null) clearTimeout(timer)
    }
  }, [key, documentId])

  const retry = useCallback(() => setNonce((value) => value + 1), [])
  const settled = key !== null && result.key === key
  return {
    data: settled ? result.data : null,
    error: settled ? result.error : null,
    loading: key !== null && !settled,
    retry,
  }
}
