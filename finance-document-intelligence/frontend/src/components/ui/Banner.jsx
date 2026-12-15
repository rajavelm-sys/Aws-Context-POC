import { CircleAlert, Info, TriangleAlert } from 'lucide-react'

const ICONS = { info: Info, warning: TriangleAlert, danger: CircleAlert }

/** A message in a coloured box. `tone` is info, warning or danger. */
export default function Banner({ tone = 'info', title, children, actions }) {
  const Icon = ICONS[tone] || Info
  return (
    <div className={`banner banner-${tone}`} role={tone === 'danger' ? 'alert' : 'status'}>
      <Icon size={18} aria-hidden="true" />
      <div className="banner-body">
        {title && <div className="banner-title">{title}</div>}
        {children}
      </div>
      {actions}
    </div>
  )
}
