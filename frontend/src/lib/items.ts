import { API, Item } from '../api'

export const CATEGORIES = ['Electronics', 'ID & Cards', 'Bags', 'Keys', 'Clothing', 'Books', 'Other']

/** Fallback map centre (the original default). Signed-in pages use the user's college centre instead. */
export const CAMPUS_CENTER: [number, number] = [28.6139, 77.2090]

export type ItemStatus = Item['status']

export const STATUS_LABEL: Record<ItemStatus, string> = { lost: 'Lost', found: 'Found', resolved: 'Resolved' }

export const imageUrl = (item: Pick<Item, 'image_path'>) => (item.image_path ? `${API}${item.image_path}` : null)

export const itemHref = (item: Pick<Item, 'id'> | number) => `/items/${typeof item === 'number' ? item : item.id}`

export const categoryKey = (category: string) => category.toLowerCase().replace(/[^a-z]/g, '') || 'other'

/** Plain-language names for the matching signals the API returns (never shown as raw keys). */
export const SIGNAL_LABEL: Record<string, string> = {
  image: 'Photo similarity',
  text: 'Description',
  ocr: 'Brand/model text',
  color: 'Colour',
  attributes: 'Object type',
  category: 'Category',
  location: 'Location',
  time: 'Time',
}

export const ITEM_SIGNALS = ['image', 'text', 'ocr', 'color', 'attributes']
export const CONTEXT_SIGNALS = ['category', 'location', 'time']

/**
 * Initial matching weights, mirroring backend app/matching.py. Chosen by reasoning about each signal:
 * not trained, calibrated or validated on labelled data. Used only for explanatory copy.
 */
export const MATCH_WEIGHTS = {
  groups: { item: 0.65, context: 0.35 } as Record<string, number>,
  item: { image: 0.35, text: 0.25, ocr: 0.15, color: 0.10, attributes: 0.05 } as Record<string, number>,
  context: { category: 0.40, location: 0.35, time: 0.25 } as Record<string, number>,
}

export const matchesText = (item: Item, query: string) =>
  `${item.title} ${item.description} ${item.category} ${item.location_name}`.toLowerCase().includes(query.trim().toLowerCase())
