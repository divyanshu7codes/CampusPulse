import { API, Item } from '../api'

export const CATEGORIES = ['Electronics', 'ID & Cards', 'Bags', 'Keys', 'Clothing', 'Books', 'Other']

/** Fallback map centre (the original default). Signed-in pages use the user's college centre instead. */
export const CAMPUS_CENTER: [number, number] = [28.6139, 77.2090]

export type ItemStatus = Item['status']

export const STATUS_LABEL: Record<ItemStatus, string> = { lost: 'Lost', found: 'Found', resolved: 'Resolved' }

export const imageUrl = (item: Pick<Item, 'image_path'>) => (item.image_path ? `${API}${item.image_path}` : null)

export const itemHref = (item: Pick<Item, 'id'> | number) => `/items/${typeof item === 'number' ? item : item.id}`

export const categoryKey = (category: string) => category.toLowerCase().replace(/[^a-z]/g, '') || 'other'

/** Plain-language names for the five matching signals the API returns. */
export const SIGNAL_LABEL: Record<string, string> = {
  image: 'Photo similarity',
  category: 'Category',
  text: 'Description',
  location: 'Location',
  time: 'Time',
}

export const SIGNAL_ORDER = ['image', 'category', 'text', 'location', 'time']

/** Base weights from the backend README (32/18/18/17/15). Used only for explanatory copy. */
export const BASE_WEIGHTS: Record<string, number> = { image: 0.32, category: 0.18, text: 0.18, location: 0.17, time: 0.15 }

export const matchesText = (item: Item, query: string) =>
  `${item.title} ${item.description} ${item.category} ${item.location_name}`.toLowerCase().includes(query.trim().toLowerCase())
