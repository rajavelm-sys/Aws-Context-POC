import { useEffect, useRef, useState } from 'react'
import { ArrowUp } from 'lucide-react'
import { MAX_QUESTION_LENGTH } from '../../chat/suggestions.js'

/** The question box. Enter sends, Shift+Enter adds a line. `onSend(text)` returns true when it was accepted. */
export default function Composer({ onSend, busy }) {
  const [text, setText] = useState('')
  const input = useRef(null)

  // Grow with the text, up to a limit.
  useEffect(() => {
    const element = input.current
    if (!element) return
    element.style.height = 'auto'
    element.style.height = `${Math.min(element.scrollHeight, 168)}px`
  }, [text])

  const submit = () => {
    if (!busy && onSend(text)) setText('')
  }

  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      <label htmlFor="question" className="sr-only">
        Your question
      </label>
      <div className="composer-box">
        <textarea
          id="question"
          ref={input}
          className="composer-input"
          rows={1}
          maxLength={MAX_QUESTION_LENGTH}
          placeholder="Ask about your finance documents"
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault()
              submit()
            }
          }}
        />
        <button type="submit" className="composer-send" disabled={busy || text.trim() === ''} aria-label="Send question" title="Send (Enter)">
          <ArrowUp size={18} aria-hidden="true" />
        </button>
      </div>
      <p className="composer-hint">
        <span className="hint-keys">Enter to send, Shift+Enter for a new line. </span>
        Each question is answered on its own.
        {text.length >= MAX_QUESTION_LENGTH - 200 && ` ${text.length} of ${MAX_QUESTION_LENGTH} characters.`}
      </p>
    </form>
  )
}
