import { CheckCircle2, ClipboardList, Flag, Inbox, PackageOpen, RefreshCw, ScrollText, Search, ShieldAlert, Users } from 'lucide-react'
import { api } from '../../api'
import { ClaimRow } from '../../components/claims/ClaimRow'
import { ItemPhoto } from '../../components/items/ItemPhoto'
import { PageHeader } from '../../components/layout/PageHeader'
import { StatusBadge } from '../../components/ui/Badges'
import { Button } from '../../components/ui/Button'
import { EmptyState, Skeleton } from '../../components/ui/Feedback'
import { formatRelative } from '../../lib/format'
import { itemHref } from '../../lib/items'
import { Link } from '../../lib/router'
import { Dashboard as DashboardData, useApp } from '../../state/AppState'
import { ErrorState, useResource } from './shared'

export default function Dashboard() {
  const { user, claims, findItem, rememberItem, refresh } = useApp()
  // Fresh on every visit: moderation actions elsewhere change these counts.
  const { data: dashboard, error, loading, reload } = useResource<DashboardData>(() => api.dashboard(), [])
  const reloadAll = () => { reload(); refresh() }

  const pending = claims.filter(claim => claim.status === 'pending')
  const reviewed = claims.filter(claim => claim.status !== 'pending').slice(0, 6)
  const resolved = dashboard ? Math.max(0, dashboard.reports - dashboard.open_lost - dashboard.open_found) : 0
  const tiles = dashboard ? [
    { label: 'Total reports', value: dashboard.reports, icon: ClipboardList },
    { label: 'Open lost', value: dashboard.open_lost, icon: Search, tone: 'lost' },
    { label: 'Open found', value: dashboard.open_found, icon: PackageOpen, tone: 'found' },
    { label: 'Returned', value: resolved, icon: CheckCircle2, tone: 'resolved' },
    { label: 'Claims to review', value: dashboard.pending_claims, icon: Inbox, tone: dashboard.pending_claims ? 'attention' : undefined },
  ] : []
  type SectionStat = { label: string; value: number; attention?: boolean }
  const sections: { to: string; title: string; icon: typeof Inbox; stats: SectionStat[]; text?: string }[] = dashboard ? [
    { to: '/admin/moderation', title: 'Listing moderation', icon: Flag, stats: [
      { label: 'Open listing reports', value: dashboard.open_listing_reports, attention: dashboard.open_listing_reports > 0 },
      { label: 'Hidden listings', value: dashboard.hidden_listings }] },
    { to: '/admin/claims', title: 'Claims', icon: Inbox, stats: [
      { label: 'Pending claims', value: dashboard.pending_claims, attention: dashboard.pending_claims > 0 },
      { label: 'Escalated claims', value: dashboard.escalated_claims, attention: dashboard.escalated_claims > 0 }] },
    { to: '/admin/users', title: 'Users', icon: Users, stats: [
      { label: 'Active users', value: dashboard.active_users },
      { label: 'Suspended users', value: dashboard.suspended_users }] },
    { to: '/admin/audit', title: 'Audit log', icon: ScrollText, stats: [], text: 'Every admin and moderation action, newest first.' },
  ] : []
  const titleFor = (itemId: number, fallback?: string) => fallback ?? findItem(itemId)?.title ?? `Report #${itemId}`

  return (
    <>
      <PageHeader
        title="Admin dashboard"
        description={<><span className="pill pill-neutral">{user?.college.name}</span> Moderation, users and the claim review queue for your college.</>}
        actions={<Button variant="secondary" size="sm" icon={<RefreshCw size={15} aria-hidden="true" />} loading={loading} onClick={reloadAll}>Refresh</Button>}
      />

      {error ? (
        <div className="admin-block"><ErrorState error={error} onRetry={reload} what="the dashboard" /></div>
      ) : !dashboard ? (
        <div className="stat-grid">{[0, 1, 2, 3, 4].map(i => <div key={i} className="stat-tile"><Skeleton style={{ height: 14, width: '60%' }} /><Skeleton style={{ height: 34, width: 60, marginTop: 12 }} /></div>)}</div>
      ) : (
        <>
          <dl className="stat-grid">
            {tiles.map(tile => (
              <div key={tile.label} className={`stat-tile ${tile.tone ? `stat-${tile.tone}` : ''}`}>
                <dt><tile.icon size={16} aria-hidden="true" />{tile.label}</dt>
                <dd>{tile.value}</dd>
              </div>
            ))}
          </dl>
          <div className="admin-sections">
            {sections.map(section => (
              <section key={section.to} className="admin-section-card" aria-labelledby={`section-${section.to}`}>
                <h2 id={`section-${section.to}`}><section.icon size={18} aria-hidden="true" />
                  <Link to={section.to} className="stretched-link">{section.title}</Link>
                </h2>
                {section.text && <p>{section.text}</p>}
                {section.stats.length > 0 && (
                  <dl>
                    {section.stats.map(stat => (
                      <div key={stat.label} className={stat.attention ? 'admin-stat-attention' : undefined}>
                        <dt>{stat.label}</dt><dd>{stat.value}</dd>
                      </div>
                    ))}
                  </dl>
                )}
              </section>
            ))}
          </div>
        </>
      )}

      <div className="admin-grid">
        <section className="detail-section" aria-labelledby="queue-title">
          <h2 id="queue-title">Review queue <span className="tab-count">{pending.length}</span></h2>
          {pending.length ? (
            <div className="stack">
              {pending.map(claim => <ClaimRow key={claim.id} claim={claim} canReview itemTitle={titleFor(claim.item_id, claim.item?.title)} />)}
            </div>
          ) : (
            <EmptyState compact icon={<Inbox size={24} />} title="No claims waiting">New claims will appear here for review.</EmptyState>
          )}
          {reviewed.length > 0 && (
            <>
              <h3 className="subhead">Recently reviewed</h3>
              <div className="stack">
                {reviewed.map(claim => <ClaimRow key={claim.id} claim={claim} canReview={false} itemTitle={titleFor(claim.item_id, claim.item?.title)} />)}
              </div>
            </>
          )}
        </section>

        <section className="detail-section" aria-labelledby="recent-title">
          <h2 id="recent-title">Latest reports</h2>
          {dashboard?.recent_reports?.length ? (
            <ul className="recent-list">
              {dashboard.recent_reports.map(item => (
                <li key={item.id}>
                  <ItemPhoto item={item} size="thumb" />
                  <div>
                    <Link to={itemHref(item)} className="stretched-link" onClick={() => rememberItem(item)}>{item.title}</Link>
                    <span>{item.location_name}</span>
                  </div>
                  <div className="recent-meta">
                    {item.moderation_status === 'hidden' ? <span className="pill admin-pill admin-pill-alert"><ShieldAlert size={12} aria-hidden="true" />Hidden</span> : <StatusBadge status={item.status} />}
                    <span>{formatRelative(item.created_at)}</span>
                  </div>
                </li>
              ))}
            </ul>
          ) : dashboard ? (
            <EmptyState compact icon={<ClipboardList size={24} />} title="No reports yet" />
          ) : null}
        </section>
      </div>
    </>
  )
}
