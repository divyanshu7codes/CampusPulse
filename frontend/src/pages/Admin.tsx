import { CheckCircle2, ClipboardList, Inbox, PackageOpen, RefreshCw, Search, ShieldAlert } from 'lucide-react'
import { ClaimRow } from '../components/claims/ClaimRow'
import { ItemPhoto } from '../components/items/ItemPhoto'
import { PageHeader } from '../components/layout/PageHeader'
import { StatusBadge } from '../components/ui/Badges'
import { Button } from '../components/ui/Button'
import { Alert, EmptyState, Skeleton } from '../components/ui/Feedback'
import { formatRelative } from '../lib/format'
import { itemHref } from '../lib/items'
import { Link } from '../lib/router'
import { useApp } from '../state/AppState'
import { SignInGate } from './Gate'

export default function Admin() {
  const { user, sessionLoading, dashboard, claims, findItem, rememberItem, refresh, itemsLoading } = useApp()

  if (!user) return <SignInGate loading={sessionLoading} title="Admin dashboard" text="Sign in with a college admin account to continue." />
  if (!user.is_admin) {
    return (
      <div className="container page page-narrow">
        <EmptyState icon={<ShieldAlert size={28} />} title="Admins only">This page is for college admins. Your account doesn’t have admin access.</EmptyState>
      </div>
    )
  }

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
  const titleFor = (itemId: number, fallback?: string) => fallback ?? findItem(itemId)?.title ?? `Report #${itemId}`

  return (
    <div className="container page">
      <PageHeader
        title="Admin dashboard"
        description={<><span className="pill pill-neutral">{user.college.name}</span> Reports and the claim review queue for your college. Admins can review any claim at this college.</>}
        actions={<Button variant="secondary" size="sm" icon={<RefreshCw size={15} aria-hidden="true" />} loading={itemsLoading} onClick={refresh}>Refresh</Button>}
      />

      {!dashboard ? (
        itemsLoading ? (
          <div className="stat-grid">{[0, 1, 2, 3, 4].map(i => <div key={i} className="stat-tile"><Skeleton style={{ height: 14, width: '60%' }} /><Skeleton style={{ height: 34, width: 60, marginTop: 12 }} /></div>)}</div>
        ) : (
          <Alert tone="danger" title="Couldn’t load the dashboard" action={<Button variant="secondary" size="sm" onClick={refresh}>Try again</Button>}>
            The admin summary didn’t load. Check that the API is running.
          </Alert>
        )
      ) : (
        <dl className="stat-grid">
          {tiles.map(tile => (
            <div key={tile.label} className={`stat-tile ${tile.tone ? `stat-${tile.tone}` : ''}`}>
              <dt><tile.icon size={16} aria-hidden="true" />{tile.label}</dt>
              <dd>{tile.value}</dd>
            </div>
          ))}
        </dl>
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
                    <StatusBadge status={item.status} />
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
    </div>
  )
}
