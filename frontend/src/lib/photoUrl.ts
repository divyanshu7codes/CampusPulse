import { API, api, Item, sessionToken } from '../api'

/*
 * Signed photo links. A report's photo is never addressed by its stored path: the app asks
 * GET /api/items/{id}/image-url (signed-in, same-college members only) for a short-lived link.
 *
 * Links are kept in memory only, for one session and never past their expiry: nothing is written
 * to localStorage, and signing out or signing in as someone else drops them all.
 */

type Photo = Pick<Item, 'id' | 'image_path'>
type Link = { url: string; reuseUntil: number }

const MAX_MARGIN_MS = 30_000 // stop reusing a link this long before it expires (or a quarter of its life, if shorter)
const links = new Map<string, Link>()
const pending = new Map<string, Promise<string>>()
let session = ''

const keyOf = (photo: Photo) => `${photo.id}:${photo.image_path}`

/** Links belong to the session that asked for them. */
function currentSession() {
  const token = sessionToken()
  if (token !== session) {
    links.clear()
    pending.clear()
    session = token
  }
  return token
}

/** A link fetched earlier that is still safely inside its lifetime, if any. */
export function cachedPhotoUrl(photo: Photo): string | null {
  if (!photo.image_path || !currentSession()) return null
  const link = links.get(keyOf(photo))
  return link && link.reuseUntil > Date.now() ? link.url : null
}

/** Drop a link that failed to load (expired early, or the photo was replaced). */
export function forgetPhotoUrl(photo: Photo) {
  links.delete(keyOf(photo))
}

/** A usable link for the photo: the remembered one, or a new one from the API. Rejects if there is none. */
export function loadPhotoUrl(photo: Photo): Promise<string> {
  const token = currentSession()
  if (!photo.image_path || !token) return Promise.reject(new Error('No photo available'))
  const cached = cachedPhotoUrl(photo)
  if (cached) return Promise.resolve(cached)
  const key = keyOf(photo)
  const running = pending.get(key)
  if (running) return running
  const request = api.imageUrl(photo.id).then(({ url, expires_in }) => {
    // Local storage answers with a path on the API origin; object storage with an absolute link.
    const absolute = url.startsWith('/') ? `${API}${url}` : url
    if (sessionToken() === token) {
      const life = expires_in === null ? Infinity : expires_in * 1000
      links.set(key, { url: absolute, reuseUntil: Date.now() + life - Math.min(MAX_MARGIN_MS, life / 4) })
    }
    return absolute
  }).finally(() => { if (pending.get(key) === request) pending.delete(key) })
  pending.set(key, request)
  return request
}
