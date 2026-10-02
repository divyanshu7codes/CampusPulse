import { matchPath } from '../../lib/router'

/** Page titles for /admin routes. Kept out of the lazy admin chunk so the shell can set titles without loading it. */
export function adminTitle(path: string) {
  if (path === '/admin') return 'Admin dashboard'
  if (path === '/admin/users') return 'Users · Admin'
  if (matchPath('/admin/users/:id', path)) return 'User · Admin'
  if (path === '/admin/moderation') return 'Listing moderation · Admin'
  if (matchPath('/admin/moderation/reports/:id', path)) return 'Listing report · Admin'
  if (path === '/admin/claims') return 'Claims · Admin'
  if (matchPath('/admin/claims/:id', path)) return 'Claim · Admin'
  if (path === '/admin/audit') return 'Audit log · Admin'
  return 'Page not found'
}
