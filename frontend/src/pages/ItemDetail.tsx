import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, CalendarClock, CheckCircle2, Clock3, LogIn, MapPin, PackageSearch, RefreshCw, Sparkles, Tag } from 'lucide-react'
import { api, Item, Match } from '../api'
import { ClaimFlow } from '../components/claims/ClaimFlow'
import { ClaimRow } from '../components/claims/ClaimRow'
import { ClaimTimeline } from '../components/claims/ClaimTimeline'
import { ItemLocationMap } from '../components/items/ItemsMap'
import { ItemPhoto } from '../components/items/ItemPhoto'
import { MatchCard } from '../components/items/MatchCard'
import { PhotoAnalysisPanel } from '../components/items/PhotoAnalysis'
import { ClaimStatusBadge, StatusBadge } from '../components/ui/Badges'
import { Button, LinkButton } from '../components/ui/Button'
import { Alert, EmptyState, Skeleton } from '../components/ui/Feedback'
import { formatDateTime, formatRelative } from '../lib/format'
import { Link, loginHref, navigate, useLocation } from '../lib/router'
import { useApp } from '../state/AppState'
import { SignInGate } from './Gate'

type MatchState = 'idle' | 'loading' | 'ready' | 'error' | 'guest'

function useMatches(item: Item | undefined) {
  const { user, sessionLoading } = useApp()
  const matchRequest = useRef(0) // same race guard as before: only the latest request may update state
  const [matches, setMatches] = useState<Match[]>([])
  const [state, setState] = useState<MatchState>('idle')
  const [reloadKey, setReloadKey] = useState(0)
  const itemId = item?.id

  useEffect(() => {
    if (itemId === undefined || sessionLoading) return
    const requestId = ++matchRequest.current
    setMatches([])
    // GET /matches requires sign-in: show a prompt instead of calling it and failing.
    if (!user) { setState('guest'); return }
    setState('loading')
    api.matches(itemId)
      .then(found => { if (requestId === matchRequest.current) { setMatches(found); setState('ready') } })
      .catch(() => { if (requestId === matchRequest.current) setState('error') })
  }, [itemId, user?.id, sessionLoading, reloadKey])

  return { matches, state: sessionLoading ? 'loading' as const : state, retry: () => setReloadKey(k => k + 1) }
}

function DetailSkeleton() {
  return (
    <div className="container page" aria-busy="true">
      <Skeleton style={{ width: 120, height: 14 }} />
      <div className="detail-grid" style={{ marginTop: 24 }}>
        <Skeleton className="sk-hero" />
        <div className="detail-panel">
          <Skeleton style={{ width: 80, height: 20 }} />
          <Skeleton style={{ width: '80%', height: 30, marginTop: 14 }} />
          <Skeleton style={{ width: '100%', height: 14, marginTop: 18 }} />
          <Skeleton style={{ width: '70%', height: 14, marginTop: 8 }} />
        </div>
      </div>
    </div>
  )
}

export default function ItemDetail({ id }: { id: string }) {
  const { findItem, itemsLoading, itemsError, user, sessionLoading, claims, rememberItem, refresh } = useApp()
  const { search } = useLocation()
  const itemId = Number(id)
  const item = Number.isInteger(itemId) ? findItem(itemId) : undefined
  const { matches, state, retry } = useMatches(item)
  const justCreated = search.get('created') === '1'
  const photoFailed = search.get('photo') === 'failed'
  const [lookup, setLookup] = useState<'idle' | 'loading' | 'done'>('idle')

  // Reports outside the loaded list are fetched directly; the API answers 404 for other colleges' reports.
  useEffect(() => {
    if (item || !user || itemsLoading || !Number.isInteger(itemId) || lookup !== 'idle') return
    setLookup('loading')
    api.item(itemId).then(rememberItem).catch(() => undefined).finally(() => setLookup('done'))
  }, [item, user?.id, itemsLoading, itemId, lookup, rememberItem])

  if (!user) return <SignInGate loading={sessionLoading} title="Report" text="Reports are only visible to signed-in members of your college." />

  if (!item) {
    if (itemsLoading || lookup !== 'done') return <DetailSkeleton />
    return (
      <div className="container page">
        {itemsError ? (
          <Alert tone="danger" title="Couldn’t load this report" action={<Button variant="secondary" size="sm" onClick={refresh}>Try again</Button>}>{itemsError}</Alert>
        ) : (
          <EmptyState icon={<PackageSearch size={28} />} title="Report not found" action={<LinkButton to="/browse">Browse reports</LinkButton>}>
            It may have been removed, or it belongs to a different college.
          </EmptyState>
        )}
      </div>
    )
  }

  const isOwner = user?.id === item.owner_id
  const canReview = isOwner || Boolean(user?.is_admin)
  const canClaim = item.status === 'found' && item.owner_id !== user?.id
  const itemClaims = claims.filter(claim => claim.item_id === item.id)
  const myClaims = user ? itemClaims.filter(claim => claim.claimant_id === user.id) : []
  const reviewClaims = canReview ? itemClaims.filter(claim => claim.claimant_id !== user?.id) : []
  const hasPendingClaim = myClaims.some(claim => claim.status === 'pending')
  const matchHeading = item.status === 'lost' ? 'Found items that could be this one' : 'Lost reports that could describe this item'

  return (
    <div className="container page">
      <Link to="/browse" className="back-link"><ArrowLeft size={16} aria-hidden="true" />Back to reports</Link>

      {justCreated && (
        <div className="detail-alert">
          <Alert
            tone={photoFailed ? 'warning' : 'success'}
            title={photoFailed ? 'Report posted, but the photo didn’t upload' : 'Report posted'}
            action={<Button variant="ghost" size="sm" onClick={() => navigate(`/items/${item.id}`, { replace: true })}>Dismiss</Button>}
          >
            {photoFailed ? 'Matching still works with the other signals. ' : ''}Possible matches are listed below and update as new reports come in.
          </Alert>
        </div>
      )}

      <div className="detail-grid">
        <div className="detail-media">
          <ItemPhoto item={item} size="hero" />
        </div>

        <div className="detail-panel">
          <div className="detail-badges">
            <StatusBadge status={item.status} />
            {isOwner && <span className="pill pill-neutral">Your report</span>}
          </div>
          <h1 className="detail-title">{item.title}</h1>
          <p className="detail-desc">{item.description || 'No description provided.'}</p>
          <dl className="detail-facts">
            <div><dt><Tag size={15} aria-hidden="true" />Category</dt><dd>{item.category}</dd></div>
            <div><dt><MapPin size={15} aria-hidden="true" />Where</dt><dd>{item.location_name}</dd></div>
            <div><dt><Clock3 size={15} aria-hidden="true" />{item.status === 'lost' ? 'Lost' : 'Found'} on</dt><dd>{formatDateTime(item.occurred_at)}</dd></div>
            <div><dt><CalendarClock size={15} aria-hidden="true" />Reported</dt><dd title={formatDateTime(item.created_at)}>{formatRelative(item.created_at)}</dd></div>
          </dl>

          {item.status === 'resolved' && (
            <div className="resolved-banner">
              <CheckCircle2 size={20} aria-hidden="true" />
              <div><p className="resolved-title">Returned to its owner</p><p>A claim on this item was approved, so it’s closed to new claims.</p></div>
            </div>
          )}

          {canClaim && <ClaimFlow item={item} hasPendingClaim={hasPendingClaim} />}

          {isOwner && item.status === 'found' && (
            <p className="owner-note">People who think this is theirs can claim it here. Their claims appear below for you to review.</p>
          )}
          {isOwner && item.status === 'lost' && (
            <p className="owner-note">Open a likely match below. If it’s yours, claim it from that report.</p>
          )}
        </div>
      </div>

      {myClaims.length > 0 && (
        <section className="detail-section" aria-labelledby="my-claim-title">
          <h2 id="my-claim-title">{myClaims.length > 1 ? 'Your claims on this item' : 'Your claim on this item'}</h2>
          <div className="stack">
            {myClaims.map((claim, index) => (
              <div key={claim.id} className="panel">
                <div className="panel-head">
                  <ClaimStatusBadge status={claim.status} />
                  <span>{index === 0 ? 'Latest claim' : 'Earlier attempt'}, sent {formatRelative(claim.created_at)}</span>
                </div>
                <ClaimTimeline claim={claim} />
              </div>
            ))}
          </div>
        </section>
      )}

      {canReview && reviewClaims.length > 0 && (
        <section className="detail-section" aria-labelledby="claims-title">
          <h2 id="claims-title">Claims on this report</h2>
          <div className="stack">
            {reviewClaims.map(claim => <ClaimRow key={claim.id} claim={claim} itemTitle={item.title} canReview={canReview} showItem={false} />)}
          </div>
        </section>
      )}

      {canReview && item.image_path && <PhotoAnalysisPanel item={item} />}

      <section className="detail-section" aria-labelledby="matches-title">
        <div className="section-head">
          <div>
            <h2 id="matches-title"><Sparkles size={20} aria-hidden="true" />Possible matches</h2>
            <p>{matchHeading}. Scored on how alike the items are (photo, description, brand text, colour) and on category, place and time.</p>
          </div>
          {state === 'ready' && <Button variant="ghost" size="sm" icon={<RefreshCw size={15} aria-hidden="true" />} onClick={retry}>Check again</Button>}
        </div>

        {state === 'guest' ? (
          <div className="signin-prompt">
            <LogIn size={22} aria-hidden="true" />
            <div>
              <p className="signin-title">Sign in to see possible matches</p>
              <p>Matches link reports from different people, so they’re only shown to signed-in members of the campus community.</p>
            </div>
            <LinkButton to={loginHref()}>Sign in</LinkButton>
          </div>
        ) : state === 'loading' || state === 'idle' ? (
          <div className="match-grid" aria-busy="true" role="status" aria-label="Checking reports for a possible match">
            {[0, 1].map(i => <div key={i} className="match-card"><Skeleton style={{ height: 48 }} /><Skeleton style={{ height: 110, marginTop: 14 }} /></div>)}
          </div>
        ) : state === 'error' ? (
          <Alert tone="danger" title="Couldn’t load possible matches" action={<Button variant="secondary" size="sm" onClick={retry}>Try again</Button>}>
            Please try again in a moment.
          </Alert>
        ) : matches.length ? (
          <div className="match-grid">
            {matches.map(match => <MatchCard key={match.item.id} match={match} onOpen={m => rememberItem(m.item)} />)}
          </div>
        ) : (
          <EmptyState compact icon={<Sparkles size={24} />} title="No likely matches yet">
            New reports are checked against this one automatically. Come back later, or check again.
          </EmptyState>
        )}
      </section>

      <section className="detail-section" aria-labelledby="map-title">
        <h2 id="map-title"><MapPin size={20} aria-hidden="true" />{item.location_name}</h2>
        <ItemLocationMap item={item} />
      </section>
    </div>
  )
}
