import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Hand, Info, LocateFixed } from 'lucide-react'
import { useApp } from '../../state/AppState'
import { Button } from '../ui/Button'
import { LocationPickerMap } from './LazyMaps'

export type Coordinates = { latitude: string; longitude: string }

/** What the location controls are doing; drives the status line under them. */
type Status = 'idle' | 'locating' | 'found' | 'denied' | 'unavailable' | 'timeout' | 'insecure' | 'unsupported' | 'manual'

const STATUS: Record<Exclude<Status, 'idle'>, { tone: 'info' | 'success' | 'warning'; text: string }> = {
  locating: { tone: 'info', text: 'Finding your location…' },
  found: { tone: 'success', text: 'Pin set to your current location. Move it if the item was somewhere else.' },
  denied: { tone: 'warning', text: 'Location access is blocked for this site. Allow it in your browser’s site settings, or tap the map or enter coordinates below.' },
  unavailable: { tone: 'warning', text: 'Your device couldn’t work out where it is right now. Try again, or tap the map or enter coordinates below.' },
  timeout: { tone: 'warning', text: 'Finding your location took too long. Try again, or tap the map or enter coordinates below.' },
  insecure: { tone: 'warning', text: 'Browsers only share your location on secure (https://) pages, and this page isn’t one. Tap the map or enter coordinates below.' },
  unsupported: { tone: 'warning', text: 'This browser can’t share its location. Tap the map or enter coordinates below.' },
  manual: { tone: 'info', text: 'Using the coordinates you entered.' },
}
/** Outcomes where the manual coordinates are the way forward, so they are shown open. */
const FALLBACK = new Set<Status>(['denied', 'unavailable', 'timeout', 'insecure', 'unsupported'])
const RETRYABLE = new Set<Status>(['unavailable', 'timeout'])
const STATUS_ICON = { success: CheckCircle2, warning: AlertTriangle, info: Info }
/** GeolocationPositionError codes: 1 permission denied, 2 position unavailable, 3 timeout. */
const FAILURE: Record<number, Status> = { 1: 'denied', 2: 'unavailable', 3: 'timeout' }

const round = (value: number) => String(Math.round(value * 1e6) / 1e6)
const coarsePointer = () => typeof window !== 'undefined' && window.matchMedia?.('(pointer: coarse)').matches

/**
 * Click/tap the map (or use the device location) to set the report position.
 * It still produces the same latitude/longitude values the form always sent;
 * the exact numbers stay editable for precision. Positions are never stored or logged.
 */
export function LocationPicker({ value, onChange, error }: { value: Coordinates; onChange: (next: Coordinates) => void; error?: string }) {
  const { campusCenter } = useApp()
  const [status, setStatus] = useState<Status>('idle')
  const [coordsOpen, setCoordsOpen] = useState(false)
  const [touch] = useState(coarsePointer)
  const [panning, setPanning] = useState(false)
  // Each request gets a number; a late answer is ignored once the person has placed the pin themselves.
  const request = useRef(0)
  useEffect(() => () => { request.current++ }, [])
  const lat = Number(value.latitude)
  const lng = Number(value.longitude)
  const valid = Number.isFinite(lat) && Number.isFinite(lng) && Math.abs(lat) <= 90 && Math.abs(lng) <= 180 && value.latitude !== '' && value.longitude !== ''
  const locating = status === 'locating'

  const settle = (next: Status) => {
    setStatus(next)
    if (FALLBACK.has(next)) setCoordsOpen(true)
  }
  const pick = (la: number, ln: number) => onChange({ latitude: round(la), longitude: round(ln) })
  const pickOnMap = (la: number, ln: number) => {
    request.current++
    setStatus('idle')
    pick(la, ln)
  }
  const typeCoordinate = (next: Coordinates) => {
    request.current++
    setStatus('manual')
    onChange(next)
  }

  const useDevice = () => {
    // Only secure contexts (https://, or localhost) may use geolocation; a LAN http:// address cannot.
    if (!window.isSecureContext) { settle('insecure'); return }
    if (!('geolocation' in navigator)) { settle('unsupported'); return }
    const attempt = ++request.current
    setStatus('locating')
    navigator.geolocation.getCurrentPosition(
      position => {
        if (attempt !== request.current) return
        pick(position.coords.latitude, position.coords.longitude)
        setStatus('found')
      },
      failure => {
        if (attempt !== request.current) return
        settle(FAILURE[failure.code] ?? 'unavailable')
      },
      { enableHighAccuracy: true, timeout: 10_000 },
    )
  }

  const shown = status === 'idle' ? null : STATUS[status]
  const StatusIcon = shown ? STATUS_ICON[shown.tone] : Info
  const locateButton = (
    <Button variant="secondary" size="sm" icon={<LocateFixed size={15} aria-hidden="true" />} onClick={useDevice} loading={locating}>
      {RETRYABLE.has(status) ? 'Try again' : 'Use my location'}
    </Button>
  )

  return (
    <div className={`location-picker ${error ? 'field-invalid' : ''}`}>
      <div className="location-picker-bar">
        <p className="field-hint" id="map-hint">
          {touch
            ? 'Tap the map where it happened. Pinch to zoom, or press “Move map” to pan. The pin sets the coordinates used for matching.'
            : 'Click the map where it happened. The pin sets the coordinates used for matching.'}
        </p>
        {touch ? (
          <div className="location-picker-actions">
            <Button variant="secondary" size="sm" icon={<Hand size={15} aria-hidden="true" />} aria-pressed={panning} onClick={() => setPanning(v => !v)}>
              {panning ? 'Done moving' : 'Move map'}
            </Button>
            {locateButton}
          </div>
        ) : locateButton}
      </div>
      <p className={shown ? `location-status location-status-${shown.tone}` : 'location-status'} role="status" aria-live="polite">
        {shown && <><StatusIcon size={15} aria-hidden="true" /><span>{shown.text}</span></>}
      </p>
      <div className={`map-frame map-picker ${touch && panning ? 'is-panning' : ''}`} aria-describedby="map-hint">
        <LocationPickerMap center={valid ? [lat, lng] : campusCenter} pin={valid ? [lat, lng] : null} touch={touch} panning={panning} onPick={pickOnMap} />
      </div>
      <details className="coords-details" open={coordsOpen} onToggle={event => setCoordsOpen(event.currentTarget.open)}>
        <summary>Enter exact coordinates</summary>
        <div className="coord-grid">
          <label className="field">
            <span className="field-label">Latitude</span>
            <input className="input" type="number" step="any" min={-90} max={90} value={value.latitude} onChange={event => typeCoordinate({ ...value, latitude: event.target.value })} required />
          </label>
          <label className="field">
            <span className="field-label">Longitude</span>
            <input className="input" type="number" step="any" min={-180} max={180} value={value.longitude} onChange={event => typeCoordinate({ ...value, longitude: event.target.value })} required />
          </label>
        </div>
      </details>
      {error && <p className="field-error" role="alert">{error}</p>}
    </div>
  )
}
