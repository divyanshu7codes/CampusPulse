import { useState } from 'react'
import { Backpack, BookOpen, IdCard, KeyRound, Laptop, Package, Shirt } from 'lucide-react'
import { Item } from '../../api'
import { categoryKey, imageUrl } from '../../lib/items'

const CATEGORY_ICON: Record<string, typeof Package> = {
  electronics: Laptop, idcards: IdCard, bags: Backpack, keys: KeyRound, clothing: Shirt, books: BookOpen,
}

/** Photo if one exists (and loads); otherwise a category-coloured placeholder. */
export function ItemPhoto({ item, size = 'card' }: { item: Item; size?: 'card' | 'thumb' | 'hero' }) {
  const [failed, setFailed] = useState(false)
  const src = imageUrl(item)
  const key = categoryKey(item.category)
  if (src && !failed) {
    return <img className={`item-photo item-photo-${size}`} src={src} alt={`Photo of ${item.title}`} loading="lazy" onError={() => setFailed(true)} />
  }
  const Icon = CATEGORY_ICON[key] ?? Package
  return (
    <div className={`item-photo item-photo-${size} item-placeholder cat-${key}`} role="img" aria-label={`${item.category} item, no photo`}>
      <Icon size={size === 'thumb' ? 20 : size === 'hero' ? 56 : 34} strokeWidth={1.5} aria-hidden="true" />
    </div>
  )
}
