import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Bell, ChevronDown, GraduationCap, LayoutDashboard, LogOut, MailWarning, Menu as MenuIcon, PackageOpen, PackageSearch, Plus, Search, ShieldCheck, UserRound, X } from 'lucide-react'
import { Link, loginHref, navigate, useLocation } from '../../lib/router'
import { useApp } from '../../state/AppState'
import { Avatar } from '../ui/Badges'
import { IconButton } from '../ui/Button'
import { useFocusTrap } from '../ui/Modal'
import { Brand } from './Brand'
import { Menu } from './Menu'

type NavLink = { to: string; label: string; match: (path: string) => boolean }

export function Navbar() {
  const { user, unreadCount, signOut, sessionLoading } = useApp()
  const { pathname } = useLocation()
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  const drawer = useRef<HTMLDivElement>(null)
  const closeDrawer = () => setDrawerOpen(false)
  useFocusTrap(drawerOpen, drawer, closeDrawer)

  useEffect(() => { setDrawerOpen(false) }, [pathname])
  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8)
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])
  useEffect(() => {
    const wide = window.matchMedia('(min-width: 960px)')
    const onChange = () => { if (wide.matches) setDrawerOpen(false) }
    wide.addEventListener('change', onChange)
    return () => wide.removeEventListener('change', onChange)
  }, [])

  const verified = Boolean(user?.email_verified)
  const links: NavLink[] = [
    { to: '/browse', label: 'Browse', match: p => p === '/browse' || p.startsWith('/items/') },
    ...(verified ? [{ to: '/my', label: 'My activity', match: (p: string) => p === '/my' }] : []),
    ...(verified && user?.is_admin ? [{ to: '/admin', label: 'Admin', match: (p: string) => p === '/admin' || p.startsWith('/admin/') }] : []),
  ]
  const activityLabel = unreadCount ? `Notifications, ${unreadCount} unread` : 'Notifications'
  const handleSignOut = () => { signOut(); navigate('/') }

  return (
    <header className={`navbar ${scrolled ? 'navbar-scrolled' : ''}`}>
      <div className="navbar-inner container">
        <Brand />
        <nav className="nav-links" aria-label="Main">
          {links.map(link => (
            <Link key={link.to} to={link.to} className="nav-link" aria-current={link.match(pathname) ? 'page' : undefined}>{link.label}</Link>
          ))}
        </nav>

        <div className="nav-actions">
          <Menu label="Report an item" triggerClassName="btn btn-primary btn-sm nav-report" trigger={<><Plus size={16} aria-hidden="true" /><span>Report</span><ChevronDown size={14} aria-hidden="true" /></>}>
            {close => (
              <>
                <Link to="/report/lost" className="menu-item" onClick={close}><Search size={16} aria-hidden="true" /><span><b>I lost something</b><small>Get matched with found items</small></span></Link>
                <Link to="/report/found" className="menu-item" onClick={close}><PackageOpen size={16} aria-hidden="true" /><span><b>I found something</b><small>Help it get back to its owner</small></span></Link>
              </>
            )}
          </Menu>

          {user && !verified && (
            <Link to="/verify-email" className="pill pill-unverified nav-unverified" title="Verify your college email">
              <MailWarning size={14} aria-hidden="true" />Unverified
            </Link>
          )}

          {verified && (
            <Link to="/notifications" className="icon-button nav-bell" aria-label={activityLabel} title="Notifications" aria-current={pathname === '/notifications' ? 'page' : undefined}>
              <Bell size={19} aria-hidden="true" />
              {unreadCount > 0 && <span className="bell-count" aria-hidden="true">{unreadCount > 9 ? '9+' : unreadCount}</span>}
            </Link>
          )}

          {user && (
            <span className="pill pill-neutral nav-college nav-desktop-only" title="Your college">
              <GraduationCap size={14} aria-hidden="true" />{user.college.name}
            </span>
          )}

          {user ? (
            <div className="nav-desktop-only">
              <Menu label={`Account menu for ${user.name}`} triggerClassName="avatar-trigger" trigger={<><Avatar name={user.name} /><ChevronDown size={14} aria-hidden="true" /></>}>
                {close => (
                  <>
                    <div className="menu-account">
                      <b>{user.name}</b>
                      <span>{user.email}</span>
                      <span>{user.college.name}</span>
                      {verified
                        ? <span className="menu-verified"><ShieldCheck size={14} aria-hidden="true" />Verified college email</span>
                        : <Link to="/verify-email" className="pill pill-unverified" onClick={close}>Unverified — verify your email</Link>}
                      {user.is_admin && <span className="pill pill-neutral">College admin</span>}
                    </div>
                    {verified && <Link to="/my" className="menu-item" onClick={close}><PackageSearch size={16} aria-hidden="true" /><span>My reports and claims</span></Link>}
                    {verified && <Link to="/notifications" className="menu-item" onClick={close}><Bell size={16} aria-hidden="true" /><span>Notifications</span></Link>}
                    {verified && user.is_admin && <Link to="/admin" className="menu-item" onClick={close}><LayoutDashboard size={16} aria-hidden="true" /><span>Admin dashboard</span></Link>}
                    <button type="button" className="menu-item menu-danger" onClick={() => { close(); handleSignOut() }}><LogOut size={16} aria-hidden="true" /><span>Sign out</span></button>
                  </>
                )}
              </Menu>
            </div>
          ) : !sessionLoading && (
            <div className="nav-desktop-only nav-auth">
              <Link to={loginHref()} className="nav-link">Sign in</Link>
            </div>
          )}

          <IconButton label="Open menu" className="nav-burger" aria-expanded={drawerOpen} aria-controls="mobile-drawer" onClick={() => setDrawerOpen(true)}>
            <MenuIcon size={21} />
          </IconButton>
        </div>
      </div>

      {/* Portalled: the navbar's backdrop-filter would otherwise trap position:fixed children. */}
      {drawerOpen && createPortal(
        <div className="drawer-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) closeDrawer() }}>
          <div ref={drawer} id="mobile-drawer" className="drawer" role="dialog" aria-modal="true" aria-label="Menu" tabIndex={-1}>
            <div className="drawer-head">
              <Brand onNavigate={closeDrawer} />
              <IconButton label="Close menu" onClick={closeDrawer}><X size={20} /></IconButton>
            </div>
            <div className="drawer-report">
              <Link to="/report/lost" className="btn btn-primary btn-md btn-block"><Search size={16} aria-hidden="true" /><span>Report lost item</span></Link>
              <Link to="/report/found" className="btn btn-secondary btn-md btn-block"><PackageOpen size={16} aria-hidden="true" /><span>Report found item</span></Link>
            </div>
            <nav aria-label="Mobile" className="drawer-links">
              <Link to="/" className="drawer-link" aria-current={pathname === '/' ? 'page' : undefined}>Home</Link>
              {links.map(link => <Link key={link.to} to={link.to} className="drawer-link" aria-current={link.match(pathname) ? 'page' : undefined}>{link.label}</Link>)}
              {verified && (
                <Link to="/notifications" className="drawer-link" aria-current={pathname === '/notifications' ? 'page' : undefined}>
                  Notifications {unreadCount > 0 && <span className="pill pill-brand">{unreadCount} new</span>}
                </Link>
              )}
            </nav>
            <div className="drawer-account">
              {user ? (
                <>
                  <div className="drawer-user"><Avatar name={user.name} size={36} /><span><b>{user.name}</b><small>{user.email}</small><small>{user.college.name}</small>
                    {verified
                      ? <small className="menu-verified"><ShieldCheck size={13} aria-hidden="true" />Verified college email</small>
                      : <Link to="/verify-email" className="pill pill-unverified">Unverified — verify your email</Link>}</span></div>
                  <button type="button" className="btn btn-ghost btn-md btn-block" onClick={handleSignOut}><LogOut size={16} aria-hidden="true" /><span>Sign out</span></button>
                </>
              ) : (
                <>
                  <Link to={loginHref()} className="btn btn-secondary btn-md btn-block"><UserRound size={16} aria-hidden="true" /><span>Sign in</span></Link>
                  <Link to="/register" className="btn btn-ghost btn-md btn-block"><span>Create an account</span></Link>
                </>
              )}
            </div>
          </div>
        </div>,
        document.body,
      )}
    </header>
  )
}
