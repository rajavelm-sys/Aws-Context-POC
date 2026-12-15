import { useEffect, useRef } from 'react'
import { ArrowUpRight, MessagesSquare, Trash2 } from 'lucide-react'
import { SUGGESTED_QUESTIONS } from '../chat/suggestions.js'
import { useChat } from '../chat/chatContext.js'
import Composer from '../components/assistant/Composer.jsx'
import Message, { PendingMessage } from '../components/assistant/Message.jsx'
import PageHeader from '../components/ui/PageHeader.jsx'
import { usePageTitle } from '../hooks/usePageTitle.js'
import './assistant.css'

/** The suggested questions. `grid` = big cards on the empty screen, `compact` = one scrollable row above the input. */
function Suggestions({ onPick, disabled, variant }) {
  return (
    <div className={`suggestions suggestions-${variant}`}>
      {SUGGESTED_QUESTIONS.map((question) => (
        <button key={question} type="button" className="chip" onClick={() => onPick(question)} disabled={disabled}>
          <span>{question}</span>
          {variant === 'grid' && <ArrowUpRight size={16} aria-hidden="true" />}
        </button>
      ))}
    </div>
  )
}

export default function AssistantPage() {
  usePageTitle('AI Assistant')
  const { messages, pending, ask, retry, clear } = useChat()
  const end = useRef(null)
  const empty = messages.length === 0 && !pending

  // Keep the newest message in view.
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, pending])

  return (
    <div className="page assistant-page">
      <PageHeader
        title="AI Assistant"
        description="Ask questions in plain language. Every answer lists the documents it came from."
        actions={
          !empty && (
            <button type="button" className="btn" onClick={clear}>
              <Trash2 size={16} aria-hidden="true" /> New chat
            </button>
          )
        }
      />

      <section className="card chat" aria-label="Conversation">
        <div className="chat-log" role="log" aria-live="polite" aria-relevant="additions">
          <div className="chat-thread">
            {empty && (
              <div className="chat-welcome">
                <span className="chat-welcome-icon" aria-hidden="true">
                  <MessagesSquare size={26} />
                </span>
                <h2>What would you like to know?</h2>
                <p className="muted">Pick a question to start, or type your own below.</p>
                <Suggestions onPick={ask} disabled={pending} variant="grid" />
              </div>
            )}
            {messages.map((message) => (
              <Message key={message.id} message={message} disabled={pending} onRetry={() => retry(message.id, message.question)} />
            ))}
            {pending && <PendingMessage />}
            <div ref={end} />
          </div>
        </div>

        <div className="chat-footer">
          <div className="chat-footer-inner">
            {!empty && (
              <div className="suggestion-strip" role="group" aria-label="Suggested questions">
                <Suggestions onPick={ask} disabled={pending} variant="compact" />
              </div>
            )}
            <Composer onSend={ask} busy={pending} />
          </div>
        </div>
      </section>
    </div>
  )
}
