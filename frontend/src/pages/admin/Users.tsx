import { ChevronRight, Users as UsersIcon } from 'lucide-react'
import { adminApi } from '../../api'
import { PageHeader } from '../../components/layout/PageHeader'
import { EmptyState } from '../../components/ui/Feedback'
import { formatDate } from '../../lib/format'
import { Link } from '../../lib/router'
import { ErrorState, Loading, LoadMore, StatePill, usePaged } from './shared'

export default function Users() {
  const { items: users, error, loading, loadingMore, hasMore, reload, loadMore } = usePaged(page => adminApi.users(page), [])
  return (
    <>
      <PageHeader title="Users" description="Accounts in your college, newest first. Open an account to suspend or reactivate it." />
      {loading && !users.length ? <Loading label="Loading users" /> : error && !users.length ? (
        <ErrorState error={error} onRetry={reload} what="users" />
      ) : !users.length ? (
        <EmptyState icon={<UsersIcon size={26} />} title="No users yet">Accounts appear here once people join your college.</EmptyState>
      ) : (
        <>
          <ul className="admin-list" aria-label="Users">
            {users.map(account => (
              <li key={account.id} className="admin-card admin-card-link">
                <div className="admin-card-head">
                  <h2 className="admin-card-title"><Link to={`/admin/users/${account.id}`} className="stretched-link">{account.name}</Link></h2>
                  <ChevronRight size={18} aria-hidden="true" className="admin-card-chevron" />
                </div>
                <p className="admin-wrap admin-muted">{account.email}</p>
                <div className="admin-badges">
                  <StatePill value={account.status} tone={account.status === 'suspended' ? 'alert' : 'ok'} />
                  <span className={`pill admin-pill admin-pill-${account.email_verified ? 'ok' : 'warn'}`}>{account.email_verified ? 'Email verified' : 'Email not verified'}</span>
                  {account.is_admin && <span className="pill pill-neutral">College admin</span>}
                  <span className="admin-meta">Member #{account.id} · Joined {formatDate(account.created_at)}</span>
                </div>
              </li>
            ))}
          </ul>
          {error && <ErrorState error={error} onRetry={reload} what="more users" />}
          <LoadMore hasMore={hasMore} loading={loadingMore} onClick={loadMore} label="Load more users" />
        </>
      )}
    </>
  )
}
