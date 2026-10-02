import { ArrowLeft, ExternalLink } from 'lucide-react'
import { adminApi } from '../../api'
import { PageHeader } from '../../components/layout/PageHeader'
import { StatusBadge } from '../../components/ui/Badges'
import { formatDateTime } from '../../lib/format'
import { Link } from '../../lib/router'
import { ListingState } from './Moderation'
import { ReportActions } from './ReportActions'
import { ErrorState, Loading, MemberLink, reasonLabel, StatePill, useResource } from './shared'

export default function ReportDetail({ id }: { id: number }) {
  const { data: report, error, reload } = useResource(() => adminApi.report(id), [id])
  const back = <Link to="/admin/moderation" className="back-link"><ArrowLeft size={16} aria-hidden="true" />Moderation queue</Link>
  if (error && !report) return <>{back}<ErrorState error={error} onRetry={reload} what="this report" /></>
  if (!report) return <>{back}<Loading label="Loading report" /></>

  return (
    <>
      {back}
      <PageHeader title={`Report #${report.id}`} description={<>{reasonLabel(report.reason)} report about “{report.item.title}”</>} />
      <div className="admin-two-col">
        <section className="admin-card" aria-labelledby="report-title">
          <h2 id="report-title" className="admin-section-title">Report</h2>
          <dl className="admin-dl">
            <div><dt>Status</dt><dd><StatePill value={report.status} tone={report.status === 'open' ? 'warn' : 'muted'} /></dd></div>
            <div><dt>Reason</dt><dd>{reasonLabel(report.reason)}</dd></div>
            <div><dt>Reported by</dt><dd><MemberLink id={report.reporter_id} /></dd></div>
            <div><dt>Reported</dt><dd>{formatDateTime(report.created_at)}</dd></div>
            {report.status !== 'open' && <>
              <div><dt>Closed by</dt><dd>{report.resolved_by_id ? <MemberLink id={report.resolved_by_id} /> : '—'}</dd></div>
              <div><dt>Closed</dt><dd>{formatDateTime(report.resolved_at)}</dd></div>
            </>}
          </dl>
          <h3 className="admin-subtitle">Details from the reporter</h3>
          {report.details ? <blockquote className="admin-quote">{report.details}</blockquote> : <p className="admin-muted">No details were given.</p>}
        </section>

        <section className="admin-card" aria-labelledby="listing-title">
          <h2 id="listing-title" className="admin-section-title">Listing</h2>
          <dl className="admin-dl">
            <div><dt>Title</dt><dd className="admin-wrap">{report.item.title}</dd></div>
            <div><dt>Category</dt><dd>{report.item.category}</dd></div>
            <div><dt>Report status</dt><dd><StatusBadge status={report.item.status} /></dd></div>
            <div><dt>Visibility</dt><dd><ListingState report={report} /></dd></div>
            <div><dt>Owner</dt><dd><MemberLink id={report.item.owner_id} /></dd></div>
            <div><dt>Posted</dt><dd>{formatDateTime(report.item.created_at)}</dd></div>
          </dl>
          <p><Link to={`/items/${report.item_id}`} className="admin-inline-link">Open listing #{report.item_id}<ExternalLink size={14} aria-hidden="true" /></Link></p>
        </section>
      </div>
      <section className="admin-card admin-block" aria-labelledby="decisions-title">
        <h2 id="decisions-title" className="admin-section-title">Decisions</h2>
        <p className="admin-muted">Hiding the listing and closing this report are separate. Each one is recorded in the audit log.</p>
        <ReportActions report={report} onChanged={reload} />
      </section>
    </>
  )
}
