import { useState } from 'react'
import { ArrowLeft, Info, UserCheck, UserX } from 'lucide-react'
import { adminApi, TrustSignals } from '../../api'
import { PageHeader } from '../../components/layout/PageHeader'
import { Button } from '../../components/ui/Button'
import { formatDate, formatDateTime } from '../../lib/format'
import { Link } from '../../lib/router'
import { useApp } from '../../state/AppState'
import { ConfirmDialog, ErrorState, Loading, Notice, StatePill, useAdminAction, useResource } from './shared'

const SIGNALS: { key: keyof TrustSignals; label: string }[] = [
  { key: 'claims_submitted', label: 'Claims submitted' },
  { key: 'claims_pending', label: 'Claims pending' },
  { key: 'claims_approved', label: 'Claims approved' },
  { key: 'claims_rejected', label: 'Claims declined' },
  { key: 'claims_failed_verification', label: 'Claims with a wrong private answer' },
  { key: 'claims_escalated', label: 'Claims escalated' },
  { key: 'listings_posted', label: 'Listings posted' },
  { key: 'listings_hidden', label: 'Listings hidden by moderation' },
  { key: 'reports_against_listings', label: 'Reports against their listings' },
  { key: 'open_reports_against_listings', label: 'Open reports against their listings' },
  { key: 'reports_submitted', label: 'Reports they submitted' },
  { key: 'reports_submitted_dismissed', label: 'Their reports that were dismissed' },
]

export default function UserDetail({ id }: { id: number }) {
  const { user: me } = useApp()
  const account = useResource(() => adminApi.user(id), [id])
  const summary = useResource(() => adminApi.trustSummary(id), [id])
  const { busy, run } = useAdminAction()
  const [confirm, setConfirm] = useState<'suspended' | 'active' | null>(null)

  const data = account.data
  const reloadAll = async () => { await Promise.all([account.reload(), summary.reload()]) }
  const submit = async () => {
    if (!confirm) return
    const ok = await run('status', () => adminApi.setUserStatus(id, confirm),
      confirm === 'suspended' ? 'Account suspended. They are signed out of CampusPulse until reactivated.' : 'Account reactivated.',
      reloadAll)
    if (ok) setConfirm(null)
  }

  const back = <Link to="/admin/users" className="back-link"><ArrowLeft size={16} aria-hidden="true" />All users</Link>
  if (account.error && !data) return <>{back}<ErrorState error={account.error} onRetry={account.reload} what="this account" /></>
  if (!data) return <>{back}<Loading label="Loading account" /></>

  const isSelf = me?.id === data.id
  const canSuspend = !isSelf && data.status === 'active' && !data.is_admin
  const canReactivate = !isSelf && data.status === 'suspended'

  return (
    <>
      {back}
      <PageHeader title={data.name} description={<span className="admin-wrap">{data.email}</span>} />
      <div className="admin-two-col">
        <section className="admin-card" aria-labelledby="account-title">
          <h2 id="account-title" className="admin-section-title">Account</h2>
          <dl className="admin-dl">
            <div><dt>Status</dt><dd><StatePill value={data.status} tone={data.status === 'suspended' ? 'alert' : 'ok'} /></dd></div>
            <div><dt>Email</dt><dd>{data.email_verified ? `Verified ${formatDateTime(data.email_verified_at)}` : 'Not verified yet'}</dd></div>
            <div><dt>Role</dt><dd>{data.is_admin ? 'College admin' : 'Member'}</dd></div>
            <div><dt>Member number</dt><dd>#{data.id}</dd></div>
            <div><dt>Joined</dt><dd>{formatDate(data.created_at)}</dd></div>
          </dl>
          <div className="admin-actions">
            {canSuspend && <Button variant="danger" icon={<UserX size={16} aria-hidden="true" />} disabled={busy !== null} onClick={() => setConfirm('suspended')}>Suspend account</Button>}
            {canReactivate && <Button icon={<UserCheck size={16} aria-hidden="true" />} disabled={busy !== null} onClick={() => setConfirm('active')}>Reactivate account</Button>}
          </div>
          {isSelf && <Notice>You can’t change your own account status.</Notice>}
          {!isSelf && data.is_admin && data.status === 'active' && <Notice>Admins can’t be suspended here. Admin access is managed on the server with the admin CLI.</Notice>}
          <p className="admin-footnote"><Info size={14} aria-hidden="true" />Accounts are never deleted. Email, password, college and admin role can’t be changed from this page.</p>
        </section>

        <section className="admin-card" aria-labelledby="signals-title">
          <h2 id="signals-title" className="admin-section-title">Activity &amp; Safety Signals</h2>
          <p className="admin-muted">Activity signals — not a trust score. These are counts from your college’s records; they don’t judge intent.</p>
          {summary.error && !summary.data ? <ErrorState error={summary.error} onRetry={summary.reload} what="activity signals" /> : !summary.data ? <Loading label="Loading activity" /> : (
            <dl className="signal-grid">
              {SIGNALS.map(signal => (
                <div key={signal.key}><dt>{signal.label}</dt><dd>{summary.data!.signals[signal.key]}</dd></div>
              ))}
            </dl>
          )}
        </section>
      </div>

      <ConfirmDialog
        open={confirm !== null}
        onClose={() => setConfirm(null)}
        busy={busy === 'status'}
        tone={confirm === 'suspended' ? 'danger' : 'primary'}
        title={confirm === 'suspended' ? `Suspend ${data.name}?` : `Reactivate ${data.name}?`}
        confirmLabel={confirm === 'suspended' ? 'Suspend account' : 'Reactivate account'}
        onConfirm={submit}
        description={confirm === 'suspended'
          ? <p>They will be blocked from CampusPulse straight away, including on devices where they are already signed in. Their listings, claims and history are kept. You can reactivate the account later. This is recorded in the audit log.</p>
          : <p>They will be able to sign in and use CampusPulse again. This is recorded in the audit log.</p>}
      />
    </>
  )
}
