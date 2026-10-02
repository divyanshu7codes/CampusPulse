import { useState } from 'react'
import { AlertOctagon, ArrowLeft, Check, CheckCircle2, ExternalLink, History, RotateCcw, X } from 'lucide-react'
import { adminApi, api, ClaimModerationAction } from '../../api'
import { VerificationLabel } from '../../components/claims/ClaimRow'
import { PageHeader } from '../../components/layout/PageHeader'
import { ClaimStatusBadge, StatusBadge } from '../../components/ui/Badges'
import { Button } from '../../components/ui/Button'
import { EmptyState } from '../../components/ui/Feedback'
import { SelectField, TextAreaField } from '../../components/ui/Field'
import { formatDateTime } from '../../lib/format'
import { Link } from '../../lib/router'
import { useApp } from '../../state/AppState'
import { EscalationPill } from './Claims'
import {
  Actor, actionLabel, claimEventKind, ConfirmDialog, DetailList, ErrorState, Loading, LoadMore, MemberLink, Notice,
  reasonLabel, StatePill, useAdminAction, usePaged, useResource,
} from './shared'

const REASONS: Record<ClaimModerationAction, string[]> = {
  reopen: ['new_evidence', 'incorrect_rejection', 'owner_request', 'moderation_review', 'other'],
  escalate: ['conflicting_evidence', 'duplicate_claim', 'suspicious_activity', 'ownership_dispute', 'manual_review', 'other'],
  resolve_escalation: ['verified_legitimate', 'evidence_reviewed', 'duplicate_handled', 'no_action_needed', 'other'],
}
const MODERATION_COPY: Record<ClaimModerationAction, { title: string; label: string; body: string; success: string }> = {
  reopen: { title: 'Reopen this claim?', label: 'Reopen claim', success: 'Claim reopened. It is waiting for review again.',
    body: 'The declined claim goes back to “Awaiting review” so the owner or an admin can decide again. Other claims are not reopened. The earlier decision stays in the history.' },
  escalate: { title: 'Escalate this claim?', label: 'Escalate claim', success: 'Claim escalated for extra review.',
    body: 'Flags the claim for extra manual review by admins. It does not approve or decline it, and the claimant is not told.' },
  resolve_escalation: { title: 'Resolve the escalation?', label: 'Resolve escalation', success: 'Escalation resolved.',
    body: 'Clears the extra-review flag. It does not approve or decline the claim.' },
}
const NOTE_LIMIT = 500

export default function ClaimDetail({ id }: { id: number }) {
  const { claims, refresh } = useApp()
  const claim = useResource(() => adminApi.claim(id), [id])
  const claimantId = claim.data?.claimant_id
  const claimant = useResource(() => claimantId ? adminApi.user(claimantId) : Promise.resolve(null), [claimantId])
  const history = usePaged(page => adminApi.claimHistory(id, page), [id])
  const { busy, run } = useAdminAction()
  const [decision, setDecision] = useState<'approved' | 'rejected' | null>(null)
  const [moderation, setModeration] = useState<ClaimModerationAction | null>(null)
  const [reason, setReason] = useState('')
  const [note, setNote] = useState('')

  const reloadAll = async () => { await Promise.all([claim.reload(), history.reload()]); refresh() }
  const openModeration = (action: ClaimModerationAction) => { setReason(REASONS[action][0]); setNote(''); setModeration(action) }
  const submitModeration = async () => {
    if (!moderation) return
    const ok = await run(moderation, () => adminApi.moderateClaim(id, moderation, reason, note.trim() || undefined),
      MODERATION_COPY[moderation].success, reloadAll)
    if (ok) setModeration(null)
  }
  const submitDecision = async () => {
    if (!decision) return
    const ok = await run(decision, () => api.review(id, decision),
      decision === 'approved' ? 'Claim approved. The listing is now marked as returned.' : 'Claim declined.', reloadAll)
    if (ok) setDecision(null)
  }

  const back = <Link to="/admin/claims" className="back-link"><ArrowLeft size={16} aria-hidden="true" />All claims</Link>
  if (claim.error && !claim.data) return <>{back}<ErrorState error={claim.error} onRetry={claim.reload} what="this claim" /></>
  if (!claim.data) return <>{back}<Loading label="Loading claim" /></>

  const data = claim.data
  const item = data.item
  const listingOpen = item.status === 'found' && item.moderation_status === 'active'
  const message = claims.find(c => c.id === data.id)?.message // admins already receive messages via /api/claims
  const canDecide = data.status === 'pending' && item.status === 'found'
  const canReopen = data.status === 'rejected' && listingOpen

  return (
    <>
      {back}
      <PageHeader title={`Claim #${data.id}`} description={<>On “{item.title}”</>} />
      <div className="admin-badges admin-block">
        <ClaimStatusBadge status={data.status} />
        {data.review_status === 'escalated' ? <EscalationPill claim={data} /> : <span className="pill admin-pill admin-pill-muted">Normal review</span>}
      </div>
      <div className="admin-two-col">
        <section className="admin-card" aria-labelledby="claim-title">
          <h2 id="claim-title" className="admin-section-title">Claim</h2>
          <dl className="admin-dl">
            <div><dt>Claimant</dt><dd>{claimant.data ? <><MemberLink id={data.claimant_id} /> · <span className="admin-wrap">{claimant.data.name}</span></> : <MemberLink id={data.claimant_id} />}</dd></div>
            {claimant.data && <div><dt>Claimant email</dt><dd className="admin-wrap">{claimant.data.email}</dd></div>}
            <div><dt>Private answer</dt><dd><VerificationLabel passed={data.verification_passed} /></dd></div>
            <div><dt>Submitted</dt><dd>{formatDateTime(data.created_at)}</dd></div>
            <div><dt>Last decision</dt><dd>{data.reviewed_by_id ? <>By <MemberLink id={data.reviewed_by_id} />, {formatDateTime(data.reviewed_at)}</> : 'Not reviewed yet'}</dd></div>
          </dl>
          {message && <><h3 className="admin-subtitle">Claimant’s message</h3><blockquote className="admin-quote">{message}</blockquote></>}
        </section>
        <section className="admin-card" aria-labelledby="item-title">
          <h2 id="item-title" className="admin-section-title">Listing</h2>
          <dl className="admin-dl">
            <div><dt>Title</dt><dd className="admin-wrap">{item.title}</dd></div>
            <div><dt>Category</dt><dd>{item.category}</dd></div>
            <div><dt>Report status</dt><dd><StatusBadge status={item.status} /></dd></div>
            <div><dt>Visibility</dt><dd>{item.moderation_status === 'hidden' ? <StatePill value="hidden" tone="alert" /> : <span className="pill admin-pill admin-pill-ok">Visible</span>}</dd></div>
            <div><dt>Owner</dt><dd><MemberLink id={item.owner_id} /></dd></div>
          </dl>
          <p><Link to={`/items/${data.item_id}`} className="admin-inline-link">Open listing #{data.item_id}<ExternalLink size={14} aria-hidden="true" /></Link></p>
        </section>
      </div>

      <section className="admin-card admin-block" aria-labelledby="actions-title">
        <h2 id="actions-title" className="admin-section-title">Decisions</h2>
        <div className="admin-actions">
          {canDecide && <>
            <Button icon={<Check size={16} aria-hidden="true" />} disabled={busy !== null} onClick={() => setDecision('approved')}>Approve</Button>
            <Button variant="danger" icon={<X size={16} aria-hidden="true" />} disabled={busy !== null} onClick={() => setDecision('rejected')}>Decline</Button>
          </>}
          {canReopen && <Button variant="secondary" icon={<RotateCcw size={16} aria-hidden="true" />} disabled={busy !== null} onClick={() => openModeration('reopen')}>Reopen</Button>}
          {data.review_status === 'normal'
            ? <Button variant="secondary" icon={<AlertOctagon size={16} aria-hidden="true" />} disabled={busy !== null} onClick={() => openModeration('escalate')}>Escalate</Button>
            : <Button variant="secondary" icon={<CheckCircle2 size={16} aria-hidden="true" />} disabled={busy !== null} onClick={() => openModeration('resolve_escalation')}>Resolve escalation</Button>}
        </div>
        {data.status === 'rejected' && !listingOpen && <Notice>This claim can’t be reopened: its listing is {item.moderation_status === 'hidden' ? 'hidden' : 'no longer open for claims'}.</Notice>}
        {data.status === 'pending' && item.status !== 'found' && <Notice>This listing is no longer open for claims, so the claim can’t be approved or declined.</Notice>}
      </section>

      <section className="admin-card admin-block" aria-labelledby="history-title">
        <h2 id="history-title" className="admin-section-title"><History size={18} aria-hidden="true" />History</h2>
        <p className="admin-muted">Newest first. Notes are visible to admins only.</p>
        {history.loading && !history.items.length ? <Loading label="Loading history" /> : history.error && !history.items.length ? (
          <ErrorState error={history.error} onRetry={history.reload} what="the history" />
        ) : !history.items.length ? (
          <EmptyState compact title="No decisions yet">Reviews and moderation actions will appear here.</EmptyState>
        ) : (
          <>
            <ol className="admin-timeline">
              {history.items.map(entry => (
                <li key={entry.id}>
                  <div className="admin-timeline-head">
                    <strong>{actionLabel(entry.action)}</strong>
                    <time dateTime={entry.created_at}>{formatDateTime(entry.created_at)}</time>
                  </div>
                  <p className="admin-muted">{claimEventKind(entry.action, entry.details)} · <Actor type={entry.actor_type} id={entry.actor_id} /></p>
                  <DetailList details={entry.details} />
                  {entry.note && <blockquote className="admin-quote"><span className="sr-only">Admin note: </span>{entry.note}</blockquote>}
                </li>
              ))}
            </ol>
            <LoadMore hasMore={history.hasMore} loading={history.loadingMore} onClick={history.loadMore} label="Load older history" />
          </>
        )}
      </section>

      <ConfirmDialog open={decision !== null} onClose={() => setDecision(null)} busy={busy === decision}
        tone={decision === 'approved' ? 'primary' : 'danger'} title={decision === 'approved' ? 'Approve this claim?' : 'Decline this claim?'}
        confirmLabel={decision === 'approved' ? 'Approve claim' : 'Decline claim'} onConfirm={submitDecision}
        description={decision === 'approved'
          ? <p>“{item.title}” will be marked as returned, and any other pending claims on it will be declined automatically.</p>
          : <p>The claim is closed and the listing stays open for other claims. An admin can reopen it later if needed.</p>} />

      {moderation && (
        <ConfirmDialog open onClose={() => setModeration(null)} busy={busy === moderation} title={MODERATION_COPY[moderation].title}
          confirmLabel={MODERATION_COPY[moderation].label} onConfirm={submitModeration} disabled={!reason || note.length > NOTE_LIMIT}
          description={<p>{MODERATION_COPY[moderation].body} Recorded in the audit log.</p>}>
          <SelectField label="Reason" value={reason} onChange={event => setReason(event.target.value)} data-autofocus>
            {REASONS[moderation].map(value => <option key={value} value={value}>{reasonLabel(value)}</option>)}
          </SelectField>
          <TextAreaField label="Note for other admins" optional value={note} maxLength={NOTE_LIMIT} rows={3}
            onChange={event => setNote(event.target.value)} hint={`${note.length}/${NOTE_LIMIT} characters. Plain text. Never shown to the claimant.`} />
        </ConfirmDialog>
      )}
    </>
  )
}
