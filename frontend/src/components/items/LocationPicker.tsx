import { useEffect, useState } from 'react'
import { CircleMarker, MapContainer, TileLayer, useMap, useMapEvents } from 'react-leaflet'
import { LocateFixed } from 'lucide-react'
import { useApp } from '../../state/AppState'
import { Button } from '../ui/Button'

export type Coordinates = { latitude: string; longitude: string }

function ClickToPlace({ onPick }: { onPick: (lat: number, lng: number) => void }) {
  useMapEvents({ click: event => onPick(event.latlng.lat, event.latlng.lng) })
  return null
}

function Recenter({ lat, lng }: { lat: number; lng: number }) {
  const map = useMap()
  useEffect(() => {
    if (!map.getBounds().contains([lat, lng])) map.setView([lat, lng])
  }, [lat, lng, map])
  return null
}

const round = (value: number) => String(Math.round(value * 1e6) / 1e6)

/**
 * Click the map (or use the device location) to set the report position.
 * It still produces the same latitude/longitude values the form always sent;
 * the exact numbers stay editable for precision.
 */
export function LocationPicker({ value, onChange, error }: { value: Coordinates; onChange: (next: Coordinates) => void; error?: string }) {
  const { campusCenter } = useApp()
  const [locating, setLocating] = useState(false)
  const [geoError, setGeoError] = useState('')
  const lat = Number(value.latitude)
  const lng = Number(value.longitude)
  const valid = Number.isFinite(lat) && Number.isFinite(lng) && Math.abs(lat) <= 90 && Math.abs(lng) <= 180 && value.latitude !== '' && value.longitude !== ''

  const pick = (la: number, ln: number) => onChange({ latitude: round(la), longitude: round(ln) })

  const useDevice = () => {
    if (!('geolocation' in navigator)) { setGeoError('This browser cannot share its location. Click the map instead.'); return }
    setLocating(true)
    setGeoError('')
    navigator.geolocation.getCurrentPosition(
      position => { setLocating(false); pick(position.coords.latitude, position.coords.longitude) },
      () => { setLocating(false); setGeoError('Location permission was not granted. Click the map instead.') },
      { enableHighAccuracy: true, timeout: 10_000 },
    )
  }

  return (
    <div className={`location-picker ${error ? 'field-invalid' : ''}`}>
      <div className="location-picker-bar">
        <p className="field-hint" id="map-hint">Click the map where it happened. The pin sets the coordinates used for matching.</p>
        <Button variant="secondary" size="sm" icon={<LocateFixed size={15} aria-hidden="true" />} onClick={useDevice} loading={locating}>Use my location</Button>
      </div>
      <div className="map-frame map-picker" aria-describedby="map-hint">
        <MapContainer center={valid ? [lat, lng] : campusCenter} zoom={16} scrollWheelZoom={false} style={{ height: '100%', width: '100%' }}>
          <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
          <ClickToPlace onPick={pick} />
          {valid && <><CircleMarker center={[lat, lng]} radius={11} pathOptions={{ color: '#1b4432', fillColor: '#3d7a5c', fillOpacity: 0.85, weight: 3 }} /><Recenter lat={lat} lng={lng} /></>}
        </MapContainer>
      </div>
      {geoError && <p className="field-error" role="alert">{geoError}</p>}
      <details className="coords-details">
        <summary>Enter exact coordinates</summary>
        <div className="coord-grid">
          <label className="field">
            <span className="field-label">Latitude</span>
            <input className="input" type="number" step="any" min={-90} max={90} value={value.latitude} onChange={event => onChange({ ...value, latitude: event.target.value })} required />
          </label>
          <label className="field">
            <span className="field-label">Longitude</span>
            <input className="input" type="number" step="any" min={-180} max={180} value={value.longitude} onChange={event => onChange({ ...value, longitude: event.target.value })} required />
          </label>
        </div>
      </details>
      {error && <p className="field-error" role="alert">{error}</p>}
    </div>
  )
}
