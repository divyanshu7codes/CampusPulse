import { Item, Match } from '../../api'
import { STATUS_LABEL } from '../../lib/items'

export function StatusBadge({ status, className }: { status: Item['status']; className?: string }) {
  return <span className={`status-badge status-${status} ${className ?? ''}`}>{STATUS_LABEL[status].toUpperCase()}</span>
}

const CONFIDENCE_LABEL = { high: 'High confidence', medium: 'Medium confidence', low: 'Low confidence' }

export function ConfidenceBadge({ confidence }: { confidence: Match['confidence'] }) {
  return (
    <span className={`confidence confidence-${confidence}`}>
      <span className="confidence-dots" aria-hidden="true">
        <i /><i className={confidence !== 'low' ? 'on' : ''} /><i className={confidence === 'high' ? 'on' : ''} />
      </span>
      {CONFIDENCE_LABEL[confidence]}
    </span>
  )
}

type ClaimStatus = 'pending' | 'approved' | 'rejected'
const CLAIM_LABEL: Record<ClaimStatus, string> = { pending: 'Awaiting review', approved: 'Approved', rejected: 'Declined' }

export function ClaimStatusBadge({ status }: { status: ClaimStatus }) {
  return <span className={`pill pill-claim-${status}`}>{CLAIM_LABEL[status]}</span>
}

export function Avatar({ name, size = 32 }: { name: string; size?: number }) {
  const initials = name.trim().split(/\s+/).slice(0, 2).map(part => part[0]?.toUpperCase() ?? '').join('') || '?'
  return <span className="avatar" style={{ width: size, height: size, fontSize: Math.round(size * 0.38) }} aria-hidden="true">{initials}</span>
}
