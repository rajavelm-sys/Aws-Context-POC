import { useEffect, useState } from 'react'
import { Bot, CircleAlert, LoaderCircle, RefreshCw } from 'lucide-react'
import { errorHint, errorTitle, missingPermission } from '../../api/errors.js'
import Markdown from '../markdown/Markdown.jsx'
import Banner from '../ui/Banner.jsx'
import SourceList from './SourceList.jsx'

function Avatar({ tone, children }) {
  return (
    <span className={`avatar avatar-${tone}`} aria-hidden="true">
      {children}
    </span>
  )
}

/** The assistant's side of the conversation: a small avatar, a name, and content that uses the full width. */
function AssistantFrame({ tone = 'bot', icon, pending = false, children }) {
  return (
    <div className="msg msg-assistant" role={pending ? 'status' : undefined}>
      <Avatar tone={tone}>{icon}</Avatar>
      <div className={`bubble bubble-assistant${pending ? ' bubble-pending' : ''}`}>
        <div className="msg-author">Assistant</div>
        {children}
      </div>
    </div>
  )
}

function AssistantAnswer({ response }) {
  const status = response.retrieval_status
  const hasAnswer = typeof response.answer === 'string' && response.answer.trim() !== ''
  return (
    <AssistantFrame icon={<Bot size={16} />}>
      {status === 'answered_without_citations' && (
        <Banner tone="warning" title="Not backed by your documents">
          <p>No document was cited for this answer, so it may come from general knowledge. Check it before relying on it.</p>
          {response.message && <p>{response.message}</p>}
        </Banner>
      )}
      {status === 'no_relevant_information' && (
        <Banner tone="info" title="Nothing relevant found">
          <p>{response.message || 'The available documents do not contain information relevant to this question.'}</p>
        </Banner>
      )}
      {hasAnswer && <Markdown text={response.answer} />}
      <SourceList sources={response.sources} />
    </AssistantFrame>
  )
}

function FailedAnswer({ message, onRetry, disabled }) {
  const { error } = message
  const permission = missingPermission(error)
  const hint = errorHint(error)
  return (
    <AssistantFrame tone="error" icon={<CircleAlert size={16} />}>
      <Banner
        tone="danger"
        title={errorTitle(error)}
        actions={
          <button type="button" className="btn btn-sm" onClick={onRetry} disabled={disabled}>
            <RefreshCw size={14} aria-hidden="true" /> Try again
          </button>
        }
      >
        <p>{error.message}</p>
        {permission && (
          <p>
            Missing permission: <code>{permission}</code>
          </p>
        )}
        {hint && <p>{hint}</p>}
      </Banner>
    </AssistantFrame>
  )
}

/** One entry of the conversation: the user's question, the assistant's answer, or a failure. */
export default function Message({ message, onRetry, disabled }) {
  if (message.role === 'user') {
    return (
      <div className="msg msg-user">
        <div className="bubble bubble-user">{message.text}</div>
      </div>
    )
  }
  if (message.role === 'assistant') return <AssistantAnswer response={message.response} />
  return <FailedAnswer message={message} onRetry={onRetry} disabled={disabled} />
}

/** Shown while the question is being answered. After a while it explains that this can take long. */
export function PendingMessage() {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), 10_000)
    return () => clearTimeout(timer)
  }, [])
  return (
    <AssistantFrame icon={<Bot size={16} />} pending>
      <span className="pending-line">
        <LoaderCircle size={18} className="spin" aria-hidden="true" /> Searching your documents...
      </span>
      {slow && <span className="muted small">Still working. Some questions take up to a minute.</span>}
    </AssistantFrame>
  )
}
