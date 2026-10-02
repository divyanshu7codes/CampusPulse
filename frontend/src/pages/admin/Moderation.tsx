import { Flag } from 'lucide-react'
import { adminApi, ListingReport, ReportStatus } from '../../api'
import { PageHeader } from '../../components/layout/PageHeader'
import { EmptyState } from '../../components/ui/Feedback'
import { formatDateTime, formatRelative } from '../../lib/format'
import { Link, navigate, useLocation } from '../../lib/router'
import { ReportActions } from './ReportActions'
import { ErrorState, Loading, LoadMore, MemberLink, reasonLabel, StatePill, usePaged } from './shared'

const FILTERS: { value: ReportStatus; label: string }[] = [
  { value: 'open', label: 'Open' }, { value: 'resolved', label: 'Resolved' }, { value: 'dismissed', label: 'Dismissed' }]

export function ListingState({ report }: { report: ListingReport }) {
  return report.item.moderation_status === 'hidden'
    ? <StatePill value="hidden" tone="alert" />
    : <span className="pill admin-pill admin-pill-ok">Visible</span>
}

export default function Moderation() {
  const { search } = useLocation()
  const status = (FILTERS.find(f => f.value === search.get('status'))?.value ?? 'open') as ReportStatus
  const { items: reports, error, loading, loadingMore, hasMore, reload, loadMore } = usePaged(page => adminApi.reports(status, page), [status])

  return (
    <>
      <PageHeader title="Listing moderation" description="Reports members made about listings in your college. Hiding a listing and closing its report are separate decisions." />
      <div className="segmented admin-filter" role="group" aria-label="Report status">
        {FILTERS.map(filter => (
          <button key={filter.value} type="button" aria-pressed={status === filter.value}
            onClick={() => navigate(filter.value === 'open' ? '/admin/moderation' : `/admin/moderation?status=${filter.value}`, { replace: true })}>
            {filter.label}
          </button>
        ))}
      </div>
      {loading && !reports.length ? <Loading label="Loading reports" /> : error && !reports.length ? (
        <ErrorState error={error} onRetry={reload} what="reports" />
      ) : !reports.length ? (
        <EmptyState icon={<Flag size={26} />} title={status === 'open' ? 'No open reports' : `No ${status} reports`}>
          {status === 'open' ? 'When members report a listing, it appears here.' : 'Reports appear here once they are closed.'}
        </EmptyState>
      ) : (
        <>
          <ul className="admin-list" aria-label={`${status} reports`}>
            {reports.map(report => (
              <li key={report.id} className="admin-card">
                <div className="admin-card-head">
                  <h2 className="admin-card-title">
                    <Link to={`/admin/moderation/reports/${report.id}`}>{reasonLabel(report.reason)}: {report.item.title}</Link>
                  </h2>
                  <div className="admin-badges">
                    <StatePill value={report.status} tone={report.status === 'open' ? 'warn' : 'muted'} />
                    <ListingState report={report} />
                  </div>
                </div>
                {report.details && <blockquote className="admin-quote">{report.details}</blockquote>}
                <p className="admin-meta">
                  <span>Report #{report.id}</span>
                  <span>Listing #{report.item_id} · {report.item.category}</span>
                  <span>Reported by <MemberLink id={report.reporter_id} /></span>
                  <span>Owner <MemberLink id={report.item.owner_id} /></span>
                  <span title={formatDateTime(report.created_at)}>{formatRelative(report.created_at)}</span>
                </p>
                <ReportActions report={report} onChanged={reload} />
              </li>
            ))}
          </ul>
          {error && <ErrorState error={error} onRetry={reload} what="more reports" />}
          <LoadMore hasMore={hasMore} loading={loadingMore} onClick={loadMore} label="Load more reports" />
        </>
      )}
    </>
  )
}
