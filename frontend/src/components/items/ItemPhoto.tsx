import { useEffect, useRef, useState } from 'react'
import { Backpack, BookOpen, IdCard, KeyRound, Laptop, Package, Shirt } from 'lucide-react'
import { Item } from '../../api'
import { categoryKey } from '../../lib/items'
import { cachedPhotoUrl, forgetPhotoUrl, loadPhotoUrl } from '../../lib/photoUrl'

const CATEGORY_ICON: Record<string, typeof Package> = {
  electronics: Laptop, idcards: IdCard, bags: Backpack, keys: KeyRound, clothing: Shirt, books: BookOpen,
}

type Props = { item: Item; size?: 'card' | 'thumb' | 'hero' }

/** Photo if one exists (and loads); otherwise a category-coloured placeholder. */
export function ItemPhoto(props: Props) {
  // A different report, or a replaced photo, starts from scratch.
  return <Photo key={`${props.item.id}:${props.item.image_path ?? ''}`} {...props} />
}

function Photo({ item, size = 'card' }: Props) {
  // The photo is shown through a short-lived signed link (lib/photoUrl), requested only once the
  // photo is about to be seen, so a long list doesn't ask for a link per report up front.
  const [src, setSrc] = useState(() => cachedPhotoUrl(item))
  const [near, setNear] = useState(false)
  const [failed, setFailed] = useState(false)
  const retried = useRef(false)
  const holder = useRef<HTMLDivElement>(null)
  const wanted = Boolean(item.image_path) && !src && !failed
  const key = categoryKey(item.category)

  useEffect(() => {
    if (!wanted || near) return
    const node = holder.current
    if (!node || !('IntersectionObserver' in window)) { setNear(true); return }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) setNear(true)
    }, { rootMargin: '300px' })
    observer.observe(node)
    return () => observer.disconnect()
  }, [wanted, near])

  useEffect(() => {
    if (!wanted || !near) return
    let current = true
    loadPhotoUrl(item).then(url => { if (current) setSrc(url) }).catch(() => { if (current) setFailed(true) })
    return () => { current = false }
  }, [wanted, near])

  // A link can expire before a lazy image is scrolled into view: ask for one new link, then give up.
  const onError = () => {
    forgetPhotoUrl(item)
    if (retried.current) { setFailed(true); return }
    retried.current = true
    setSrc(null)
  }

  if (src && !failed) {
    return <img className={`item-photo item-photo-${size}`} src={src} alt={`Photo of ${item.title}`} loading="lazy" onError={onError} />
  }
  const Icon = CATEGORY_ICON[key] ?? Package
  return (
    <div ref={holder} className={`item-photo item-photo-${size} item-placeholder cat-${key}`} role="img" aria-label={`${item.category} item, ${item.image_path && !failed ? 'photo loading' : 'no photo'}`}>
      <Icon size={size === 'thumb' ? 20 : size === 'hero' ? 56 : 34} strokeWidth={1.5} aria-hidden="true" />
    </div>
  )
}
