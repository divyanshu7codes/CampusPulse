import { ClaimRecord } from '../../api'
import { formatDateTime } from '../../lib/format'

type Step = { label: string; detail: string; state: 'done' | 'current' | 'failed' | 'upcoming' }

/** Status timeline for a claim the viewer submitted. */
export function ClaimTimeline({ claim }: { claim: ClaimRecord }) {
  const failedVerification = claim.verification_passed === false
  const steps: Step[] = [
    { label: 'Claim sent', detail: formatDateTime(claim.created_at), state: 'done' },
    {
      label: 'Private check',
      detail: claim.verification_passed === true ? 'Your answer matched' : failedVerification ? 'Your answer did not match' : 'No question set',
      state: failedVerification ? 'failed' : 'done',
    },
    {
      label: 'Finder review',
      detail: failedVerification ? 'Skipped' : claim.status === 'pending' ? 'Waiting for the finder' : claim.status === 'approved' ? `Approved ${claim.reviewed_at ? formatDateTime(claim.reviewed_at) : ''}` : `Declined ${claim.reviewed_at ? formatDateTime(claim.reviewed_at) : ''}`,
      state: failedVerification ? 'upcoming' : claim.status === 'pending' ? 'current' : claim.status === 'approved' ? 'done' : 'failed',
    },
    {
      label: 'Returned',
      detail: claim.status === 'approved' ? 'The finder has your contact details' : '—',
      state: claim.status === 'approved' ? 'done' : 'upcoming',
    },
  ]
  return (
    <ol className="timeline" aria-label="Claim progress">
      {steps.map(step => (
        <li key={step.label} className={`timeline-step is-${step.state}`} aria-current={step.state === 'current' ? 'step' : undefined}>
          <span className="timeline-dot" aria-hidden="true" />
          <span className="timeline-label">{step.label}</span>
          <span className="timeline-detail">{step.detail}</span>
        </li>
      ))}
    </ol>
  )
}
