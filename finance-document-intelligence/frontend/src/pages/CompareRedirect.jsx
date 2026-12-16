import { Navigate, useLocation } from 'react-router-dom'
import { assistantAddressFor } from '../lib/routes.js'

/** The old /compare address. Everything after the path (?c=conversation, ?new=1) is kept, so saved links still open the same conversation. */
export default function CompareRedirect() {
  const { search } = useLocation()
  return <Navigate to={assistantAddressFor(search)} replace />
}
