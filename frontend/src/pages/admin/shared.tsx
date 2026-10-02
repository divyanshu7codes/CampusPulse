import { DependencyList, ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { AlertTriangle, ShieldAlert } from 'lucide-react'
import { ApiError, AuditDetails, Page } from '../../api'
import { Button } from '../../components/ui/Button'
import { Alert, EmptyState, LoadingBlock } from '../../components/ui/Feedback'
import { Modal } from '../../components/ui/Modal'
import { Link, useLocation } from '../../lib/router'
import { useApp } from '../../state/AppState'
import { SignInGate } from '../Gate'

/*
 * Shared pieces of the admin area. The server authorizes and college-scopes every admin call;
 * the checks here only decide what to render, never what is allowed.
 */

export const PAGE_SIZE = 20

/** Loads one resource; ignores responses from superseded loads; `reload` fetches it again from the server. */
export function useResource<T>(load: () => Promise<T>, deps: DependencyList) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [loading, setLoading] = useState(true)
  const latest = useRef(0)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const run = useCallback(load, deps)
  const reload = useCallback(async () => {
    const id = ++latest.current
    setLoading(true)
    try {
      const value = await run()
      if (id === latest.current) { setData(value); setError(null) }
    } catch (e: any) {
      if (id === latest.current) setError(e instanceof Error ? e : new Error('Something went wrong'))
    } finally {
      if (id === latest.current) setLoading(false)
    }
  }, [run])
  useEffect(() => { setData(null); reload() }, [reload])
  return { data, error, loading, reload }
}

/** Server-side keyset pages (newest first, `before_id`), the same convention as notifications. */
export function usePaged<T extends { id: number }>(loadPage: (page: Page) => Promise<T[]>, deps: DependencyList, size = PAGE_SIZE) {
  const [items, setItems] = useState<T[]>([])
  const [error, setError] = useState<Error | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [hasMore, setHasMore] = useState(false)
  const latest = useRef(0)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const fetchPage = useCallback(loadPage, deps)
  const reload = useCallback(async () => {
    const id = ++latest.current
    setLoading(true)
    try {
      const page = await fetchPage({ limit: size })
      if (id !== latest.current) return
      setItems(page); setHasMore(page.length === size); setError(null)
    } catch (e: any) {
      if (id === latest.current) { setError(e instanceof Error ? e : new Error('Something went wrong')); setItems([]) }
    } finally {
      if (id === latest.current) setLoading(false)
    }
  }, [fetchPage, size])
  const loadMore = useCallback(async () => {
    const last = items[items.length - 1]
    if (!last) return
    const id = latest.current
    setLoadingMore(true)
    try {
      const page = await fetchPage({ limit: size, before_id: last.id })
      if (id !== latest.current) return
      setItems(current => [...current, ...page.filter(row => !current.some(existing => existing.id === row.id))])
      setHasMore(page.length === size)
    } catch (e: any) {
      if (id === latest.current) setError(e instanceof Error ? e : new Error('Something went wrong'))
    } finally {
      setLoadingMore(false)
    }
  }, [fetchPage, items, size])
  useEffect(() => { reload() }, [reload])
  return { items, error, loading, loadingMore, hasMore, reload, loadMore }
}

/** Runs one server action at a time, shows its outcome as a toast and re-reads the affected data afterwards. */
export function useAdminAction() {
  const { notify } = useApp()
  const [busy, setBusy] = useState<string | null>(null)
  const run = useCallback(async (key: string, action: () => Promise<unknown>, success: string, after?: () => Promise<unknown> | void) => {
    setBusy(key)
    try {
      await action()
      notify(success, 'success')
      return true
    } catch (e: any) {
      notify(e?.message || 'The action did not complete.', 'error')
      return false
    } finally {
      try { await after?.() } finally { setBusy(null) }
    }
  }, [notify])
  return { busy, run }
}

const STATUS_TITLE: Record<number, string> = {
  403: 'You don’t have access to this',
  404: 'Not found in your college',
  409: 'That change isn’t possible right now',
  422: 'The request wasn’t accepted',
  429: 'Too many requests',
}

/** A failed load, described by its HTTP status. 401s never get here: the session handler signs the person out. */
export function ErrorState({ error, onRetry, what = 'this page' }: { error: Error; onRetry?: () => void; what?: string }) {
  const status = error instanceof ApiError ? error.status : 0
  const title = STATUS_TITLE[status] ?? (status >= 500 ? 'The server had a problem' : `Couldn’t load ${what}`)
  const body = status >= 500 || !status ? 'Check your connection and try again.' : error.message
  return (
    <Alert tone={status === 404 || status === 403 ? 'warning' : 'danger'} title={title}
      action={onRetry && status !== 404 && status !== 403 ? <Button variant="secondary" size="sm" onClick={onRetry}>Try again</Button> : undefined}>
      {body}
    </Alert>
  )
}

const SECTIONS = [
  { to: '/admin', label: 'Overview', match: (p: string) => p === '/admin' },
  { to: '/admin/users', label: 'Users', match: (p: string) => p.startsWith('/admin/users') },
  { to: '/admin/moderation', label: 'Listing moderation', match: (p: string) => p.startsWith('/admin/moderation') },
  { to: '/admin/claims', label: 'Claims', match: (p: string) => p.startsWith('/admin/claims') },
  { to: '/admin/audit', label: 'Audit log', match: (p: string) => p.startsWith('/admin/audit') },
]

export function AdminNav() {
  const { pathname } = useLocation()
  return (
    <nav className="admin-nav" aria-label="Admin sections">
      {SECTIONS.map(section => (
        <Link key={section.to} to={section.to} aria-current={section.match(pathname) ? 'page' : undefined}>{section.label}</Link>
      ))}
    </nav>
  )
}

/** UI-side gate only (the API refuses non-admins, unverified and suspended accounts on every call). */
export function AdminGate({ title, children }: { title: string; children: ReactNode }) {
  const { user, sessionLoading } = useApp()
  if (!user) return <SignInGate loading={sessionLoading} title={title} text="Sign in with a college admin account to continue." />
  if (!user.is_admin || !user.email_verified) {
    return (
      <div className="container page page-narrow">
        <EmptyState icon={<ShieldAlert size={28} />} title="Admins only">This page is for college admins. Your account doesn’t have admin access.</EmptyState>
      </div>
    )
  }
  return <div className="container page admin-page"><AdminNav />{children}</div>
}

export function Loading({ label = 'Loading' }: { label?: string }) {
  return <LoadingBlock label={label} />
}

export function LoadMore({ hasMore, loading, onClick, label = 'Load more' }: { hasMore: boolean; loading: boolean; onClick: () => void; label?: string }) {
  if (!hasMore) return null
  return <div className="admin-load-more"><Button variant="secondary" loading={loading} onClick={onClick}>{label}</Button></div>
}

type ConfirmProps = {
  open: boolean; title: string; description: ReactNode; confirmLabel: string; tone?: 'primary' | 'danger'
  busy: boolean; onConfirm: () => void; onClose: () => void; children?: ReactNode; disabled?: boolean
}

/** Every sensitive admin action is confirmed first, with a plain explanation of what will happen. */
export function ConfirmDialog({ open, title, description, confirmLabel, tone = 'primary', busy, onConfirm, onClose, children, disabled }: ConfirmProps) {
  return (
    <Modal open={open} onClose={busy ? () => undefined : onClose} title={title} description={description}
      footer={<>
        <Button variant="ghost" onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant={tone} loading={busy} disabled={disabled} onClick={onConfirm} data-autofocus={children ? undefined : true}>{confirmLabel}</Button>
      </>}>
      {children}
    </Modal>
  )
}

export function Notice({ children }: { children: ReactNode }) {
  return <p className="admin-notice"><AlertTriangle size={15} aria-hidden="true" />{children}</p>
}

/* ---- Labels ---------------------------------------------------------------------------------- */

export const ACTION_LABEL: Record<string, string> = {
  'claim.approve': 'Claim approved',
  'claim.reject': 'Claim declined',
  'claim.auto_reject': 'Claim declined automatically',
  'claim.reopen': 'Claim reopened',
  'claim.escalate': 'Claim escalated',
  'claim.escalation_resolve': 'Escalation resolved',
  'admin.grant': 'Admin access granted',
  'admin.revoke': 'Admin access revoked',
  'admin.auto_grant': 'Admin access granted automatically',
  'user.suspend': 'Account suspended',
  'user.reactivate': 'Account reactivated',
  'listing.report': 'Listing reported',
  'listing.hide': 'Listing hidden',
  'listing.restore': 'Listing restored',
  'listing.report_resolve': 'Report resolved',
  'listing.report_dismiss': 'Report dismissed',
}
export const actionLabel = (action: string) => ACTION_LABEL[action] ?? action

/** What kind of claim decision a history entry is, so explicit and automatic changes are never confused. */
export function claimEventKind(action: string, details: AuditDetails) {
  if (action === 'claim.auto_reject') return 'Automatic: another claim on this listing was approved'
  if (action === 'claim.approve' || action === 'claim.reject') return details.reviewer_role === 'owner' ? 'Explicit review by the listing owner' : 'Explicit review by an admin'
  if (action === 'claim.reopen') return 'Reopened for review'
  if (action === 'claim.escalate') return 'Flagged for extra manual review'
  if (action === 'claim.escalation_resolve') return 'Extra review finished'
  return ''
}

export const REASON_LABEL: Record<string, string> = {
  spam: 'Spam', duplicate: 'Duplicate', inappropriate: 'Inappropriate', suspicious: 'Suspicious',
  wrong_category: 'Wrong category', personal_information: 'Personal information', other: 'Other',
  new_evidence: 'New evidence', incorrect_rejection: 'Incorrect rejection', owner_request: 'Owner request',
  moderation_review: 'Moderation review', conflicting_evidence: 'Conflicting evidence', duplicate_claim: 'Duplicate claim',
  suspicious_activity: 'Suspicious activity', ownership_dispute: 'Ownership dispute', manual_review: 'Manual review',
  verified_legitimate: 'Verified legitimate', evidence_reviewed: 'Evidence reviewed', duplicate_handled: 'Duplicate handled',
  no_action_needed: 'No action needed',
}
export const reasonLabel = (reason: string) => REASON_LABEL[reason] ?? reason

const STATE_LABEL: Record<string, string> = {
  pending: 'Awaiting review', approved: 'Approved', rejected: 'Declined', active: 'Active', suspended: 'Suspended',
  hidden: 'Hidden', open: 'Open', resolved: 'Resolved', dismissed: 'Dismissed', normal: 'Normal review', escalated: 'Escalated',
}
export const stateLabel = (value: string | number | boolean) => STATE_LABEL[String(value)] ?? String(value)

const DETAIL_LABEL: Record<string, string> = {
  previous_status: 'From', new_status: 'To', reason: 'Reason', item_id: 'Listing', report_id: 'Report',
  approved_claim_id: 'Approved claim', reviewer_role: 'Reviewed as', actor_role: 'Acting as', review: 'Review',
  note_recorded: 'Note saved', previous_is_admin: 'Was admin', new_is_admin: 'Is admin', source: 'Source',
}
const DETAIL_ORDER = Object.keys(DETAIL_LABEL)

function detailValue(key: string, value: string | number | boolean): ReactNode {
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (key === 'reason') return reasonLabel(String(value))
  if (key === 'previous_status' || key === 'new_status') return stateLabel(value)
  if (key === 'item_id') return <Link to={`/items/${value}`}>Listing #{value}</Link>
  if (key === 'report_id') return <Link to={`/admin/moderation/reports/${value}`}>Report #{value}</Link>
  if (key === 'approved_claim_id') return <Link to={`/admin/claims/${value}`}>Claim #{value}</Link>
  if (key === 'source') return value === 'cli' ? 'Server CLI' : value === 'verified_admin_email' ? 'Configured admin email, verified' : String(value)
  return String(value)
}

/** The audit details the API returns (already allow-listed server-side), as readable text. */
export function DetailList({ details }: { details: AuditDetails }) {
  const keys = Object.keys(details).sort((a, b) => DETAIL_ORDER.indexOf(a) - DETAIL_ORDER.indexOf(b))
  if (!keys.length) return null
  return (
    <dl className="admin-details">
      {keys.map(key => (
        <div key={key}><dt>{DETAIL_LABEL[key] ?? key}</dt><dd>{detailValue(key, details[key])}</dd></div>
      ))}
    </dl>
  )
}

export function Actor({ type, id }: { type: string; id: number | null }) {
  if (type === 'cli') return <>Server CLI</>
  if (type === 'system') return <>Automatic rule</>
  return id ? <Link to={`/admin/users/${id}`}>Member #{id}</Link> : <>Unknown</>
}

export function MemberLink({ id }: { id: number }) {
  return <Link to={`/admin/users/${id}`}>Member #{id}</Link>
}

export function StatePill({ value, tone }: { value: string; tone?: 'ok' | 'warn' | 'alert' | 'muted' }) {
  return <span className={`pill admin-pill admin-pill-${tone ?? 'muted'}`}>{stateLabel(value)}</span>
}
