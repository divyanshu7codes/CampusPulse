import { useState } from 'react'
import { AlertTriangle, BellOff, CheckCheck, CheckCircle2, Info, RefreshCw, XCircle } from 'lucide-react'
import { PageHeader } from '../components/layout/PageHeader'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/Feedback'
import { formatDateTime, formatRelative } from '../lib/format'
import { Link } from '../lib/router'
import { useApp } from '../state/AppState'
import { SignInGate } from './Gate'

const ICON = { info: Info, success: CheckCircle2, warning: AlertTriangle, danger: XCircle }

export default function Notifications() {
  const { user, sessionLoading, activity, isRead, markRead, unreadCount, refresh } = useApp()
  const [refreshing, setRefreshing] = useState(false)
  const [filter, setFilter] = useState<'all' | 'unread'>('all')

  if (!user) return <SignInGate loading={sessionLoading} title="Activity" text="Sign in to see updates on your claims and reports." />

  const shown = filter === 'unread' ? activity.filter(event => !isRead(event.id)) : activity
  const reload = async () => { setRefreshing(true); await refresh(); setRefreshing(false) }

  return (
    <div className="container page page-medium">
      <PageHeader
        title="Activity"
        description="Updates on claims you’ve made and claims on your reports. Built from your current claims, so refresh to check for anything new. CampusPulse doesn’t send push or email notifications."
        actions={<>
          <Button variant="secondary" size="sm" icon={<RefreshCw size={15} aria-hidden="true" />} loading={refreshing} onClick={reload}>Refresh</Button>
          <Button variant="ghost" size="sm" icon={<CheckCheck size={15} aria-hidden="true" />} disabled={unreadCount === 0} onClick={() => markRead(activity.map(event => event.id))}>Mark all as read</Button>
        </>}
      />

      <div className="segmented" role="group" aria-label="Show">
        <button type="button" aria-pressed={filter === 'all'} onClick={() => setFilter('all')}>All<span className="segmented-count">{activity.length}</span></button>
        <button type="button" aria-pressed={filter === 'unread'} onClick={() => setFilter('unread')}>Unread<span className="segmented-count">{unreadCount}</span></button>
      </div>

      {shown.length ? (
        <ul className="activity-list">
          {shown.map(event => {
            const Icon = ICON[event.tone]
            const unread = !isRead(event.id)
            return (
              <li key={event.id} className={`activity activity-${event.tone} ${unread ? 'is-unread' : ''}`}>
                <span className="activity-icon" aria-hidden="true"><Icon size={18} /></span>
                <div className="activity-copy">
                  <p className="activity-title">
                    <Link to={event.href} className="stretched-link" onClick={() => markRead([event.id])}>{event.title}</Link>
                    {unread && <span className="sr-only"> (unread)</span>}
                  </p>
                  <p className="activity-body">{event.body}</p>
                </div>
                <time className="activity-time" dateTime={event.at} title={formatDateTime(event.at)}>{formatRelative(event.at)}</time>
                {unread && <span className="unread-dot" aria-hidden="true" />}
              </li>
            )
          })}
        </ul>
      ) : (
        <EmptyState icon={<BellOff size={28} />} title={filter === 'unread' ? 'You’re all caught up' : 'No activity yet'}>
          {filter === 'unread' ? 'Nothing new since you last looked.' : 'Claims you make, and claims on items you found, will show up here.'}
        </EmptyState>
      )}
    </div>
  )
}
