import { Suspense } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import ErrorBoundary from '../ui/ErrorBoundary.jsx'
import LoadingState from '../ui/LoadingState.jsx'
import Sidebar from './Sidebar.jsx'

/** The frame around every screen: navy sidebar on the left, the routed screen on the right. */
export default function AppLayout() {
  const { pathname } = useLocation()
  return (
    <div className="app-shell">
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <Sidebar />
      <main id="main" className="main" tabIndex={-1}>
        <ErrorBoundary key={pathname}>
          <Suspense fallback={<LoadingState>Loading...</LoadingState>}>
            <Outlet />
          </Suspense>
        </ErrorBoundary>
      </main>
    </div>
  )
}
