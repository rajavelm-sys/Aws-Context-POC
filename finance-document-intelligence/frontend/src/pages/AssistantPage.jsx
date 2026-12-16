import { useEffect, useRef } from 'react'
import { MessagesSquare, Plus } from 'lucide-react'
import { errorHint, errorTitle } from '../api/errors.js'
import { SUGGESTED_QUESTIONS } from '../chat/suggestions.js'
import { useComparison } from '../chat/useComparison.js'
import CompareComposer from '../components/compare/CompareComposer.jsx'
import ResultCard from '../components/compare/ResultCard.jsx'
import RunStats from '../components/compare/RunStats.jsx'
import Banner from '../components/ui/Banner.jsx'
import ErrorState from '../components/ui/ErrorState.jsx'
import LoadingState from '../components/ui/LoadingState.jsx'
import PageHeader from '../components/ui/PageHeader.jsx'
import { usePageTitle } from '../hooks/usePageTitle.js'
import { PIPELINES, PIPELINE_LABELS } from '../lib/comparison.js'
import { formatDateTime, truncate } from '../lib/format.js'
import './assistant.css'
import './compare.css'

const TONES = { knowledge_base: 'kb', aws_context: 'ctx' }

/**
 * One exchange: the question as a right-aligned bubble, then the two answers below it in two equal panels (stacked on a narrow
 * screen). Each panel depends only on its own system: one can still be working, or have failed, while the other is shown.
 */
function Exchange({ question, results, pending, failure, children }) {
  return (
    <section className="exchange" aria-label={`Question: ${truncate(question, 80)}`}>
      <div className="msg msg-user">
        <div className="bubble bubble-user">{question}</div>
      </div>
      {failure && (
        <Banner tone="danger" title={errorTitle(failure)}>
          <p>{failure.message}</p>
          {errorHint(failure) && <p>{errorHint(failure)}</p>}
        </Banner>
      )}
      <div className="turn-results">
        {PIPELINES.map((pipeline) => (
          <ResultCard
            key={pipeline}
            label={PIPELINE_LABELS[pipeline]}
            tone={TONES[pipeline]}
            result={results[pipeline]}
            pending={pending && !failure && !results[pipeline]}
          />
        ))}
      </div>
      {children}
    </section>
  )
}

export default function AssistantPage() {
  usePageTitle('AI Assistant')
  const chat = useComparison()
  const { turns, live, pending, loading, loadError, conversationId } = chat
  const end = useRef(null)
  const empty = turns.length === 0 && !live && !loading

  // Keep the newest exchange in view while answers arrive.
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [turns.length, live?.turnId, pending])

  return (
    <div className="page assistant-page">
      <PageHeader
        title="AI Assistant"
        description="Ask one question and compare responses from AWS Knowledge Base and AWS Context."
        actions={
          <>
            {chat.conversations.length > 0 && (
              <label className="compare-picker">
                <span className="sr-only">Open a saved conversation</span>
                <select className="field" value={conversationId ?? ''} onChange={(event) => chat.open(event.target.value || null)} disabled={pending}>
                  {!chat.conversations.some((c) => c.conversation_id === conversationId) && <option value="">Open a saved conversation</option>}
                  {chat.conversations.map((c) => (
                    <option key={c.conversation_id} value={c.conversation_id}>
                      {truncate(c.title, 48)} ({c.turn_count}) {formatDateTime(c.updated_at)}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <button type="button" className="btn btn-primary" onClick={chat.newChat} disabled={pending || (turns.length === 0 && !live)}>
              <Plus size={16} aria-hidden="true" /> New conversation
            </button>
          </>
        }
      />

      <section className="card chat-shell" aria-label="Chat with AWS Knowledge Base and AWS Context">
        <RunStats turns={turns} />
        <div className="chat-scroll" role="log" aria-live="polite" aria-relevant="additions">
          <div className="chat-column">
            {loading && <LoadingState>Loading the saved conversation...</LoadingState>}
            {loadError && (
              <ErrorState
                compact
                error={loadError}
                title={loadError.code === 'not_found' ? 'This conversation no longer exists' : undefined}
                onRetry={loadError.code === 'not_found' ? chat.newChat : undefined}
              />
            )}
            {empty && !loadError && (
              <div className="chat-welcome">
                <span className="chat-welcome-icon" aria-hidden="true">
                  <MessagesSquare size={26} />
                </span>
                <h2>What would you like to know?</h2>
                <p className="muted">Each question goes to AWS Knowledge Base and AWS Context. Follow-up questions work in both.</p>
                <div className="suggestions suggestions-grid">
                  {SUGGESTED_QUESTIONS.map((question) => (
                    <button key={question} type="button" className="chip" onClick={() => chat.ask(question)} disabled={pending}>
                      <span>{question}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
            {turns.map((turn) => (
              <Exchange key={turn.turn_id} question={turn.question} results={{ knowledge_base: turn.knowledge_base, aws_context: turn.aws_context }} />
            ))}
            {live && (
              <Exchange question={live.question} results={live.results} pending={pending} failure={live.failure}>
                {live.failure && (
                  <div className="turn-actions">
                    {live.turnId && (
                      <button type="button" className="btn btn-sm" onClick={chat.reloadConversation}>
                        Reload the saved conversation
                      </button>
                    )}
                    <button type="button" className="btn btn-sm" onClick={chat.dismissLive}>
                      Dismiss
                    </button>
                  </div>
                )}
              </Exchange>
            )}
            <div ref={end} />
          </div>
        </div>
        <div className="chat-dock">
          <div className="chat-dock-inner">
            <CompareComposer onSend={chat.ask} busy={pending} />
          </div>
        </div>
      </section>
    </div>
  )
}
