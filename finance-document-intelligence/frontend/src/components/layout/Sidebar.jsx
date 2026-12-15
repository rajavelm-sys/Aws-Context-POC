import { Files, LayoutDashboard, MessagesSquare, Waypoints, FileSearch } from 'lucide-react'
import { NavLink } from 'react-router-dom'
import StatusChip from './StatusChip.jsx'

const NAV_ITEMS = [
  { to: '/overview', label: 'Overview', icon: LayoutDashboard },
  { to: '/documents', label: 'Documents', icon: Files },
  { to: '/assistant', label: 'AI Assistant', icon: MessagesSquare },
  { to: '/graph', label: 'Knowledge Graph', icon: Waypoints },
]

export default function Sidebar() {
  return (
    <aside className="sidebar">
      <NavLink to="/overview" className="brand" aria-label="Finance Document Intelligence, go to the overview">
        <span className="brand-mark" aria-hidden="true">
          <FileSearch size={20} />
        </span>
        <span className="brand-text">
          <span className="brand-name">Finance Document</span>
          <span className="brand-name">Intelligence</span>
        </span>
      </NavLink>

      <nav className="nav" aria-label="Main">
        {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
          <NavLink key={to} to={to} title={label} className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}>
            <Icon size={19} aria-hidden="true" />
            <span>{label}</span>
          </NavLink>
        ))}
      </nav>

      <div className="sidebar-footer">
        <StatusChip />
      </div>
    </aside>
  )
}
