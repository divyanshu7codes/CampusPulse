import { Check, Clock3, MapPin } from 'lucide-react'
import { Match } from '../../api'
import { formatDistance, formatHoursApart, percent } from '../../lib/format'
import { itemHref, SIGNAL_LABEL, SIGNAL_ORDER } from '../../lib/items'
import { Link } from '../../lib/router'
import { ConfidenceBadge, StatusBadge } from '../ui/Badges'
import { ItemPhoto } from './ItemPhoto'

/** Per-signal bars. Signals the API could not compute (null) are shown as unavailable. */
export function SignalBars({ signals, weights }: { signals: Record<string, number | null>; weights: Record<string, number> }) {
  const keys = [...SIGNAL_ORDER, ...Object.keys(signals).filter(key => !SIGNAL_ORDER.includes(key))].filter(key => key in signals)
  return (
    <ul className="signal-list" aria-label="Match signals">
      {keys.map(key => {
        const value = signals[key]
        const available = value !== null && value !== undefined
        return (
          <li key={key} className={`signal ${available ? '' : 'signal-off'}`}>
            <span className="signal-name">{SIGNAL_LABEL[key] ?? key}</span>
            <span className="signal-track" aria-hidden="true"><span className="signal-fill" style={{ width: available ? percent(value) : '0%' }} /></span>
            <span className="signal-value">{available ? percent(value) : 'n/a'}</span>
            <span className="signal-weight">{available ? `weight ${percent(weights[key])}` : 'not used'}</span>
          </li>
        )
      })}
    </ul>
  )
}

export function MatchCard({ match, onOpen }: { match: Match; onOpen?: (match: Match) => void }) {
  const unavailable = Object.entries(match.signals).filter(([, v]) => v === null).map(([k]) => SIGNAL_LABEL[k]?.toLowerCase() ?? k)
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
        <div className="match-score" aria-label={`${percent(match.score)} match score`}>
          <strong>{percent(match.score)}</strong>
          <span>match</span>
        </div>
      </div>
      <div className="match-card-facts">
        <ConfidenceBadge confidence={match.confidence} />
        <span><MapPin size={13} aria-hidden="true" />{formatDistance(match.distance_meters)}</span>
        <span><Clock3 size={13} aria-hidden="true" />{formatHoursApart(match.time_difference_hours)}</span>
      </div>
      <SignalBars signals={match.signals} weights={match.weights} />
      {match.evidence && match.evidence.length > 0 && (
        <ul className="match-evidence" aria-label="Why this might match">
          {match.evidence.map(line => <li key={line}><Check size={13} aria-hidden="true" />{line}</li>)}
        </ul>
      )}
      {unavailable.length > 0 && (
        <p className="match-card-note">Not scored: {unavailable.join(', ')}. The remaining signals were re-weighted.</p>
      )}
    </article>
  )
}
