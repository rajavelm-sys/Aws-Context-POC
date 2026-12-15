import { Link } from 'react-router-dom'
import { CircleHelp } from 'lucide-react'
import EmptyState from '../components/ui/EmptyState.jsx'
import { usePageTitle } from '../hooks/usePageTitle.js'

export default function NotFoundPage() {
  usePageTitle('Page not found')
  return (
    <div className="page">
      <section className="card">
        <EmptyState
          icon={CircleHelp}
          title="Page not found"
          action={
            <Link to="/overview" className="btn">
              Go to the overview
            </Link>
          }
        >
          There is no screen at this address.
        </EmptyState>
      </section>
    </div>
  )
}
