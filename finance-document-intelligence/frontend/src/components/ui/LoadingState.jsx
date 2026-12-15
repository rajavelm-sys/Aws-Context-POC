import { LoaderCircle } from 'lucide-react'

/** A spinner with a sentence that says what is being loaded. Announced politely to screen readers. */
export default function LoadingState({ children = 'Loading...' }) {
  return (
    <div className="state-loading" role="status">
      <LoaderCircle size={22} className="spin" aria-hidden="true" />
      <span>{children}</span>
    </div>
  )
}
