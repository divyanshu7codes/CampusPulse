export const API = import.meta.env.VITE_API_URL || 'http://localhost:8000'
export type College = { id:number; slug:string; name:string; center_latitude:number; center_longitude:number }
/** A college open for sign-up, with the hints the signup form shows. */
export type CollegeOption = { id:number; slug:string; name:string; email_domains:string[]; requires_email_domain:boolean; requires_join_code:boolean; accepts_join_code:boolean }
export type CollegeStats = { reports:number; open_lost:number; open_found:number; returned:number }
export type Item = { id:number; college_id:number; owner_id:number; status:'lost'|'found'|'resolved'; title:string; description:string; category:string; location_name:string; latitude:number; longitude:number; occurred_at:string; image_path:string|null; image_metadata:Record<string,unknown>; created_at:string }
export type Strength = 'strong'|'moderate'|'weak'
export type MatchSignal = { key:string; label:string; group:'item'|'context'; value:number|null; weight:number; strength:Strength|null }
export type MatchGroup = { key:'item'|'context'; label:string; score:number|null; strength:Strength|null; weight:number }
/** score = 0.65 × item similarity + 0.35 × context (initial heuristic weights). Never contains OCR text or fingerprints. */
export type Match = { item:Item; score:number; distance_meters:number; time_difference_hours:number; item_similarity:number|null; context_similarity:number; exact_identifier_match:boolean; signals:Record<string,number|null>; weights:Record<string,number>; signal_details:MatchSignal[]; groups:MatchGroup[]; confidence:'high'|'medium'|'low'; evidence:string[] }
/** Owner/admin view of a photo analysis: safe derived details only (never raw text, codes or fingerprints). */
export type ImageAnalysis = { item_id:number; status:'none'|'pending'|'done'|'failed'|'skipped'; analyzer_version:string|null; error_code:string|null; colors:{name:string; share:number}[]; labels:{kind:string; label:string; confidence:number}[]; text_terms:string[]; visible_text_found:boolean; identifier_count:number; sensitive_text_detected:boolean; text_cleared:boolean; updated_at:string|null }
export type ClaimQuestion = { question:string|null; required:boolean }
export type ClaimReceipt = { id:number; item_id:number; status:'pending'|'approved'|'rejected'; verification_passed:boolean|null; created_at:string }
export type ClaimRecord = ClaimReceipt & { college_id:number; claimant_id:number; message:string; reviewed_by_id:number|null; reviewed_at:string|null; claimant_name:string|null; claimant_email:string|null; item:Item|null }
export type NotificationType = 'MATCH_FOUND'|'CLAIM_SUBMITTED'|'CLAIM_APPROVED'|'CLAIM_REJECTED'|'ITEM_RECOVERED'
/** Server-generated notification for the signed-in user (always scoped to their own college). */
export type Notification = { id:number; type:NotificationType; title:string; message:string; related_item_id:number|null; related_claim_id:number|null; is_read:boolean; created_at:string; read_at:string|null }
/* Session token: the only place the JWT is read, stored or cleared (localStorage 'token', as before). */
const TOKEN_KEY = 'token'
export const sessionToken = () => localStorage.getItem(TOKEN_KEY) || ''
export const storeSessionToken = (value:string) => localStorage.setItem(TOKEN_KEY, value)
export const clearSessionToken = () => localStorage.removeItem(TOKEN_KEY)

/** Endpoints whose 401 is an ordinary form error (wrong password, bad link), never an expired session. */
const SESSION_NEUTRAL = new Set(['/api/auth/login', '/api/auth/register', '/api/auth/verify-email/confirm'])
const sessionExpiredListeners = new Set<() => void>()
/** Subscribe to "the stored session was rejected by the server". Returns an unsubscribe function. */
export function onSessionExpired(listener:() => void) {
  sessionExpiredListeners.add(listener)
  return () => { sessionExpiredListeners.delete(listener) }
}
/**
 * A 401 for a request that carried the *currently stored* token means that session is over: clear it
 * and tell listeners once. Simultaneous failures of the same session find the token already gone and
 * stay quiet; a late failure from an older session never clears a newer sign-in.
 */
function sessionRejected(sentToken:string, path:string) {
  if (!sentToken || SESSION_NEUTRAL.has(path) || sessionToken() !== sentToken) return
  clearSessionToken()
  sessionExpiredListeners.forEach(listener => listener())
}

async function request<T>(path:string, init:RequestInit={}):Promise<T> {
  const headers = new Headers(init.headers)
  const sentToken = sessionToken()
  if (sentToken) headers.set('Authorization', `Bearer ${sentToken}`)
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type','application/json')
  const res = await fetch(`${API}${path}`, {...init, headers})
  if (res.status === 401) sessionRejected(sentToken, path.split('?')[0])
  if (!res.ok) {
    const data = await res.json().catch(()=>({}))
    const detail = data.detail
    const message = Array.isArray(detail)
      ? detail.map((entry:any) => {
          const location = Array.isArray(entry.loc) ? entry.loc.filter((part:any) => part !== 'body').join('.') : ''
          return (location ? location + ': ' : '') + (entry.msg || 'Invalid value')
        }).join('; ')
      : typeof detail === 'string' ? detail : 'Request failed (' + res.status + ')'
    throw new Error(message)
  }
  return res.json()
}
export const api = {
  request,
  colleges: () => request<CollegeOption[]>('/api/colleges'),
  items: () => request<Item[]>('/api/items'),
  /** Server search: report text plus safe photo details (colours, labels, brand/model words). */
  searchItems: (q:string) => request<Item[]>(`/api/items?q=${encodeURIComponent(q)}`),
  imageAnalysis: (id:number) => request<ImageAnalysis>(`/api/items/${id}/image-analysis`),
  item: (id:number) => request<Item>(`/api/items/${id}`),
  stats: () => request<CollegeStats>('/api/stats'),
  create: (data:unknown) => request<Item>('/api/items',{method:'POST',body:JSON.stringify(data)}),
  upload: (id:number,file:File) => { const fd=new FormData(); fd.append('image',file); return request<Item>(`/api/items/${id}/image`,{method:'POST',body:fd}) },
  matches: (id:number) => request<Match[]>(`/api/items/${id}/matches`),
  claimQuestion: (id:number) => request<ClaimQuestion>(`/api/items/${id}/claim-question`),
  claims: () => request<ClaimRecord[]>('/api/claims'),
  claim: (id:number,data:{message:string;verification_answer?:string}) => request<ClaimReceipt>(`/api/items/${id}/claims`,{method:'POST',body:JSON.stringify(data)}),
  review: (id:number,status:'approved'|'rejected') => request<ClaimRecord>(`/api/claims/${id}`,{method:'PATCH',body:JSON.stringify({status})}),
  dashboard: () => request<any>('/api/dashboard'),
  notifications: (params:{unread_only?:boolean; limit?:number; before_id?:number}={}) => {
    const qs = new URLSearchParams()
    if (params.unread_only) qs.set('unread_only','true')
    if (params.limit) qs.set('limit',String(params.limit))
    if (params.before_id) qs.set('before_id',String(params.before_id))
    const query = qs.toString()
    return request<Notification[]>(`/api/notifications${query ? `?${query}` : ''}`)
  },
  unreadCount: () => request<{count:number}>('/api/notifications/unread-count'),
  markNotificationRead: (id:number) => request<Notification>(`/api/notifications/${id}/read`,{method:'PATCH'}),
  /** Emails a new verification link (rate limited by the server; errors carry its message). */
  sendVerification: () => request<{sent:boolean; already_verified?:boolean; resend_available_at:string|null}>('/api/auth/verify-email/send',{method:'POST'}),
  /** The token comes only from the link's #fragment and is sent once, in the request body. */
  confirmVerification: (token:string) => request<{verified:boolean}>('/api/auth/verify-email/confirm',{method:'POST',body:JSON.stringify({token})}),
  markAllNotificationsRead: (up_to_id?:number) => request<{updated:number}>('/api/notifications/read-all',{method:'POST',body:JSON.stringify(up_to_id ? {up_to_id} : {})}),
}
