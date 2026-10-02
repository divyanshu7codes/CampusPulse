import { useEffect } from 'react'
import { CircleMarker, MapContainer, Popup, TileLayer, useMap } from 'react-leaflet'
import { latLngBounds } from 'leaflet'
import 'leaflet/dist/leaflet.css' // with the map code, not on every page (loaded through LazyMaps)
import { Item } from '../../api'
import { itemHref, STATUS_LABEL } from '../../lib/items'
import { Link } from '../../lib/router'
import { useApp } from '../../state/AppState'

export const MARKER_COLOR = {
  lost: { color: '#8a4f0e', fillColor: '#d38d35' },
  found: { color: '#1f5a3f', fillColor: '#4f9a72' },
  resolved: { color: '#4e5b66', fillColor: '#8b98a3' },
}

function FitToItems({ items }: { items: Item[] }) {
  const map = useMap()
  const key = items.map(item => item.id).join(',')
  useEffect(() => {
    if (items.length === 0) return
    if (items.length === 1) { map.setView([items[0].latitude, items[0].longitude], 16); return }
    map.fitBounds(latLngBounds(items.map(item => [item.latitude, item.longitude] as [number, number])), { padding: [36, 36], maxZoom: 17 })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, map])
  return null
}

/** Campus map of reports. Only open (lost/found) reports are plotted, as before. */
export function ItemsMap({ items, height = 520 }: { items: Item[]; height?: number | string }) {
  const { campusCenter } = useApp()
  const open = items.filter(item => item.status !== 'resolved')
  return (
    <div className="map-frame" style={{ height }}>
      <MapContainer center={campusCenter} zoom={15} scrollWheelZoom={false} style={{ height: '100%', width: '100%' }}>
        <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
        <FitToItems items={open} />
        {open.map(item => (
          <CircleMarker key={item.id} center={[item.latitude, item.longitude]} radius={9} pathOptions={{ ...MARKER_COLOR[item.status], fillOpacity: 0.9, weight: 2 }}>
            <Popup>
              <div className="map-popup">
                <span className={`status-badge status-${item.status}`}>{STATUS_LABEL[item.status].toUpperCase()}</span>
                <b>{item.title}</b>
                <span>{item.location_name}</span>
                <Link to={itemHref(item)}>View report</Link>
              </div>
            </Popup>
          </CircleMarker>
        ))}
      </MapContainer>
      <div className="map-legend" aria-hidden="true">
        <span><i className="dot dot-lost" />Lost</span>
        <span><i className="dot dot-found" />Found</span>
      </div>
    </div>
  )
}

/** Small non-interactive-ish map for a single report. */
export function ItemLocationMap({ item }: { item: Item }) {
  return (
    <div className="map-frame map-small">
      <MapContainer center={[item.latitude, item.longitude]} zoom={16} scrollWheelZoom={false} style={{ height: '100%', width: '100%' }}>
        <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
        <CircleMarker center={[item.latitude, item.longitude]} radius={10} pathOptions={{ ...MARKER_COLOR[item.status], fillOpacity: 0.9, weight: 2 }} />
      </MapContainer>
    </div>
  )
}
