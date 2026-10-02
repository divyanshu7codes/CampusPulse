import { Component, lazy, ReactElement, ReactNode, Suspense, useEffect, useRef } from 'react'
import { BottomNav } from './components/layout/BottomNav'
import { Footer } from './components/layout/Footer'
import { Navbar } from './components/layout/Navbar'
import { OfflineBanner } from './components/layout/OfflineBanner'
import { Alert, LoadingBlock, ToastRegion } from './components/ui/Feedback'
import { matchPath, navigate, useLocation } from './lib/router'
import Auth from './pages/Auth'
import Browse from './pages/Browse'
import ItemDetail from './pages/ItemDetail'
import Landing from './pages/Landing'
import MyActivity from './pages/MyActivity'
import NotFound from './pages/NotFound'
import Notifications from './pages/Notifications'
import Report from './pages/Report'
import VerifyEmail from './pages/VerifyEmail'
import { adminTitle } from './pages/admin/titles'
import { AppStateProvider, useApp } from './state/AppState'

// The admin area (pages + admin.css) is its own chunk: ordinary members never download it.
const AdminArea = lazy(() => import('./pages/admin/AdminArea'))

/** If the admin chunk can't be downloaded (offline, or replaced by a new deploy), say so instead of a blank page. */
class AdminBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    return this.state.failed
      ? <div className="container page page-narrow"><Alert tone="danger" title="The admin area couldn’t load">Check your connection and reload the page.</Alert></div>
      : this.props.children
  }
}

function AdminRoute({ path }: { path: string }) {
  return (
    <AdminBoundary>
      <Suspense fallback={<div className="container page"><LoadingBlock label="Loading admin" /></div>}>
        <AdminArea path={path} />
      </Suspense>
    </AdminBoundary>
  )
}

function resolveRoute(pathname: string): { title: string; element: ReactElement } {
  const path = pathname.replace(/\/+$/, '') || '/'
  if (path === '/') return { title: 'CampusPulse — Lost and found for your campus', element: <Landing /> }
  if (path === '/browse') return { title: 'Browse reports', element: <Browse /> }
  const item = matchPath('/items/:id', path)
  if (item) return { title: 'Report', element: <ItemDetail key={item.id} id={item.id} /> }
  if (path === '/report/lost') return { title: 'Report a lost item', element: <Report kind="lost" /> }
  if (path === '/report/found') return { title: 'Report a found item', element: <Report kind="found" /> }
  if (path === '/report') return { title: 'Report a lost item', element: <Report kind="lost" /> }
  if (path === '/my') return { title: 'My activity', element: <MyActivity /> }
  if (path === '/notifications') return { title: 'Notifications', element: <Notifications /> }
  if (path === '/admin' || path.startsWith('/admin/')) return { title: adminTitle(path), element: <AdminRoute path={path} /> }
  if (path === '/login') return { title: 'Sign in', element: <Auth mode="login" /> }
  if (path === '/register') return { title: 'Create an account', element: <Auth mode="register" /> }
  if (path === '/verify-email') return { title: 'Verify your college email', element: <VerifyEmail /> }
  return { title: 'Page not found', element: <NotFound /> }
}

/** Pages a signed-in but unverified member may open. The API enforces the real rule. */
const UNVERIFIED_ALLOWED = new Set(['/', '/login', '/register', '/verify-email'])

function Shell() {
  const { pathname, hash } = useLocation()
  const { findItem, user, sessionLoading } = useApp()
  const path = pathname.replace(/\/+$/, '') || '/'
  const gated = Boolean(user && !user.email_verified) && !UNVERIFIED_ALLOWED.has(path)
  const route = gated ? { title: 'Verify your college email', element: <VerifyEmail /> } : resolveRoute(pathname)
  const main = useRef<HTMLElement>(null)
  const firstRender = useRef(true)
  const isAuth = pathname === '/login' || pathname === '/register' || pathname === '/verify-email' || gated

  // Unverified members are sent to the verification page instead of campus pages.
  useEffect(() => { if (gated) navigate('/verify-email', { replace: true }) }, [gated])

  // Page title (item pages use the item's name once it's known).
  const itemMatch = matchPath('/items/:id', pathname)
  const itemTitle = itemMatch ? findItem(Number(itemMatch.id))?.title : undefined
  useEffect(() => {
    const title = itemTitle ?? route.title
    document.title = title.startsWith('CampusPulse') ? title : `${title} · CampusPulse`
  }, [route.title, itemTitle])

  // On navigation: scroll to the hash target if any, otherwise to the top, and
  // move focus to <main> so screen readers announce the new page.
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false
      if (hash) requestAnimationFrame(() => document.getElementById(hash.slice(1))?.scrollIntoView())
      return
    }
    if (hash) {
      requestAnimationFrame(() => document.getElementById(hash.slice(1))?.scrollIntoView({ behavior: 'smooth' }))
      return
    }
    window.scrollTo(0, 0)
    main.current?.focus({ preventScroll: true })
  }, [pathname, hash])

  return (
    <div className={`app ${isAuth ? 'app-auth' : 'app-with-bottom-nav'}`}>
      <a className="skip-link" href="#main">Skip to content</a>
      <Navbar />
      <main id="main" ref={main} tabIndex={-1}>{route.element}</main>
      {/* Not rendered while the stored session is still being resolved: otherwise it shows under the short
          loading state and then jumps away when the page renders. Added afterwards at its natural position. */}
      {!isAuth && !sessionLoading && <Footer />}
      {!isAuth && <BottomNav />}
      <OfflineBanner />
      <ToastRegion />
    </div>
  )
}

export default function App() {
  return (
    <AppStateProvider>
      <Shell />
    </AppStateProvider>
  )
}
