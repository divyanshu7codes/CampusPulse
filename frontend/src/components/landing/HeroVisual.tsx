import { Clock3, Lock, MapPin, Sparkles } from 'lucide-react'

/*
 * Illustrative product mock (not live data): a lost report and a found report
 * joined by a match card. The bars use the real signal names, and the score is
 * the real two-group formula with the initial weights:
 * item    = (.35*.90 + .25*.78 + .10*.95) / .70 ≈ .864   (no brand text or labels measured)
 * context = .40*1 + .35*.96 + .25*.92 ≈ .966
 * score   = .65*.864 + .35*.966 ≈ 0.90
 */
const SIGNALS = [
  { name: 'Photo', value: 90 },
  { name: 'Description', value: 78 },
  { name: 'Colour', value: 95 },
  { name: 'Category', value: 100 },
  { name: 'Location', value: 96 },
  { name: 'Time', value: 92 },
]

function BackpackArt({ variant }: { variant: 'lost' | 'found' }) {
  return (
    <svg viewBox="0 0 96 72" className="hv-art" preserveAspectRatio="xMidYMid meet" aria-hidden="true">
      <rect width="96" height="72" fill={variant === 'lost' ? 'var(--hv-tile-lost)' : 'var(--hv-tile-found)'} />
      <g transform={variant === 'found' ? 'rotate(-9 48 40)' : undefined}>
        <path d="M38 20v-4a10 10 0 0 1 20 0v4" fill="none" stroke="#2a312d" strokeWidth="3" strokeLinecap="round" />
        <rect x="28" y="19" width="40" height="44" rx="11" fill="#2b3330" />
        <rect x="34" y="40" width="28" height="16" rx="5" fill="#3a4440" />
        <path d="M34 47h28" stroke="#56615c" strokeWidth="1.5" />
        <rect x="45" y="27" width="6" height="2.5" rx="1.25" fill="#56615c" />
        {variant === 'found' && <><circle cx="66" cy="44" r="4.5" fill="none" stroke="#c9a227" strokeWidth="2" /><rect x="64" y="48" width="5" height="8" rx="1.5" fill="#d8b23a" /></>}
      </g>
    </svg>
  )
}

export function HeroVisual() {
  return (
    <figure className="hero-visual" aria-label="Example: a lost backpack report and a found backpack report, linked by a 90% possible match.">
      <svg className="hv-links" viewBox="0 0 560 520" preserveAspectRatio="none" aria-hidden="true">
        <path className="hv-path hv-path-a" pathLength={1} d="M120 168 C 120 250, 210 268, 300 268" />
        <path className="hv-path hv-path-b" pathLength={1} d="M300 268 C 210 268, 140 300, 140 372" />
        <circle className="hv-node" cx="300" cy="268" r="6" />
      </svg>

      <div className="hv-card hv-lost" aria-hidden="true">
        <BackpackArt variant="lost" />
        <div className="hv-card-body">
          <span className="status-badge status-lost">LOST</span>
          <p className="hv-title">Black backpack</p>
          <p className="hv-meta"><MapPin size={12} />Main library, 2nd floor</p>
          <p className="hv-meta"><Clock3 size={12} />Today, 2:10 pm</p>
        </div>
      </div>

      <div className="hv-match" aria-hidden="true">
        <div className="hv-match-head">
          <span className="hv-match-label"><Sparkles size={14} />Possible match</span>
          <span className="hv-score">90%</span>
        </div>
        <ul className="hv-bars">
          {SIGNALS.map((signal, index) => (
            <li key={signal.name}>
              <span>{signal.name}</span>
              <span className="hv-track"><span className="hv-fill" style={{ width: `${signal.value}%`, animationDelay: `${1.45 + index * 0.08}s` }} /></span>
            </li>
          ))}
        </ul>
        <p className="hv-match-foot"><span>High confidence</span><span>140 m apart</span><span>2 h apart</span></p>
      </div>

      <div className="hv-card hv-found" aria-hidden="true">
        <BackpackArt variant="found" />
        <div className="hv-card-body">
          <span className="status-badge status-found">FOUND</span>
          <p className="hv-title">Backpack with a keyring</p>
          <p className="hv-meta"><MapPin size={12} />Library reading room</p>
          <p className="hv-meta"><Lock size={12} />Private question set</p>
        </div>
      </div>
      <figcaption className="sr-only">Illustration of how CampusPulse links a lost report to a found report.</figcaption>
    </figure>
  )
}
