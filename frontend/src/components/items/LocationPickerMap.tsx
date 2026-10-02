import { useEffect } from 'react'
import { CircleMarker, MapContainer, TileLayer, useMap, useMapEvents } from 'react-leaflet'
import 'leaflet/dist/leaflet.css'

/*
 * The Leaflet part of LocationPicker, in its own module so Leaflet (and its CSS) is only downloaded on pages
 * that show a map. Loaded through LazyMaps; all location logic (geolocation, status, manual entry) stays in
 * LocationPicker.
 */

export type LocationPickerMapProps = {
  /** Where the map opens: the current pin if valid, otherwise the campus centre (read on mount, as before). */
  center: [number, number]
  pin: [number, number] | null
  touch: boolean
  panning: boolean
  onPick: (lat: number, lng: number) => void
}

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

/** On touch screens one-finger drags scroll the page; panning is switched on only while "Move map" is pressed. */
function TouchPanning({ enabled }: { enabled: boolean }) {
  const map = useMap()
  useEffect(() => {
    if (enabled) map.dragging.enable()
    else map.dragging.disable()
  }, [enabled, map])
  return null
}

export default function LocationPickerMap({ center, pin, touch, panning, onPick }: LocationPickerMapProps) {
  return (
    <MapContainer center={center} zoom={16} scrollWheelZoom={false} style={{ height: '100%', width: '100%' }}>
      <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
      <ClickToPlace onPick={onPick} />
      {touch && <TouchPanning enabled={panning} />}
      {pin && <><CircleMarker center={pin} radius={11} pathOptions={{ color: '#1b4432', fillColor: '#3d7a5c', fillOpacity: 0.85, weight: 3 }} /><Recenter lat={pin[0]} lng={pin[1]} /></>}
    </MapContainer>
  )
}
