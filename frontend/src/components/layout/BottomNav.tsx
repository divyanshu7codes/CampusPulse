import { Bell, LayoutGrid, PackageSearch, Plus } from 'lucide-react'
import { Link, useLocation } from '../../lib/router'
import { useApp } from '../../state/AppState'

type Tab = { to: string; label: string; icon: typeof Bell; match: (path: string) => boolean }

/* Shown only below 640px (layout.css). Destinations are the existing routes, so their own gates apply:
 * signed-out visitors see the usual sign-in prompts and unverified members the verification page. */
const TABS: Tab[] = [
  { to: '/browse', label: 'Browse', icon: LayoutGrid, match: path => path === '/browse' || path.startsWith('/items/') },
  { to: '/report', label: 'Report', icon: Plus, match: path => path === '/report' || path.startsWith('/report/') },
  { to: '/my', label: 'My activity', icon: PackageSearch, match: path => path === '/my' || path.startsWith('/my/') },
  { to: '/notifications', label: 'Alerts', icon: Bell, match: path => path === '/notifications' || path.startsWith('/notifications/') },
]

/** Persistent small-screen navigation for the four primary destinations; the drawer keeps the rest. */
export function BottomNav() {
  const { pathname } = useLocation()
  const { user, unreadCount } = useApp()
  const path = pathname.replace(/\/+$/, '') || '/'
  // Same source and rule as the navbar bell: the server count, for verified members only.
  const unread = user?.email_verified ? unreadCount : 0

  return (
    <nav className="bottom-nav" aria-label="Primary">
      <ul>
        {TABS.map(({ to, label, icon: Icon, match }) => {
          const active = match(path)
          const alerts = to === '/notifications' && unread > 0
          return (
            <li key={to}>
              <Link to={to} className="bottom-nav-link" aria-current={active ? 'page' : undefined}
                aria-label={alerts ? `${label}, ${unread} unread` : undefined}>
                <span className="bottom-nav-icon">
                  <Icon size={20} aria-hidden="true" />
                  {alerts && <span className="bottom-nav-count" aria-hidden="true">{unread > 9 ? '9+' : unread}</span>}
                </span>
                <span className="bottom-nav-label">{label}</span>
              </Link>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}
