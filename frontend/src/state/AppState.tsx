import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { api, ClaimRecord, College, Item } from '../api'
import { CAMPUS_CENTER } from '../lib/items'

export type User = {
  id: number; name: string; email: string; is_admin: boolean; college_id: number; college: College
  /** Set by the server once the emailed link is confirmed. Unverified members can only verify. */
  email_verified: boolean
  email_verified_at: string | null
  /** When the next verification email may be sent (server-driven countdown); null = now. */
  verification_resend_available_at: string | null
}

export type Dashboard = {
  college: College
  reports: number
  open_lost: number
  open_found: number
  pending_claims: number
  recent_reports: Item[]
}

export type ToastTone = 'info' | 'success' | 'error'
export type Toast = { id: number; message: string; tone: ToastTone }

type AppState = {
  user: User | null
  /** True until the first /me check finishes (only when a token exists). */
  sessionLoading: boolean
  items: Item[]
  itemsLoading: boolean
  itemsError: string
  claims: ClaimRecord[]
  dashboard: Dashboard | null
  /** Map centre of the signed-in user's college (falls back to the original default). */
  campusCenter: [number, number]
  refresh: () => Promise<void>
  /** Stores the token exactly as before (localStorage 'token') and reloads. */
  completeSignIn: (accessToken: string) => Promise<void>
  signOut: () => void
  toast: Toast | null
  notify: (message: string, tone?: ToastTone) => void
  dismissToast: () => void
  /** Items seen outside the 200-item list (e.g. via a match) so detail pages can render them. */
  rememberItem: (item: Item) => void
  findItem: (id: number) => Item | undefined
  /** Unread notifications for the signed-in user, as reported by the server. */
  unreadCount: number
  /** Re-reads the server unread count (e.g. after marking notifications read). */
  refreshUnread: () => Promise<void>
}

/** How often the unread count is re-checked while the tab is visible. */
const UNREAD_POLL_MS = 60_000

const Context = createContext<AppState | null>(null)

export function AppStateProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [sessionLoading, setSessionLoading] = useState(() => Boolean(localStorage.getItem('token')))
  const [items, setItems] = useState<Item[]>([])
  const [itemsLoading, setItemsLoading] = useState(true)
  const [itemsError, setItemsError] = useState('')
  const [claims, setClaims] = useState<ClaimRecord[]>([])
  const [dashboard, setDashboard] = useState<Dashboard | null>(null)
  const [toast, setToast] = useState<Toast | null>(null)
  const [extraItems, setExtraItems] = useState<Record<number, Item>>({})
  const [unreadCount, setUnreadCount] = useState(0)
  /** Last count seen by this tab; null until the first check after sign-in. */
  const lastUnread = useRef<number | null>(null)
  const toastTimer = useRef<number | undefined>(undefined)

  const dismissToast = useCallback(() => {
    window.clearTimeout(toastTimer.current)
    setToast(null)
  }, [])

  const notify = useCallback((message: string, tone: ToastTone = 'info') => {
    window.clearTimeout(toastTimer.current)
    setToast({ id: Date.now(), message, tone })
    toastTimer.current = window.setTimeout(() => setToast(null), tone === 'error' ? 7000 : 4000)
  }, [])

  // The server is the only source of notification state; nothing is kept in localStorage.
  const checkUnread = useCallback(async (fromPoll: boolean) => {
    if (!localStorage.getItem('token')) return
    try {
      const { count } = await api.unreadCount()
      if (!localStorage.getItem('token')) return // signed out while the request was in flight
      if (fromPoll && lastUnread.current !== null && count > lastUnread.current) notify('You have a new notification')
      lastUnread.current = count
      setUnreadCount(count)
    } catch (e) {
      console.warn(e)
    }
  }, [notify])

  const refreshUnread = useCallback(() => checkUnread(false), [checkUnread])

  // Reports are college-scoped and only for verified members: guests and unverified
  // members never request them. /me comes first so the app knows which case applies.
  // Failures of the signed-in part are logged, not surfaced, and the token is never cleared automatically.
  const refresh = useCallback(async () => {
    const clearCampusData = () => {
      setItems([]); setClaims([]); setDashboard(null); setUnreadCount(0); lastUnread.current = null
      setItemsError(''); setItemsLoading(false)
    }
    if (!localStorage.getItem('token')) {
      clearCampusData()
      setSessionLoading(false)
      return
    }
    let me: User | null = null
    try {
      me = await api.request<User>('/api/auth/me')
      setUser(me)
    } catch (e) {
      console.warn(e)
    }
    if (me && !me.email_verified) {
      clearCampusData()
      setSessionLoading(false)
      return
    }
    setItemsLoading(true)
    setItemsError('')
    try {
      setItems(await api.items())
    } catch (e: any) {
      setItemsError(e?.message || 'Could not load reports.')
    } finally {
      setItemsLoading(false)
    }
    if (me) {
      try {
        setClaims(await api.claims())
        if (me.is_admin) setDashboard(await api.dashboard())
        await checkUnread(false)
      } catch (e) {
        console.warn(e)
      }
    }
    setSessionLoading(false)
  }, [checkUnread])

  useEffect(() => { refresh() }, [refresh])

  // Poll the unread count only for verified members, and only while the tab is visible.
  useEffect(() => {
    if (!user?.email_verified) return
    const tick = () => { if (document.visibilityState === 'visible') checkUnread(true) }
    const timer = window.setInterval(tick, UNREAD_POLL_MS)
    document.addEventListener('visibilitychange', tick)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [user?.id, user?.email_verified, checkUnread])

  const completeSignIn = useCallback(async (accessToken: string) => {
    localStorage.setItem('token', accessToken)
    setSessionLoading(true)
    await refresh()
  }, [refresh])

  const signOut = useCallback(() => {
    localStorage.removeItem('token')
    setUser(null)
    setItems([])
    setExtraItems({})
    setClaims([])
    setDashboard(null)
    setUnreadCount(0)
    lastUnread.current = null
    setSessionLoading(false)
    notify('Signed out')
  }, [notify])

  const rememberItem = useCallback((item: Item) => {
    setExtraItems(prev => ({ ...prev, [item.id]: item }))
  }, [])

  // Prefer the freshest list entry; fall back to items remembered from matches or creation.
  const findItem = useCallback((id: number) => items.find(item => item.id === id) ?? extraItems[id], [items, extraItems])

  const campusCenter = useMemo<[number, number]>(
    () => (user?.college ? [user.college.center_latitude, user.college.center_longitude] : CAMPUS_CENTER),
    [user?.college?.center_latitude, user?.college?.center_longitude],
  )

  const value: AppState = {
    user, sessionLoading, items, itemsLoading, itemsError, claims, dashboard, campusCenter,
    refresh, completeSignIn, signOut, toast, notify, dismissToast,
    rememberItem, findItem, unreadCount, refreshUnread,
  }
  return <Context.Provider value={value}>{children}</Context.Provider>
}

export function useApp() {
  const value = useContext(Context)
  if (!value) throw new Error('useApp must be used inside AppStateProvider')
  return value
}
