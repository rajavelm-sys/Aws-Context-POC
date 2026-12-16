import { PIPELINES, PIPELINE_LABELS, describeRuns, formatMs } from '../../lib/comparison.js'

/**
 * A slim technical summary of the open conversation: how many questions were asked, and for each system how many calls
 * succeeded and failed and the mean response time of the successful ones. It scores nothing and names no winner.
 */
export default function RunStats({ turns }) {
  if (turns.length === 0) return null
  const { questions, systems } = describeRuns(turns)
  return (
    <div className="run-stats" role="group" aria-label="Conversation statistics">
      <span className="run-stat-total">
        <strong>{questions}</strong> {questions === 1 ? 'question' : 'questions'}
      </span>{' '}
      {PIPELINES.map((pipeline) => {
        const stats = systems[pipeline]
        return (
          <span key={pipeline} className={`run-stat run-stat-${pipeline === 'knowledge_base' ? 'kb' : 'ctx'}`}>
            <span className="run-stat-name">{PIPELINE_LABELS[pipeline]}</span>{' '}
            <span>
              <strong>{stats.successful}</strong> successful
            </span>{' '}
            <span>
              <strong>{stats.failed}</strong> failed
            </span>{' '}
            <span title="Mean response time of the successful calls">
              avg <strong>{formatMs(stats.meanMs)}</strong>
            </span>{' '}
          </span>
        )
      })}
    </div>
  )
}
