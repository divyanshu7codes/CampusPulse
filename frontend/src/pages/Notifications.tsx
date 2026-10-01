import { useCallback, useEffect, useRef, useState } from 'react'
import { BellOff, CheckCheck, CheckCircle2, Inbox, PackageCheck, RefreshCw, Sparkles, XCircle } from 'lucide-react'
import { api, Notification, NotificationType } from '../api'
import { PageHeader } from '../components/layout/PageHeader'
import { Button } from '../components/ui/Button'
import { Alert, EmptyState, Skeleton } from '../components/ui/Feedback'
import { formatDateTime, formatRelative } from '../lib/format'
import { itemHref } from '../lib/items'
import { navigate } from '../lib/router'
import { useApp } from '../state/AppState'
import { SignInGate } from './Gate'

const PAGE_SIZE = 30

const LOOK: Record<NotificationType, { icon: typeof Inbox; tone: 'info' | 'success' | 'warning' }> = {
  MATCH_FOUND: { icon: Sparkles, tone: 'info' },
  CLAIM_SUBMITTED: { icon: Inbox, tone: 'info' },
  CLAIM_APPROVED: { icon: CheckCircle2, tone: 'success' },
  CLAIM_REJECTED: { icon: XCircle, tone: 'warning' },
  ITEM_RECOVERED: { icon: PackageCheck, tone: 'success' },
}

type Status = 'loading' | 'ready' | 'error'

export default function Notifications() {
  const { user, sessionLoading, unreadCount, refreshUnread } = useApp()
  const [filter, setFilter] = useState<'all' | 'unread'>('all')
  const [list, setList] = useState<Notification[]>([])
  const [status, setStatus] = useState<Status>('loading')
  const [hasMore, setHasMore] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [markingAll, setMarkingAll] = useState(false)
  const request = useRef(0) // only the latest load may update the list
  const seenUnread = useRef(unreadCount)

  const load = useCallback(async () => {
    const id = ++request.current
    setStatus('loading')
    try {
      const page = await api.notifications({ unread_only: filter === 'unread', limit: PAGE_SIZE })
      if (id !== request.current) return
      setList(page)
      setHasMore(page.length === PAGE_SIZE)
      setStatus('ready')
    } catch {
      if (id === request.current) setStatus('error')
    }
  }, [filter])

  useEffect(() => { if (user) load() }, [user?.id, load])

  // A poll that finds new notifications refreshes the open list too.
  useEffect(() => {
    if (unreadCount > seenUnread.current && user) load()
    seenUnread.current = unreadCount
  }, [unreadCount])

  if (!user) return <SignInGate loading={sessionLoading} title="Notifications" text="Sign in to see updates on your claims, reports and matches." />

  const loadMore = async () => {
    const last = list[list.length - 1]
    if (!last) return
    setLoadingMore(true)
    try {
      const page = await api.notifications({ unread_only: filter === 'unread', limit: PAGE_SIZE, before_id: last.id })
      setList(prev => [...prev, ...page.filter(note => !prev.some(existing => existing.id === note.id))])
      setHasMore(page.length === PAGE_SIZE)
    } catch {
      setHasMore(true)
    } finally {
      setLoadingMore(false)
    }
  }

  const markLocal = (predicate: (note: Notification) => boolean) =>
    setList(prev => prev.map(note => (predicate(note) && !note.is_read ? { ...note, is_read: true, read_at: new Date().toISOString() } : note)))

  const open = async (note: Notification) => {
    if (!note.is_read) {
      markLocal(other => other.id === note.id)
      try { await api.markNotificationRead(note.id) } catch { /* the link still opens; the count re-syncs below */ }
      refreshUnread()
    }
    if (note.related_item_id) navigate(itemHref(note.related_item_id))
  }

  const markAll = async () => {
    // Only what this page has shown: anything that arrived afterwards stays unread.
    const upTo = list.reduce((max, note) => Math.max(max, note.id), 0)
    if (!upTo) return
    setMarkingAll(true)
    try {
      await api.markAllNotificationsRead(upTo)
      markLocal(note => note.id <= upTo)
      if (filter === 'unread') setList([])
    } catch {
      /* count re-sync below shows the real state */
    } finally {
      setMarkingAll(false)
      refreshUnread()
    }
  }

  const reload = () => { load(); refreshUnread() }

  return (
    <div className="container page page-medium">
      <PageHeader
        title="Notifications"
        description="Matches for your reports and updates on claims, sent by CampusPulse for your college. Checked about once a minute while this tab is open."
        actions={<>
          <Button variant="secondary" size="sm" icon={<RefreshCw size={15} aria-hidden="true" />} loading={status === 'loading'} onClick={reload}>Refresh</Button>
          <Button variant="ghost" size="sm" icon={<CheckCheck size={15} aria-hidden="true" />} loading={markingAll}
            disabled={unreadCount === 0 || !list.some(note => !note.is_read)} onClick={markAll}>Mark all as read</Button>
        </>}
      />

      <div className="segmented" role="group" aria-label="Show">
        <button type="button" aria-pressed={filter === 'all'} onClick={() => setFilter('all')}>All</button>
        <button type="button" aria-pressed={filter === 'unread'} onClick={() => setFilter('unread')}>Unread<span className="segmented-count">{unreadCount}</span></button>
      </div>

      {status === 'error' ? (
        <div className="activity-feedback">
          <Alert tone="danger" title="Couldn’t load notifications" action={<Button variant="secondary" size="sm" onClick={reload}>Try again</Button>}>
            Check your connection, then try again.
          </Alert>
        </div>
      ) : status === 'loading' && list.length === 0 ? (
        <ul className="activity-list" aria-busy="true" aria-label="Loading notifications">
          {[0, 1, 2].map(i => (
            <li key={i} className="activity">
              <Skeleton style={{ width: 36, height: 36 }} />
              <div><Skeleton style={{ width: '60%', height: 14 }} /><Skeleton style={{ width: '85%', height: 12, marginTop: 8 }} /></div>
              <Skeleton style={{ width: 48, height: 12 }} />
            </li>
          ))}
        </ul>
      ) : list.length ? (
        <>
          <ul className="activity-list">
            {list.map(note => {
              const { icon: Icon, tone } = LOOK[note.type] ?? LOOK.MATCH_FOUND
              const unread = !note.is_read
              return (
                <li key={note.id} className={`activity activity-${tone} ${unread ? 'is-unread' : ''}`}>
                  <span className="activity-icon" aria-hidden="true"><Icon size={18} /></span>
                  <div className="activity-copy">
                    <p className="activity-title">
                      {note.related_item_id ? (
                        <a href={itemHref(note.related_item_id)} className="stretched-link"
                          onClick={event => { if (event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey) { event.preventDefault(); open(note) } }}>
                          {note.title}
                        </a>
                      ) : (
                        <button type="button" className="activity-link stretched-link" onClick={() => open(note)}>{note.title}</button>
                      )}
                      {unread && <span className="sr-only"> (unread)</span>}
                    </p>
                    <p className="activity-body">{note.message}</p>
                  </div>
                  <time className="activity-time" dateTime={note.created_at} title={formatDateTime(note.created_at)}>{formatRelative(note.created_at)}</time>
                  {unread && <span className="unread-dot" aria-hidden="true" />}
                </li>
              )
            })}
          </ul>
          {hasMore && (
            <div className="activity-more">
              <Button variant="secondary" size="sm" loading={loadingMore} onClick={loadMore}>Load older notifications</Button>
            </div>
          )}
        </>
      ) : (
        <EmptyState icon={<BellOff size={28} />} title={filter === 'unread' ? 'You’re all caught up' : 'No notifications yet'}>
          {filter === 'unread'
            ? 'Nothing new since you last looked.'
            : 'You’ll hear here when a report strongly matches yours, when someone claims an item you found, and when your claims are reviewed.'}
        </EmptyState>
      )}
    </div>
  )
}
