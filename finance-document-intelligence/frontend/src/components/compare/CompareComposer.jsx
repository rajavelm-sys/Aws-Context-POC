import { useEffect, useRef, useState } from 'react'
import { Send } from 'lucide-react'
import { MAX_QUESTION_LENGTH } from '../../chat/suggestions.js'

/** One question box for both panels. Enter sends, Shift+Enter adds a line. `onSend(text)` returns true when it was accepted. */
export default function CompareComposer({ onSend, busy }) {
  const [text, setText] = useState('')
  const input = useRef(null)

  useEffect(() => {
    const element = input.current
    if (!element) return
    element.style.height = 'auto'
    element.style.height = `${Math.min(element.scrollHeight, 168)}px`
  }, [text])

  const submit = async () => {
    if (busy || text.trim() === '') return
    const question = text
    setText('')
    const sent = await onSend(question)
    if (!sent) setText(question)
  }

  return (
    <form
      className="composer compare-composer"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      <label htmlFor="compare-question" className="sr-only">
        Your question for both systems
      </label>
      <div className="composer-box">
        <textarea
          id="compare-question"
          ref={input}
          className="composer-input"
          rows={1}
          maxLength={MAX_QUESTION_LENGTH}
          placeholder="Ask a question"
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault()
              submit()
            }
          }}
        />
        <button type="submit" className="btn btn-primary compare-send" disabled={busy || text.trim() === ''}>
          <Send size={16} aria-hidden="true" /> {busy ? 'Waiting...' : 'Send to Both'}
        </button>
      </div>
      <p className="composer-hint">
        Enter to send, Shift+Enter for a new line. Both systems get the same question and the earlier questions of this conversation.
        {text.length >= MAX_QUESTION_LENGTH - 200 && ` ${text.length} of ${MAX_QUESTION_LENGTH} characters.`}
      </p>
    </form>
  )
}
