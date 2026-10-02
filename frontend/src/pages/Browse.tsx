import { useEffect, useState } from 'react'
import { LayoutGrid, Map as MapIcon, PackageOpen, PackageSearch, RefreshCw, Search, X } from 'lucide-react'
import { api, Item } from '../api'
import { ItemCard, ItemCardSkeleton } from '../components/items/ItemCard'
import { ItemsMap } from '../components/items/LazyMaps'
import { PageHeader } from '../components/layout/PageHeader'
import { Button, IconButton, LinkButton } from '../components/ui/Button'
import { Alert, EmptyState } from '../components/ui/Feedback'
import { CATEGORIES, matchesText } from '../lib/items'
import { navigate, useLocation } from '../lib/router'
import { useApp } from '../state/AppState'
import { SignInGate } from './Gate'

const STATUS_TABS = [
  { key: 'all', label: 'All' },
  { key: 'lost', label: 'Lost' },
  { key: 'found', label: 'Found' },
  { key: 'resolved', label: 'Returned' },
] as const

/** Server-side search also covers safe photo details (colours, labels, brand/model words). */
function usePhotoSearch(query: string, enabled: boolean) {
  const [found, setFound] = useState<Item[]>([])
  useEffect(() => {
    const q = query.trim()
    if (!enabled || !q) { setFound([]); return }
    let active = true
    const timer = window.setTimeout(() => {
      api.searchItems(q.slice(0, 100)).then(rows => { if (active) setFound(rows) }).catch(() => { if (active) setFound([]) })
    }, 300)
    return () => { active = false; window.clearTimeout(timer) }
  }, [query, enabled])
  return found
}

export default function Browse() {
  const { user, sessionLoading, items, itemsLoading, itemsError, refresh } = useApp()
  const { search } = useLocation()
  const status = search.get('status') ?? 'all'
  const query = search.get('q') ?? ''
  const category = search.get('category') ?? ''
  const view = search.get('view') === 'map' ? 'map' : 'grid'

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(search)
    if (!value || (key === 'status' && value === 'all') || (key === 'view' && value === 'grid')) next.delete(key)
    else next.set(key, value)
    const qs = next.toString()
    navigate(`/browse${qs ? `?${qs}` : ''}`, { replace: true })
  }

  const photoMatches = usePhotoSearch(query, Boolean(user))
  const photoIds = new Set(photoMatches.map(item => item.id))
  const pool = [...items, ...photoMatches.filter(match => !items.some(item => item.id === match.id))]
  const byText = pool.filter(item => (matchesText(item, query) || photoIds.has(item.id)) && (!category || item.category === category))
  const shown = byText.filter(item => status === 'all' || item.status === status)
  const count = (key: string) => (key === 'all' ? byText.length : byText.filter(item => item.status === key).length)
  const filtered = Boolean(query || category || status !== 'all')
  const initialLoading = itemsLoading && items.length === 0

  if (!user) return <SignInGate loading={sessionLoading} title="Browse reports" text="Reports are only visible to signed-in members of your college." />

  return (
    <div className="container page">
      <PageHeader
        title="Browse reports"
        description={<><span className="pill pill-neutral">{user.college.name}</span> Everything reported at your college, newest first. Open a report to see its likely matches.</>}
        actions={<>
          <LinkButton to="/report/lost" variant="secondary" icon={<Search size={16} aria-hidden="true" />}>Report lost</LinkButton>
          <LinkButton to="/report/found" icon={<PackageOpen size={16} aria-hidden="true" />}>Report found</LinkButton>
        </>}
      />

      <div className="toolbar" role="search">
        <div className="segmented" role="group" aria-label="Filter by status">
          {STATUS_TABS.map(tab => (
            <button key={tab.key} type="button" aria-pressed={status === tab.key} onClick={() => setParam('status', tab.key)}>
              {tab.label}<span className="segmented-count">{initialLoading ? '' : count(tab.key)}</span>
            </button>
          ))}
        </div>
        <div className="toolbar-right">
          <label className="search-field">
            <Search size={16} aria-hidden="true" />
            <span className="sr-only">Search reports</span>
            <input type="search" placeholder="Search title, place, description, photo colour or brand" value={query} onChange={event => setParam('q', event.target.value)} />
            {query && <IconButton label="Clear search" className="search-clear" onClick={() => setParam('q', '')}><X size={14} /></IconButton>}
          </label>
          <label className="select-compact">
            <span className="sr-only">Category</span>
            <select className="input select" value={category} onChange={event => setParam('category', event.target.value)}>
              <option value="">All categories</option>
              {CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          <div className="segmented segmented-icons" role="group" aria-label="Layout">
            <button type="button" aria-pressed={view === 'grid'} onClick={() => setParam('view', 'grid')}><LayoutGrid size={16} aria-hidden="true" /><span>Grid</span></button>
            <button type="button" aria-pressed={view === 'map'} onClick={() => setParam('view', 'map')}><MapIcon size={16} aria-hidden="true" /><span>Map</span></button>
          </div>
        </div>
      </div>

      {itemsError && (
        <Alert tone="danger" title="Couldn’t load reports" action={<Button variant="secondary" size="sm" icon={<RefreshCw size={15} aria-hidden="true" />} onClick={refresh} loading={itemsLoading}>Try again</Button>}>
          {itemsError}. Check that the API is running, then try again.
        </Alert>
      )}

      {!itemsError && (
        // Always rendered (empty while loading) so the grid below doesn't move when the count arrives.
        <p className="result-count" role="status">
          {initialLoading ? '' : `${shown.length === 1 ? '1 report' : `${shown.length} reports`}${filtered ? ' match your filters' : ''}`}
        </p>
      )}

      {view === 'map' ? (
        !itemsError && (
          <section aria-label="Map of open reports">
            <ItemsMap items={shown} />
            <p className="map-caption">
              Showing {shown.filter(item => item.status !== 'resolved').length} open reports on the map. Returned items are not plotted.
            </p>
          </section>
        )
      ) : initialLoading ? (
        <div className="card-grid" aria-busy="true" aria-label="Loading reports">
          {Array.from({ length: 6 }, (_, i) => <ItemCardSkeleton key={i} />)}
        </div>
      ) : itemsError ? null : shown.length ? (
        <div className="card-grid">
          {shown.map(item => <ItemCard key={item.id} item={item} />)}
        </div>
      ) : items.length === 0 ? (
        <EmptyState
          icon={<PackageSearch size={28} />}
          title="No reports yet"
          action={<><LinkButton to="/report/lost" variant="secondary">Report lost item</LinkButton><LinkButton to="/report/found">Report found item</LinkButton></>}
        >
          Be the first to post. Reports appear here as soon as they’re created.
        </EmptyState>
      ) : (
        <EmptyState
          icon={<Search size={28} />}
          title="No reports match"
          action={<Button variant="secondary" onClick={() => navigate('/browse', { replace: true })}>Clear filters</Button>}
        >
          Try a broader search, another category, or a different status.
        </EmptyState>
      )}
      {items.length >= 200 && !itemsError && <p className="fine-print">Showing the 200 most recent reports.</p>}
    </div>
  )
}
