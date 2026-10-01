import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { api, ClaimRecord, College, Item } from '../api'
import { ActivityEvent, deriveActivity, loadReadIds, saveReadIds } from '../lib/activity'
import { CAMPUS_CENTER } from '../lib/items'

export type User = { id: number; name: string; email: string; is_admin: boolean; college_id: number; college: College }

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
  activity: ActivityEvent[]
  unreadCount: number
  isRead: (id: string) => boolean
  markRead: (ids: string[]) => void
}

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
  const [readIds, setReadIds] = useState<Set<string>>(new Set())
  const toastTimer = useRef<number | undefined>(undefined)

  // Reports are college-scoped and members-only: guests never request them.
  // With a token: items first, then the signed-in data. Failures of the
  // signed-in part are logged, not surfaced, and the token is never cleared automatically.
  const refresh = useCallback(async () => {
    if (!localStorage.getItem('token')) {
      setItems([])
      setItemsError('')
      setItemsLoading(false)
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
    try {
      const me = await api.request<User>('/api/auth/me')
      setUser(me)
      setClaims(await api.claims())
      if (me.is_admin) setDashboard(await api.dashboard())
    } catch (e) {
      console.warn(e)
    }
    setSessionLoading(false)
  }, [])

  useEffect(() => { refresh() }, [refresh])

  const dismissToast = useCallback(() => {
    window.clearTimeout(toastTimer.current)
    setToast(null)
  }, [])

  const notify = useCallback((message: string, tone: ToastTone = 'info') => {
    window.clearTimeout(toastTimer.current)
    setToast({ id: Date.now(), message, tone })
    toastTimer.current = window.setTimeout(() => setToast(null), tone === 'error' ? 7000 : 4000)
  }, [])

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
    setSessionLoading(false)
    notify('Signed out')
  }, [notify])

  const rememberItem = useCallback((item: Item) => {
    setExtraItems(prev => ({ ...prev, [item.id]: item }))
  }, [])

  // Prefer the freshest list entry; fall back to items remembered from matches or creation.
  const findItem = useCallback((id: number) => items.find(item => item.id === id) ?? extraItems[id], [items, extraItems])

  useEffect(() => { setReadIds(user ? loadReadIds(user.id) : new Set()) }, [user?.id])

  const activity = useMemo(() => (user ? deriveActivity(claims, items, user) : []), [claims, items, user])
  const unreadCount = useMemo(() => activity.filter(event => !event.self && !readIds.has(event.id)).length, [activity, readIds])

  const markRead = useCallback((ids: string[]) => {
    if (!user || ids.length === 0) return
    setReadIds(prev => {
      const next = new Set(prev)
      ids.forEach(id => next.add(id))
      saveReadIds(user.id, next)
      return next
    })
  }, [user])

  const selfIds = useMemo(() => new Set(activity.filter(event => event.self).map(event => event.id)), [activity])
  const isRead = useCallback((id: string) => selfIds.has(id) || readIds.has(id), [readIds, selfIds])

  const campusCenter = useMemo<[number, number]>(
    () => (user?.college ? [user.college.center_latitude, user.college.center_longitude] : CAMPUS_CENTER),
    [user?.college?.center_latitude, user?.college?.center_longitude],
  )

  const value: AppState = {
    user, sessionLoading, items, itemsLoading, itemsError, claims, dashboard, campusCenter,
    refresh, completeSignIn, signOut, toast, notify, dismissToast,
    rememberItem, findItem, activity, unreadCount, isRead, markRead,
  }
  return <Context.Provider value={value}>{children}</Context.Provider>
}

export function useApp() {
  const value = useContext(Context)
  if (!value) throw new Error('useApp must be used inside AppStateProvider')
  return value
}
