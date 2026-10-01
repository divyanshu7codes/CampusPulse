import { Link } from '../../lib/router'

/** Custom mark: a map pin with a pulse line running through it. */
export function BrandMark({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" className="brand-mark">
      <rect width="32" height="32" rx="8" fill="var(--brand)" />
      <path d="M16 6.5c-4.1 0-7.2 3-7.2 7 0 5.2 7.2 12 7.2 12s7.2-6.8 7.2-12c0-4-3.1-7-7.2-7Z" fill="none" stroke="var(--brand-contrast)" strokeWidth="1.8" strokeLinejoin="round" />
      <path d="M10.6 13.6h2.6l1.5-2.6 2.4 5 1.4-2.4h2.9" fill="none" stroke="var(--pulse)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

export function Brand({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <Link to="/" className="brand" aria-label="CampusPulse home" onClick={onNavigate}>
      <BrandMark />
      <span className="brand-name">CampusPulse</span>
    </Link>
  )
}
