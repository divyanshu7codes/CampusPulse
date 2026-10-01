import { ClipboardList, Inbox, PackageOpen, Search } from 'lucide-react'
import { ClaimRow } from '../components/claims/ClaimRow'
import { ClaimTimeline } from '../components/claims/ClaimTimeline'
import { ItemCard, ItemCardSkeleton } from '../components/items/ItemCard'
import { ItemPhoto } from '../components/items/ItemPhoto'
import { PageHeader } from '../components/layout/PageHeader'
import { ClaimStatusBadge } from '../components/ui/Badges'
import { LinkButton } from '../components/ui/Button'
import { Alert, EmptyState } from '../components/ui/Feedback'
import { itemHref } from '../lib/items'
import { Link, navigate, useLocation } from '../lib/router'
import { useApp } from '../state/AppState'
import { SignInGate } from './Gate'

export default function MyActivity() {
  const { user, sessionLoading, items, itemsLoading, itemsError, claims, findItem } = useApp()
  const { search } = useLocation()
  const tab = search.get('tab') === 'claims' ? 'claims' : 'reports'

  if (!user) return <SignInGate loading={sessionLoading} title="My activity" text="Sign in to see your reports and follow your claims." />

  const myItems = items.filter(item => item.owner_id === user.id)
  const madeClaims = claims.filter(claim => claim.claimant_id === user.id)
  const receivedClaims = claims
    .filter(claim => claim.claimant_id !== user.id && (claim.item?.owner_id ?? findItem(claim.item_id)?.owner_id) === user.id)
    .sort((a, b) => Number(b.status === 'pending') - Number(a.status === 'pending'))
  const pendingReceived = receivedClaims.filter(claim => claim.status === 'pending').length
  const pendingFor = (itemId: number) => claims.filter(claim => claim.item_id === itemId && claim.status === 'pending' && claim.claimant_id !== user.id).length

  const tabs = [
    { key: 'reports', label: 'My reports', count: myItems.length },
    { key: 'claims', label: 'Claims', count: madeClaims.length + receivedClaims.length, alert: pendingReceived },
  ]

  return (
    <div className="container page">
      <PageHeader title="My activity" description="Your reports, the claims you’ve sent, and claims waiting for your review." />

      <div className="tabs" role="tablist" aria-label="My activity sections">
        {tabs.map(t => (
          <button key={t.key} role="tab" id={`tab-${t.key}`} aria-controls={`panel-${t.key}`} aria-selected={tab === t.key} tabIndex={tab === t.key ? 0 : -1}
            onClick={() => navigate(t.key === 'reports' ? '/my' : '/my?tab=claims', { replace: true })}
            onKeyDown={event => {
              if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
                const next = t.key === 'reports' ? 'claims' : 'reports'
                navigate(next === 'reports' ? '/my' : '/my?tab=claims', { replace: true })
                requestAnimationFrame(() => document.getElementById(`tab-${next}`)?.focus())
              }
            }}>
            {t.label}<span className="tab-count">{t.count}</span>
            {t.alert ? <span className="pill pill-brand">{t.alert} to review</span> : null}
          </button>
        ))}
      </div>

      {itemsError && <Alert tone="danger" title="Couldn’t load reports">{itemsError}</Alert>}

      {tab === 'reports' ? (
        <div role="tabpanel" id="panel-reports" aria-labelledby="tab-reports" className="tab-panel">
          {itemsLoading && items.length === 0 ? (
            <div className="card-grid">{[0, 1, 2].map(i => <ItemCardSkeleton key={i} />)}</div>
          ) : myItems.length ? (
            <div className="card-grid">
              {myItems.map(item => {
                const pending = pendingFor(item.id)
                return <ItemCard key={item.id} item={item} meta={pending ? <span className="pill pill-brand">{pending} claim{pending > 1 ? 's' : ''} to review</span> : null} />
              })}
            </div>
          ) : (
            <EmptyState icon={<ClipboardList size={28} />} title="You haven’t posted a report yet"
              action={<><LinkButton to="/report/lost" variant="secondary" icon={<Search size={16} aria-hidden="true" />}>Report lost item</LinkButton><LinkButton to="/report/found" icon={<PackageOpen size={16} aria-hidden="true" />}>Report found item</LinkButton></>}>
              Reports you post show up here with any claims waiting for you.
            </EmptyState>
          )}
          {items.length >= 200 && <p className="fine-print">Only reports among the 200 most recent on CampusPulse are listed.</p>}
        </div>
      ) : (
        <div role="tabpanel" id="panel-claims" aria-labelledby="tab-claims" className="tab-panel">
          <section className="detail-section" aria-labelledby="received-title">
            <h2 id="received-title">Claims on your reports</h2>
            {receivedClaims.length ? (
              <div className="stack">
                {receivedClaims.map(claim => (
                  <ClaimRow key={claim.id} claim={claim} canReview itemTitle={claim.item?.title ?? findItem(claim.item_id)?.title ?? `Report #${claim.item_id}`} />
                ))}
              </div>
            ) : (
              <EmptyState compact icon={<Inbox size={24} />} title="No claims on your reports">
                When someone claims an item you found, you’ll review it here.
              </EmptyState>
            )}
          </section>

          <section className="detail-section" aria-labelledby="made-title">
            <h2 id="made-title">Claims you’ve made</h2>
            {madeClaims.length ? (
              <div className="stack">
                {madeClaims.map(claim => {
                  const item = findItem(claim.item_id)
                  return (
                    <article key={claim.id} className="my-claim">
                      <div className="my-claim-head">
                        {item && <ItemPhoto item={item} size="thumb" />}
                        <div>
                          <h3><Link to={itemHref(claim.item_id)}>{item?.title ?? `Report #${claim.item_id}`}</Link></h3>
                          {item && <p>{item.location_name}</p>}
                        </div>
                        <ClaimStatusBadge status={claim.status} />
                      </div>
                      <ClaimTimeline claim={claim} />
                    </article>
                  )
                })}
              </div>
            ) : (
              <EmptyState compact icon={<Inbox size={24} />} title="You haven’t claimed anything" action={<LinkButton to="/browse?status=found" variant="secondary">Browse found items</LinkButton>}>
                Found an item that’s yours? Open it and start a verified claim.
              </EmptyState>
            )}
          </section>
        </div>
      )}
    </div>
  )
}
