import { Check, Clock3, MapPin, Tag } from 'lucide-react'
import { Match, MatchGroup, MatchSignal } from '../../api'
import { formatDistance, formatHoursApart, percent } from '../../lib/format'
import { CONTEXT_SIGNALS, ITEM_SIGNALS, itemHref, SIGNAL_LABEL } from '../../lib/items'
import { Link } from '../../lib/router'
import { ConfidenceBadge, StatusBadge } from '../ui/Badges'
import { ItemPhoto } from './ItemPhoto'

const STRENGTH_LABEL = { strong: 'Strong', moderate: 'Moderate', weak: 'Weak' } as const
// Evidence lines already shown in the Context group are not repeated in the list below it.
const CONTEXT_EVIDENCE = /^(About .* apart|Reported |Both items have the same category)/

function categoryText(value: number | null | undefined) {
  if (value === null || value === undefined) return 'Category not compared'
  if (value >= 0.999) return 'Same category'
  if (value === 0.5) return 'Both marked “Other”'
  return value > 0 ? 'Similar category' : 'Different category'
}

function GroupHead({ group }: { group: MatchGroup | undefined }) {
  if (!group) return null
  return (
    <div className="match-group-head">
      <span className="match-group-name">{group.label}</span>
      {group.strength
        ? <span className={`match-strength match-strength-${group.strength}`}>{STRENGTH_LABEL[group.strength]} · {percent(group.score)}</span>
        : <span className="match-strength">Not measured</span>}
    </div>
  )
}

function SignalRow({ signal }: { signal: MatchSignal }) {
  return (
    <li className="match-signal">
      <span className="match-signal-name">{SIGNAL_LABEL[signal.key] ?? signal.label}</span>
      <span className="signal-track" aria-hidden="true"><span className="signal-fill" style={{ width: percent(signal.value) }} /></span>
      <span className="match-signal-strength">{signal.strength ? STRENGTH_LABEL[signal.strength] : ''}</span>
    </li>
  )
}

/** Grouped, plain-language explanation: what the items have in common, then where and when. */
export function MatchExplanation({ match }: { match: Match }) {
  const details = match.signal_details ?? []
  const byKey = Object.fromEntries(details.map(signal => [signal.key, signal]))
  const groups = Object.fromEntries((match.groups ?? []).map(group => [group.key, group]))
  const measured = ITEM_SIGNALS.map(key => byKey[key]).filter((s): s is MatchSignal => Boolean(s && s.value !== null))
  const missing = ITEM_SIGNALS.filter(key => !byKey[key] || byKey[key].value === null).map(key => SIGNAL_LABEL[key].toLowerCase())
  const extra = (match.evidence ?? []).filter(line => !CONTEXT_EVIDENCE.test(line))
  const category = byKey[CONTEXT_SIGNALS[0]]?.value
  return (
    <div className="match-groups">
      <section className="match-group" aria-label="Item similarity">
        <GroupHead group={groups.item} />
        {measured.length > 0 && <ul className="match-signal-list">{measured.map(signal => <SignalRow key={signal.key} signal={signal} />)}</ul>}
        {missing.length > 0 && <p className="match-card-note">Not available: {missing.join(', ')}.</p>}
      </section>
      <section className="match-group" aria-label="Context">
        <GroupHead group={groups.context} />
        <ul className="match-context-list">
          <li><Tag size={13} aria-hidden="true" />{categoryText(category)}</li>
          <li><MapPin size={13} aria-hidden="true" />{formatDistance(match.distance_meters).replace(' away', ' apart')}</li>
          <li><Clock3 size={13} aria-hidden="true" />{formatHoursApart(match.time_difference_hours)}</li>
        </ul>
      </section>
      {extra.length > 0 && (
        <ul className="match-evidence" aria-label="Why this might match">
          {extra.map(line => <li key={line}><Check size={13} aria-hidden="true" />{line}</li>)}
        </ul>
      )}
    </div>
  )
}

export function MatchCard({ match, onOpen }: { match: Match; onOpen?: (match: Match) => void }) {
  return (
    <article className="match-card">
      <div className="match-card-head">
        <ItemPhoto item={match.item} size="thumb" />
        <div className="match-card-title">
          <h4><Link to={itemHref(match.item)} onClick={() => onOpen?.(match)}>{match.item.title}</Link></h4>
          <div className="match-card-sub">
            <StatusBadge status={match.item.status} />
            <span><MapPin size={13} aria-hidden="true" />{match.item.location_name}</span>
          </div>
        </div>
        <div className="match-score" aria-label={`${percent(match.score)} possible match`}>
          <strong>{percent(match.score)}</strong>
          <span>match</span>
        </div>
      </div>
      <div className="match-card-facts">
        <ConfidenceBadge confidence={match.confidence} />
      </div>
      <MatchExplanation match={match} />
    </article>
  )
}
