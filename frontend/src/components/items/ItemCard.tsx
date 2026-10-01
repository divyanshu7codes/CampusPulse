import { Clock3, MapPin } from 'lucide-react'
import { Item } from '../../api'
import { formatDate } from '../../lib/format'
import { itemHref } from '../../lib/items'
import { Link } from '../../lib/router'
import { StatusBadge } from '../ui/Badges'
import { Skeleton } from '../ui/Feedback'
import { ItemPhoto } from './ItemPhoto'

export function ItemCard({ item, meta }: { item: Item; meta?: React.ReactNode }) {
  return (
    <article className={`item-card ${item.status === 'resolved' ? 'is-resolved' : ''}`}>
      <div className="item-card-media">
        <ItemPhoto item={item} />
        <StatusBadge status={item.status} className="item-card-badge" />
      </div>
      <div className="item-card-body">
        <p className="item-card-category">{item.category}</p>
        <h3 className="item-card-title">
          {/* The link's ::after covers the whole card so the card is one keyboard stop. */}
          <Link to={itemHref(item)} className="stretched-link">{item.title}</Link>
        </h3>
        <p className="item-card-desc">{item.description || 'No description provided.'}</p>
        <dl className="item-card-meta">
          <div><dt className="sr-only">Location</dt><dd><MapPin size={14} aria-hidden="true" />{item.location_name}</dd></div>
          <div><dt className="sr-only">Date</dt><dd><Clock3 size={14} aria-hidden="true" />{formatDate(item.occurred_at)}</dd></div>
        </dl>
        {meta && <div className="item-card-extra">{meta}</div>}
      </div>
    </article>
  )
}

export function ItemCardSkeleton() {
  return (
    <div className="item-card item-card-skeleton" aria-hidden="true">
      <Skeleton className="sk-media" />
      <div className="item-card-body">
        <Skeleton style={{ width: '35%', height: 12 }} />
        <Skeleton style={{ width: '75%', height: 18, marginTop: 10 }} />
        <Skeleton style={{ width: '100%', height: 12, marginTop: 12 }} />
        <Skeleton style={{ width: '60%', height: 12, marginTop: 6 }} />
      </div>
    </div>
  )
}
