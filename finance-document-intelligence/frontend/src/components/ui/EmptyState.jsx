import { Inbox } from 'lucide-react'

/** Nothing to show, and why. `icon` is a lucide component. */
export default function EmptyState({ icon: Icon = Inbox, title, children, action }) {
  return (
    <div className="state">
      <Icon size={34} aria-hidden="true" />
      <h2>{title}</h2>
      {children && <p>{children}</p>}
      {action}
    </div>
  )
}
