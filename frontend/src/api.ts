// Origin of the API, without a trailing slash. Vercel builds refuse to run without it (vite.config.ts).
export const API = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/+$/, '')
export type College = { id:number; slug:string; name:string; center_latitude:number; center_longitude:number }
/** A college open for sign-up, with the hints the signup form shows. */
export type CollegeOption = { id:number; slug:string; name:string; email_domains:string[]; requires_email_domain:boolean; requires_join_code:boolean; accepts_join_code:boolean }
export type CollegeStats = { reports:number; open_lost:number; open_found:number; returned:number }
export type Item = { id:number; college_id:number; owner_id:number; status:'lost'|'found'|'resolved'; title:string; description:string; category:string; location_name:string; latitude:number; longitude:number; occurred_at:string; image_path:string|null; image_metadata:Record<string,unknown>; moderation_status?:'active'|'hidden'; created_at:string }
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
/* ---- Admin (college-scoped on the server; these types only describe what the API returns) ---- */
export type AccountStatus = 'active'|'suspended'
export type AdminUser = { id:number; name:string; email:string; email_verified:boolean; email_verified_at:string|null; is_admin:boolean; status:AccountStatus; created_at:string }
export type ModeratedItem = { id:number; owner_id:number; status:Item['status']; moderation_status:'active'|'hidden'; title:string; category:string; created_at:string }
export type ReportReason = 'spam'|'duplicate'|'inappropriate'|'suspicious'|'wrong_category'|'personal_information'|'other'
export type ReportStatus = 'open'|'resolved'|'dismissed'
export type ListingReport = { id:number; item_id:number; reporter_id:number; reason:ReportReason; details:string|null; status:ReportStatus; resolved_by_id:number|null; resolved_at:string|null; created_at:string; item:ModeratedItem }
export type ReviewStatus = 'normal'|'escalated'
export type AdminClaim = { id:number; item_id:number; claimant_id:number; status:ClaimReceipt['status']; review_status:ReviewStatus; verification_passed:boolean|null; reviewed_by_id:number|null; reviewed_at:string|null; created_at:string; item:ModeratedItem }
export type ClaimModerationAction = 'reopen'|'escalate'|'resolve_escalation'
export type AuditDetails = Record<string, string|number|boolean>
export type ClaimHistoryEntry = { id:number; action:string; actor_type:'user'|'cli'|'system'; actor_id:number|null; details:AuditDetails; note:string|null; created_at:string }
export type AuditEvent = { id:number; action:string; target_type:'claim'|'user'|'item'|'listing_report'; target_id:number|null; actor_type:'user'|'cli'|'system'; actor_id:number|null; details:AuditDetails; created_at:string }
export type TrustSignals = { claims_submitted:number; claims_pending:number; claims_approved:number; claims_rejected:number; claims_failed_verification:number; claims_escalated:number; listings_posted:number; listings_hidden:number; reports_against_listings:number; open_reports_against_listings:number; reports_submitted:number; reports_submitted_dismissed:number }
export type TrustSummary = { kind:'activity_signals'; user_id:number; account_status:AccountStatus; email_verified:boolean; is_admin:boolean; signals:TrustSignals }
export type Page = { limit?:number; before_id?:number }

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

/** A failed API call. `status` lets pages tell 403/404/409 apart; 401 is still handled centrally above. */
export class ApiError extends Error {
  status:number
  constructor(message:string, status:number) { super(message); this.name = 'ApiError'; this.status = status }
}

const query = (params:Record<string, string|number|undefined|null>) => {
  const qs = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== null && value !== '') qs.set(key, String(value)) })
  const text = qs.toString()
  return text ? `?${text}` : ''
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
    throw new ApiError(message, res.status)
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
  /** Short-lived signed link to a report's photo (see lib/photoUrl). `expires_in` is seconds; null = does not expire. */
  imageUrl: (id:number) => request<{url:string; expires_in:number|null}>(`/api/items/${id}/image-url`),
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

/* Admin endpoints. Every one is authorized and college-scoped by the server; nothing here grants access. */
export const adminApi = {
  users: (page:Page={}) => request<AdminUser[]>(`/api/admin/users${query(page)}`),
  user: (id:number) => request<AdminUser>(`/api/admin/users/${id}`),
  setUserStatus: (id:number, status:AccountStatus) => request<AdminUser>(`/api/admin/users/${id}/status`,{method:'PATCH',body:JSON.stringify({status})}),
  trustSummary: (id:number) => request<TrustSummary>(`/api/admin/users/${id}/trust-summary`),
  reports: (status:ReportStatus, page:Page={}) => request<ListingReport[]>(`/api/admin/moderation/reports${query({ status, ...page })}`),
  report: (id:number) => request<ListingReport>(`/api/admin/moderation/reports/${id}`),
  reviewReport: (id:number, status:'resolved'|'dismissed') => request<ListingReport>(`/api/admin/moderation/reports/${id}`,{method:'PATCH',body:JSON.stringify({status})}),
  moderateItem: (id:number, status:'active'|'hidden', report_id?:number) => request<ModeratedItem>(`/api/admin/moderation/items/${id}`,{method:'PATCH',body:JSON.stringify(report_id ? {status, report_id} : {status})}),
  claims: (filters:{status?:ClaimReceipt['status']; review_status?:ReviewStatus}={}, page:Page={}) => request<AdminClaim[]>(`/api/admin/claims${query({ ...filters, ...page })}`),
  claim: (id:number) => request<AdminClaim>(`/api/admin/claims/${id}`),
  moderateClaim: (id:number, action:ClaimModerationAction, reason:string, note?:string) => request<AdminClaim>(`/api/admin/claims/${id}`,{method:'PATCH',body:JSON.stringify(note ? {action, reason, note} : {action, reason})}),
  claimHistory: (id:number, page:Page={}) => request<ClaimHistoryEntry[]>(`/api/admin/claims/${id}/history${query(page)}`),
  audit: (filters:{action?:string; target_type?:string}={}, page:Page={}) => request<AuditEvent[]>(`/api/admin/audit${query({ ...filters, ...page })}`),
}
