import { useCallback, useMemo, useReducer, useRef } from 'react'
import { askAssistant } from '../api/endpoints.js'
import { normalizeError } from '../api/client.js'
import { ChatContext } from './chatContext.js'

/*
 * Keeps the conversation above the router, so it survives moving to another screen and back
 * (for example to open a source document). It lives in memory only: reloading the page starts a
 * new chat, and nothing is written to the browser's storage.
 *
 * The backend has no memory either: every question is answered on its own.
 */

let lastId = 0
const nextId = () => `message-${(lastId += 1)}`

function reducer(state, action) {
  switch (action.type) {
    case 'add':
      return { ...state, messages: [...state.messages, action.message] }
    case 'remove':
      return { ...state, messages: state.messages.filter((message) => message.id !== action.id) }
    case 'pending':
      return { ...state, pending: action.value }
    case 'clear':
      return { messages: [], pending: false }
    default:
      return state
  }
}

export default function ChatProvider({ children }) {
  const [state, dispatch] = useReducer(reducer, { messages: [], pending: false })
  const generation = useRef(0) // bumped by clear(), so an answer that arrives later is ignored
  const busy = useRef(false) // one question at a time

  const run = useCallback(async (question) => {
    const mine = generation.current
    busy.current = true
    dispatch({ type: 'pending', value: true })
    try {
      const response = await askAssistant(question)
      if (generation.current === mine) dispatch({ type: 'add', message: { id: nextId(), role: 'assistant', question, response } })
    } catch (error) {
      if (generation.current === mine) dispatch({ type: 'add', message: { id: nextId(), role: 'error', question, error: normalizeError(error) } })
    } finally {
      if (generation.current === mine) {
        busy.current = false
        dispatch({ type: 'pending', value: false })
      }
    }
  }, [])

  /** Send a question. Returns true when it was sent (so the caller can clear its input). */
  const ask = useCallback(
    (text) => {
      const question = String(text ?? '').trim()
      if (!question || busy.current) return false
      dispatch({ type: 'add', message: { id: nextId(), role: 'user', text: question } })
      run(question)
      return true
    },
    [run],
  )

  /** Send the same question again after a failure, replacing the error message. */
  const retry = useCallback(
    (id, question) => {
      if (busy.current) return
      dispatch({ type: 'remove', id })
      run(question)
    },
    [run],
  )

  const clear = useCallback(() => {
    generation.current += 1
    busy.current = false
    dispatch({ type: 'clear' })
  }, [])

  const value = useMemo(() => ({ messages: state.messages, pending: state.pending, ask, retry, clear }), [state, ask, retry, clear])
  return <ChatContext.Provider value={value}>{children}</ChatContext.Provider>
}
