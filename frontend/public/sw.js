/*
 * CampusPulse service worker: static files only.
 *
 * Caches nothing that belongs to a person. Page navigations always go to the network and are never stored;
 * when the network is unavailable they get /offline.html. Only same-origin GET requests for the hashed build
 * output (/assets/*) and an explicit list of public static files are cached. Every other request (API,
 * uploads, map tiles, fonts, anything with credentials or a query string, any non-GET) is not handled at
 * all: the browser fetches it normally and nothing is stored. Unknown requests fail closed.
 *
 * Updating: change VERSION. The new worker takes over immediately and deletes every older "campuspulse-"
 * cache; that is safe because no page HTML is ever cached.
 *
 * Retiring (kill switch): never delete /sw.js (a missing file leaves the installed worker running). Instead
 * deploy a replacement at this same path whose activate step deletes all "campuspulse-" caches and calls
 * self.registration.unregister(), with no fetch handler.
 */
const VERSION = 'v1'
const CACHE = `campuspulse-static-${VERSION}`
const STATIC_FILES = ['/offline.html', '/manifest.webmanifest', '/icons/icon-192.png', '/icons/icon-512.png', '/icons/maskable-512.png', '/apple-touch-icon.png']
const STATIC = new Set(STATIC_FILES)
const MAX_ASSETS = 60 // old hashed files from earlier deploys are trimmed

self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(STATIC_FILES)).then(() => self.skipWaiting()))
})

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(key => key.startsWith('campuspulse-') && key !== CACHE).map(key => caches.delete(key))))
      .then(() => self.clients.claim()),
  )
})

/** 'asset' | 'static' | null. Only explicitly safe requests are ever cached. */
function cacheKind(request, url) {
  if (request.method !== 'GET') return null
  if (url.origin !== self.location.origin) return null // API on another origin, map tiles, fonts
  if (request.headers.has('Authorization')) return null
  if (url.search) return null
  if (url.pathname.startsWith('/assets/')) return 'asset'
  if (STATIC.has(url.pathname)) return 'static'
  return null // /api/*, /uploads/*, app routes and anything unknown
}

/** Never store an HTML page under an asset or static-file name (e.g. a misconfigured fallback). */
const storable = response => response.ok && response.type === 'basic' && !(response.headers.get('Content-Type') || '').includes('text/html')

async function trimAssets(cache) {
  const keys = (await cache.keys()).filter(request => new URL(request.url).pathname.startsWith('/assets/'))
  await Promise.all(keys.slice(0, Math.max(0, keys.length - MAX_ASSETS)).map(request => cache.delete(request)))
}

async function cacheFirst(request) {
  const cached = await caches.match(request)
  if (cached) return cached
  const response = await fetch(request)
  if (storable(response)) {
    const cache = await caches.open(CACHE)
    await cache.put(request, response.clone())
    await trimAssets(cache)
  }
  return response
}

async function networkFirst(request) {
  try {
    const response = await fetch(request)
    if (storable(response)) await (await caches.open(CACHE)).put(request, response.clone())
    return response
  } catch (error) {
    const cached = await caches.match(request)
    if (cached) return cached
    throw error
  }
}

async function navigate(request) {
  try {
    return await fetch(request) // never cached: app pages may show signed-in content
  } catch {
    return (await caches.match('/offline.html')) || new Response('You’re offline. Reconnect and try again.', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } })
  }
}

self.addEventListener('fetch', event => {
  const { request } = event
  const url = new URL(request.url)
  if (request.mode === 'navigate' && request.method === 'GET' && url.origin === self.location.origin) {
    event.respondWith(navigate(request))
    return
  }
  const kind = cacheKind(request, url)
  if (kind === 'asset') event.respondWith(cacheFirst(request))
  else if (kind === 'static') event.respondWith(networkFirst(request))
  // anything else: not handled here, nothing cached
})
