import { Component, lazy, ReactNode, Suspense } from 'react'
import type { Item } from '../../api'
import type { LocationPickerMapProps } from './LocationPickerMap'

/*
 * Leaflet (~150 KB) and its CSS are only downloaded on pages that actually show a map. Each placeholder is
 * the map's own frame at its final size, so loading never shifts the page. If the map code can't be
 * downloaded (offline, or a new deploy replaced it), only the map area says so; the rest of the page,
 * including manual coordinates on the report form, keeps working.
 */

const ITEMS_MAP_HEIGHT = 520 // ItemsMap's own default height
const loadItemsMaps = () => import('./ItemsMap')
const ItemsMapChunk = lazy(() => loadItemsMaps().then(module => ({ default: module.ItemsMap })))
const ItemLocationMapChunk = lazy(() => loadItemsMaps().then(module => ({ default: module.ItemLocationMap })))
const LocationPickerMapChunk = lazy(() => import('./LocationPickerMap'))

/** Catches a failed map download so only the map area shows a message (in the same fixed-size frame). */
class MapBoundary extends Component<{ children: ReactNode; frame: (content: ReactNode) => ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    return this.state.failed ? this.props.frame(<p className="map-loading">The map couldn’t load. Reload the page to try again.</p>) : this.props.children
  }
}

const Loading = () => <p className="map-loading">Loading map…</p>

function LazyMap({ frame, children }: { frame: (content: ReactNode) => ReactNode; children: ReactNode }) {
  return <MapBoundary frame={frame}><Suspense fallback={frame(<Loading />)}>{children}</Suspense></MapBoundary>
}

export function ItemsMap({ items, height = ITEMS_MAP_HEIGHT }: { items: Item[]; height?: number | string }) {
  return (
    <LazyMap frame={content => <div className="map-frame" style={{ height }}>{content}</div>}>
      <ItemsMapChunk items={items} height={height} />
    </LazyMap>
  )
}

export function ItemLocationMap({ item }: { item: Item }) {
  return (
    <LazyMap frame={content => <div className="map-frame map-small">{content}</div>}>
      <ItemLocationMapChunk item={item} />
    </LazyMap>
  )
}

/** Rendered inside LocationPicker's own fixed-height .map-picker frame, so no extra frame here. */
export function LocationPickerMap(props: LocationPickerMapProps) {
  return (
    <LazyMap frame={content => content}>
      <LocationPickerMapChunk {...props} />
    </LazyMap>
  )
}
