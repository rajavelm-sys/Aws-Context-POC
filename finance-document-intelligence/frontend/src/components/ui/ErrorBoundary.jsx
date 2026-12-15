import { Component } from 'react'
import { CircleAlert } from 'lucide-react'

/**
 * Catches a crash while drawing a screen (for example an answer in an unexpected shape) and
 * shows a message instead of a blank page. Give it a `key` that changes with the route so
 * that moving to another screen clears the error.
 */
export default class ErrorBoundary extends Component {
  state = { error: null }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    console.error('This screen failed to draw:', error, info?.componentStack)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="card">
        <div className="state state-error" role="alert">
          <CircleAlert size={34} aria-hidden="true" />
          <h2>This screen could not be displayed</h2>
          <p>The data arrived, but the page failed while drawing it. Try again, or reload the page.</p>
          <p className="detail muted">{String(this.state.error?.message || this.state.error)}</p>
          <button type="button" className="btn" onClick={() => this.setState({ error: null })}>
            Try again
          </button>
        </div>
      </div>
    )
  }
}
