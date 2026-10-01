import { AnchorHTMLAttributes, MouseEvent, useSyncExternalStore } from 'react'

/*
 * A deliberately small History-API router (no new dependency).
 * nginx.conf already falls back to index.html, and Vite's dev/preview
 * servers do the same, so deep links such as /items/12 work everywhere.
 */

const listeners = new Set<() => void>()
const emit = () => listeners.forEach(listener => listener())

if (typeof window !== 'undefined') {
  window.addEventListener('popstate', emit)
  window.addEventListener('hashchange', emit)
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

const snapshot = () => window.location.pathname + window.location.search + window.location.hash

export function navigate(to: string, options: { replace?: boolean } = {}) {
  if (to === snapshot()) return
  if (options.replace) window.history.replaceState(null, '', to)
  else window.history.pushState(null, '', to)
  emit()
}

export function useLocation() {
  const href = useSyncExternalStore(subscribe, snapshot)
  const url = new URL(href, window.location.origin)
  return { pathname: url.pathname, search: url.searchParams, hash: url.hash, href }
}

/** Matches "/items/:id" style patterns. Returns params or null. */
export function matchPath(pattern: string, pathname: string): Record<string, string> | null {
  const patternParts = pattern.split('/').filter(Boolean)
  const pathParts = pathname.replace(/\/+$/, '').split('/').filter(Boolean)
  if (patternParts.length !== pathParts.length) return null
  const params: Record<string, string> = {}
  for (let i = 0; i < patternParts.length; i++) {
    const expected = patternParts[i]
    const actual = decodeURIComponent(pathParts[i])
    if (expected.startsWith(':')) params[expected.slice(1)] = actual
    else if (expected !== actual) return null
  }
  return params
}

type LinkProps = AnchorHTMLAttributes<HTMLAnchorElement> & { to: string; replace?: boolean }

export function Link({ to, replace, onClick, ...rest }: LinkProps) {
  const handle = (event: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event)
    if (event.defaultPrevented) return
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    if (rest.target && rest.target !== '_self') return
    event.preventDefault()
    navigate(to, { replace })
  }
  return <a href={to} onClick={handle} {...rest} />
}

/** Sign-in link that returns the person to where they were. */
export const loginHref = (next?: string) => {
  const target = next ?? (window.location.pathname + window.location.search)
  return target && !target.startsWith('/login') && !target.startsWith('/register')
    ? `/login?next=${encodeURIComponent(target)}`
    : '/login'
}

/** Only allow same-origin relative redirects after sign-in. */
export const safeNext = (value: string | null) =>
  value && value.startsWith('/') && !value.startsWith('//') ? value : '/browse'
