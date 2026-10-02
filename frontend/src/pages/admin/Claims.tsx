import { ChevronRight, Inbox } from 'lucide-react'
import { AdminClaim, adminApi, ReviewStatus } from '../../api'
import { PageHeader } from '../../components/layout/PageHeader'
import { ClaimStatusBadge } from '../../components/ui/Badges'
import { EmptyState } from '../../components/ui/Feedback'
import { SelectField } from '../../components/ui/Field'
import { formatDateTime, formatRelative } from '../../lib/format'
import { Link, navigate, useLocation } from '../../lib/router'
import { ErrorState, Loading, LoadMore, MemberLink, usePaged } from './shared'

const STATUSES: { value: '' | AdminClaim['status']; label: string }[] = [
  { value: '', label: 'Any status' }, { value: 'pending', label: 'Awaiting review' }, { value: 'approved', label: 'Approved' },
  { value: 'rejected', label: 'Declined' }]
const REVIEWS: { value: '' | ReviewStatus; label: string }[] = [
  { value: '', label: 'Any review flag' }, { value: 'escalated', label: 'Escalated' }, { value: 'normal', label: 'Not escalated' }]

export function EscalationPill({ claim }: { claim: AdminClaim }) {
  return claim.review_status === 'escalated' ? <span className="pill admin-pill admin-pill-warn">Escalated</span> : null
}

export default function Claims() {
  const { search } = useLocation()
  const status = (STATUSES.find(s => s.value && s.value === search.get('status'))?.value ?? '') as '' | AdminClaim['status']
  const review = (REVIEWS.find(r => r.value && r.value === search.get('review'))?.value ?? '') as '' | ReviewStatus
  const { items: claims, error, loading, loadingMore, hasMore, reload, loadMore } = usePaged(
    page => adminApi.claims({ status: status || undefined, review_status: review || undefined }, page), [status, review])

  const setFilter = (next: { status?: string; review?: string }) => {
    const qs = new URLSearchParams()
    const s = next.status ?? status, r = next.review ?? review
    if (s) qs.set('status', s)
    if (r) qs.set('review', r)
    navigate(`/admin/claims${qs.toString() ? `?${qs}` : ''}`, { replace: true })
  }

  return (
    <>
      <PageHeader title="Claims" description="Every claim in your college, newest first. Open a claim to review, reopen or escalate it and to see its history." />
      <div className="admin-filters">
        <SelectField label="Status" value={status} onChange={event => setFilter({ status: event.target.value })}>
          {STATUSES.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
        </SelectField>
        <SelectField label="Review flag" value={review} onChange={event => setFilter({ review: event.target.value })}>
          {REVIEWS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
        </SelectField>
      </div>
      {loading && !claims.length ? <Loading label="Loading claims" /> : error && !claims.length ? (
        <ErrorState error={error} onRetry={reload} what="claims" />
      ) : !claims.length ? (
        <EmptyState icon={<Inbox size={26} />} title="No claims match">Try another status or review flag.</EmptyState>
      ) : (
        <>
          <ul className="admin-list" aria-label="Claims">
            {claims.map(claim => (
              <li key={claim.id} className="admin-card admin-card-link">
                <div className="admin-card-head">
                  <h2 className="admin-card-title"><Link to={`/admin/claims/${claim.id}`} className="stretched-link">Claim #{claim.id} on “{claim.item.title}”</Link></h2>
                  <ChevronRight size={18} aria-hidden="true" className="admin-card-chevron" />
                </div>
                <div className="admin-badges">
                  <ClaimStatusBadge status={claim.status} />
                  <EscalationPill claim={claim} />
                  {claim.item.moderation_status === 'hidden' && <span className="pill admin-pill admin-pill-alert">Listing hidden</span>}
                </div>
                <p className="admin-meta">
                  <span className="admin-above-stretch">Claimant <MemberLink id={claim.claimant_id} /></span>
                  <span title={formatDateTime(claim.created_at)}>Submitted {formatRelative(claim.created_at)}</span>
                </p>
              </li>
            ))}
          </ul>
          {error && <ErrorState error={error} onRetry={reload} what="more claims" />}
          <LoadMore hasMore={hasMore} loading={loadingMore} onClick={loadMore} label="Load more claims" />
        </>
      )}
    </>
  )
}
