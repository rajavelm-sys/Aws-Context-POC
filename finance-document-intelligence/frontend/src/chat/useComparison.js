import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { normalizeError } from '../api/client.js'
import {
  getComparisonConversation,
  getComparisonConversations,
  streamComparison,
} from '../api/endpoints.js'
import { useApi } from '../hooks/useApi.js'
import { applyStreamEvent, startLive } from '../lib/comparison.js'

/*
 * State of the comparison screen.
 *
 * The conversation itself lives in the backend database; nothing is written to browser storage (the project forbids it).
 * The open conversation is named by the address (?c=...), so a reload opens the same one and loads every turn and both
 * result panels from the server. Opening the screen without an id opens the most recently updated saved conversation
 * ("?new=1" starts an empty one). Turns added or rated in this session are kept here only until the next load.
 */

/** Errors thrown by streamComparison are already { status, code, message, details }; anything else is converted. */
const toFailure = (error) => (error && typeof error === 'object' && !(error instanceof Error) && 'code' in error ? error : normalizeError(error))

export function useComparison() {
  const [params, setParams] = useSearchParams()
  const urlId = params.get('c')
  const startNew = params.has('new')
  const conversationList = useApi(getComparisonConversations)
  const latestId = conversationList.data?.conversations?.[0]?.conversation_id ?? null
  const conversationId = urlId || (startNew ? null : latestId)
  // Without an id in the address, the screen has to wait for the list before it knows whether there is a conversation.
  const resolving = !urlId && !startNew && conversationList.loading

  // Turns changed in this session for one conversation. They replace the loaded copy until the conversation is opened again.
  const [local, setLocal] = useState({ id: null, turns: [] })
  const [live, setLive] = useState(null)
  const [pending, setPending] = useState(false)
  const busy = useRef(false)

  useEffect(() => {
    if (conversationId && !urlId) setParams({ c: conversationId }, { replace: true })
  }, [conversationId, urlId, setParams])

  const hasLocal = local.id === conversationId
  const loaded = useApi(getComparisonConversation, conversationId, { enabled: Boolean(conversationId) && !hasLocal })
  const reloadConversations = conversationList.reload

  // useApi keeps the last answer while another one loads; only a conversation that is the open one may be shown.
  const loadedTurns = loaded.data?.conversation_id === conversationId ? loaded.data.turns : null
  const turns = useMemo(() => (hasLocal ? local.turns : (loadedTurns ?? [])), [hasLocal, local.turns, loadedTurns])
  // The latest turns, for the callbacks below (they run after a render, never during one).
  const turnsRef = useRef(turns)
  useEffect(() => {
    turnsRef.current = turns
  }, [turns])

  const open = useCallback(
    (id) => {
      setLive(null)
      setParams(id ? { c: id } : { new: '1' })
    },
    [setParams],
  )

  const newChat = useCallback(() => {
    setLive(null)
    setParams({ new: '1' })
  }, [setParams])

  /** Send a question to both pipelines. Returns true when it was sent (so the caller can clear its input). */
  const ask = useCallback(
    async (text) => {
      const question = String(text ?? '').trim()
      if (!question || busy.current) return false
      busy.current = true
      setPending(true)
      let current = startLive(question)
      setLive(current)
      try {
        await streamComparison(question, conversationId, {
          onEvent: (event) => {
            current = applyStreamEvent(current, event)
            setLive(current)
          },
        })
        if (current.turn) {
          const id = current.turn.conversation_id
          setLocal({ id, turns: [...turnsRef.current, current.turn] })
          setParams({ c: id }, { replace: true })
          setLive(null)
          reloadConversations()
        } else if (!current.failure) {
          setLive({ ...current, failure: { status: null, code: 'stream_ended', message: 'The answer stream ended before the comparison was complete.', details: {} } })
        }
      } catch (error) {
        setLive({ ...current, failure: toFailure(error) })
      } finally {
        busy.current = false
        setPending(false)
      }
      return true
    },
    [conversationId, setParams, reloadConversations],
  )

  /** Load the conversation from the database again, for example after a connection problem during a question. */
  const reloadConversation = useCallback(async () => {
    if (!conversationId) return
    const conversation = await getComparisonConversation(conversationId)
    setLocal({ id: conversation.conversation_id, turns: conversation.turns })
    setLive(null)
  }, [conversationId])

  return {
    conversationId,
    turns,
    live,
    pending,
    loading: loaded.loading || resolving,
    loadError: loaded.error,
    conversations: conversationList.data?.conversations ?? [],
    ask,
    newChat,
    open,
    reloadConversation,
    dismissLive: () => setLive(null),
  }
}
