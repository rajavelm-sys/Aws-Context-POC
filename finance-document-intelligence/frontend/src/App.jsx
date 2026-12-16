import { lazy } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import AppLayout from './components/layout/AppLayout.jsx'
import CompareRedirect from './pages/CompareRedirect.jsx'
import NotFoundPage from './pages/NotFoundPage.jsx'

// Each screen is its own chunk, so the first page load does not include React Flow or Recharts.
const OverviewPage = lazy(() => import('./pages/OverviewPage.jsx'))
const DocumentsPage = lazy(() => import('./pages/DocumentsPage.jsx'))
const AssistantPage = lazy(() => import('./pages/AssistantPage.jsx'))
const GraphPage = lazy(() => import('./pages/GraphPage.jsx'))

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<Navigate to="/overview" replace />} />
        <Route path="overview" element={<OverviewPage />} />
        <Route path="documents" element={<DocumentsPage />} />
        <Route path="assistant" element={<AssistantPage />} />
        <Route path="compare" element={<CompareRedirect />} />
        <Route path="graph" element={<GraphPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  )
}
