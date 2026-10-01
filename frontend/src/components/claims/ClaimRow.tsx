import { useState } from 'react'
import { Check, Mail, ShieldAlert, ShieldCheck, ShieldQuestion, X } from 'lucide-react'
import { ClaimRecord } from '../../api'
import { formatDateTime, formatRelative } from '../../lib/format'
import { itemHref } from '../../lib/items'
import { Link } from '../../lib/router'
import { Avatar, ClaimStatusBadge } from '../ui/Badges'
import { Button } from '../ui/Button'
import { Modal } from '../ui/Modal'
import { useReview } from './useReview'

export function VerificationLabel({ passed }: { passed: boolean | null }) {
  if (passed === true) return <span className="verify verify-pass"><ShieldCheck size={15} aria-hidden="true" />Private answer matched</span>
  if (passed === false) return <span className="verify verify-fail"><ShieldAlert size={15} aria-hidden="true" />Private answer did not match</span>
  return <span className="verify verify-manual"><ShieldQuestion size={15} aria-hidden="true" />No private question, manual review</span>
}

/**
 * A claim as seen by the item owner or an admin. Claimant name/email are only
 * present in the API response for owners/admins, so they are optional here.
 */
export function ClaimRow({ claim, itemTitle, canReview, showItem = true }: { claim: ClaimRecord; itemTitle: string; canReview: boolean; showItem?: boolean }) {
  const { review, busyId } = useReview()
  const [confirm, setConfirm] = useState<'approved' | 'rejected' | null>(null)
  const name = claim.claimant_name || 'Claimant'
  const pending = claim.status === 'pending'

  const submit = async () => {
    if (!confirm) return
    const ok = await review(claim.id, confirm)
    if (ok) setConfirm(null)
  }

  return (
    <article className={`claim-row claim-${claim.status}`}>
      <div className="claim-row-main">
        <div className="claim-row-who">
          <Avatar name={name} size={36} />
          <div>
            <p className="claim-row-name">{name}</p>
            {claim.claimant_email && <a className="claim-row-email" href={`mailto:${claim.claimant_email}`}><Mail size={13} aria-hidden="true" />{claim.claimant_email}</a>}
          </div>
          <ClaimStatusBadge status={claim.status} />
        </div>
        {showItem && <p className="claim-row-item">Claim on <Link to={itemHref(claim.item_id)}>{itemTitle}</Link></p>}
        <blockquote className="claim-row-message">{claim.message}</blockquote>
        <div className="claim-row-meta">
          <VerificationLabel passed={claim.verification_passed} />
          <span title={formatDateTime(claim.created_at)}>Submitted {formatRelative(claim.created_at)}</span>
          {claim.reviewed_at && <span title={formatDateTime(claim.reviewed_at)}>Reviewed {formatRelative(claim.reviewed_at)}</span>}
        </div>
      </div>
      {pending && canReview && (
        <div className="claim-row-actions">
          <Button variant="primary" size="sm" icon={<Check size={15} aria-hidden="true" />} onClick={() => setConfirm('approved')} disabled={busyId !== null}>Approve</Button>
          <Button variant="secondary" size="sm" icon={<X size={15} aria-hidden="true" />} onClick={() => setConfirm('rejected')} disabled={busyId !== null}>Decline</Button>
        </div>
      )}
      <Modal
        open={confirm !== null}
        onClose={() => setConfirm(null)}
        title={confirm === 'approved' ? `Approve ${name}’s claim?` : `Decline ${name}’s claim?`}
        description={confirm === 'approved'
          ? <p>“{itemTitle}” will be marked as returned, and any other pending claims on it will be declined. This can’t be undone.</p>
          : <p>The claim will be closed and “{itemTitle}” stays open for other claims. This can’t be undone.</p>}
        footer={<>
          <Button variant="ghost" onClick={() => setConfirm(null)}>Cancel</Button>
          <Button variant={confirm === 'approved' ? 'primary' : 'danger'} loading={busyId === claim.id} onClick={submit} data-autofocus>
            {confirm === 'approved' ? 'Approve claim' : 'Decline claim'}
          </Button>
        </>}
      >
        <blockquote className="claim-row-message">{claim.message}</blockquote>
        <VerificationLabel passed={claim.verification_passed} />
      </Modal>
    </article>
  )
}
