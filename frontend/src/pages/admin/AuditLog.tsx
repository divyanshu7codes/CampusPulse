import { ScrollText } from 'lucide-react'
import { adminApi, AuditEvent } from '../../api'
import { PageHeader } from '../../components/layout/PageHeader'
import { EmptyState } from '../../components/ui/Feedback'
import { SelectField } from '../../components/ui/Field'
import { formatDateTime } from '../../lib/format'
import { Link, navigate, useLocation } from '../../lib/router'
import { ACTION_LABEL, Actor, actionLabel, DetailList, ErrorState, Loading, LoadMore, usePaged } from './shared'

const TARGETS: { value: string; label: string }[] = [
  { value: '', label: 'Any target' }, { value: 'claim', label: 'Claims' }, { value: 'user', label: 'Users' },
  { value: 'item', label: 'Listings' }, { value: 'listing_report', label: 'Listing reports' }]
const TARGET_NAME: Record<AuditEvent['target_type'], string> = { claim: 'Claim', user: 'Member', item: 'Listing', listing_report: 'Report' }
const targetHref = (event: AuditEvent) => event.target_id == null ? null : ({
  claim: `/admin/claims/${event.target_id}`, user: `/admin/users/${event.target_id}`, item: `/items/${event.target_id}`,
  listing_report: `/admin/moderation/reports/${event.target_id}` })[event.target_type]

export default function AuditLog() {
  const { search } = useLocation()
  const action = ACTION_LABEL[search.get('action') ?? ''] ? search.get('action')! : ''
  const target = TARGETS.some(t => t.value && t.value === search.get('target')) ? search.get('target')! : ''
  const { items: events, error, loading, loadingMore, hasMore, reload, loadMore } = usePaged(
    page => adminApi.audit({ action: action || undefined, target_type: target || undefined }, page), [action, target])

  const setFilter = (next: { action?: string; target?: string }) => {
    const qs = new URLSearchParams()
    const a = next.action ?? action, t = next.target ?? target
    if (a) qs.set('action', a)
    if (t) qs.set('target', t)
    navigate(`/admin/audit${qs.toString() ? `?${qs}` : ''}`, { replace: true })
  }

  return (
    <>
      <PageHeader title="Audit log" description="An append-only record of admin and moderation actions in your college, newest first. Entries can’t be edited or deleted." />
      <div className="admin-filters">
        <SelectField label="Action" value={action} onChange={event => setFilter({ action: event.target.value })}>
          <option value="">Any action</option>
          {Object.entries(ACTION_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </SelectField>
        <SelectField label="Target" value={target} onChange={event => setFilter({ target: event.target.value })}>
          {TARGETS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
        </SelectField>
      </div>
      {loading && !events.length ? <Loading label="Loading audit log" /> : error && !events.length ? (
        <ErrorState error={error} onRetry={reload} what="the audit log" />
      ) : !events.length ? (
        <EmptyState icon={<ScrollText size={26} />} title="No matching entries">{action || target ? 'Try another filter.' : 'Admin actions will be recorded here.'}</EmptyState>
      ) : (
        <>
          <ol className="admin-list admin-audit" aria-label="Audit entries">
            {events.map(event => {
              const href = targetHref(event)
              return (
                <li key={event.id} className="admin-card">
                  <div className="admin-card-head">
                    <h2 className="admin-card-title">{actionLabel(event.action)}</h2>
                    <time dateTime={event.created_at} className="admin-meta">{formatDateTime(event.created_at)}</time>
                  </div>
                  <p className="admin-meta">
                    <span>Entry #{event.id}</span>
                    <span>Target {href ? <Link to={href}>{TARGET_NAME[event.target_type]} #{event.target_id}</Link> : `${TARGET_NAME[event.target_type]}${event.target_id != null ? ` #${event.target_id}` : ''}`}</span>
                    <span>By <Actor type={event.actor_type} id={event.actor_id} /></span>
                  </p>
                  <DetailList details={event.details} />
                </li>
              )
            })}
          </ol>
          {error && <ErrorState error={error} onRetry={reload} what="more entries" />}
          <LoadMore hasMore={hasMore} loading={loadingMore} onClick={loadMore} label="Load older entries" />
        </>
      )}
    </>
  )
}
