import { ReactNode, useEffect, useLayoutEffect, useState } from 'react'
import { LogOut, MailCheck, RefreshCw, Send, ShieldCheck, ShieldX } from 'lucide-react'
import { api } from '../api'
import { BrandMark } from '../components/layout/Brand'
import { Button, LinkButton } from '../components/ui/Button'
import { Alert, LoadingBlock } from '../components/ui/Feedback'
import { loginHref, navigate, useLocation } from '../lib/router'
import { useApp, User } from '../state/AppState'

/*
 * Email verification. Links look like /verify-email#token=…  The fragment is never sent
 * to a server; the page drops it from the address bar straight away and only sends the
 * token to the API when the person presses "Verify my email" (so mail scanners that open
 * links can't use up the single-use token).
 */

type Phase = 'idle' | 'verifying' | 'verified' | 'verified-signed-out' | 'other-account' | 'invalid'

const tokenFromHash = (hash: string) => new URLSearchParams(hash.replace(/^#/, '')).get('token')
const readHashToken = () => tokenFromHash(window.location.hash)

export const maskEmail = (email: string) => {
  const [local, domain] = email.split('@')
  return domain ? `${local.slice(0, 2)}•••@${domain}` : '•••'
}

function useCountdown(until: string | null) {
  const [now, setNow] = useState(() => Date.now())
  const target = until ? Date.parse(until) : 0
  useEffect(() => {
    if (!target || target <= Date.now()) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [target])
  return Math.max(0, Math.ceil((target - now) / 1000))
}

const formatWait = (seconds: number) =>
  seconds >= 3600 ? `${Math.ceil(seconds / 3600)} h` : seconds >= 60 ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` : `${seconds}s`

export default function VerifyEmail() {
  const { user, sessionLoading, refresh, signOut, notify } = useApp()
  const { hash } = useLocation()
  const [token, setToken] = useState<string | null>(readHashToken)
  const [phase, setPhase] = useState<Phase>('idle')
  const [availableAt, setAvailableAt] = useState<string | null>(user?.verification_resend_available_at ?? null)
  const [sending, setSending] = useState(false)
  const [checking, setChecking] = useState(false)
  const wait = useCountdown(availableAt)

  // Take the token from the fragment and remove it from the address bar (and this history entry)
  // before anything else. Watching the hash also covers a link opened in a tab that is already on
  // this page, where the browser changes only the fragment and the page is not reloaded.
  useLayoutEffect(() => {
    const fromHash = tokenFromHash(hash)
    if (!fromHash) return
    setToken(fromHash)
    setPhase('idle')
    navigate('/verify-email', { replace: true })
  }, [hash])

  useEffect(() => { setAvailableAt(user?.verification_resend_available_at ?? null) }, [user?.verification_resend_available_at])

  const verify = async () => {
    if (!token) return
    setPhase('verifying')
    const wasVerified = Boolean(user?.email_verified)
    try {
      await api.confirmVerification(token)
    } catch {
      setToken(null)
      setPhase('invalid')
      return
    } finally {
      setToken(null) // the token is single-use; never keep it around
    }
    if (!user) { setPhase('verified-signed-out'); return }
    // A verified account has no usable token of its own, so success here means another account's link.
    if (wasVerified) { setPhase('other-account'); return }
    try {
      const me = await api.request<User>('/api/auth/me')
      await refresh()
      setPhase(me.email_verified ? 'verified' : 'other-account')
    } catch {
      setPhase('verified')
    }
  }

  const resend = async () => {
    setSending(true)
    try {
      const result = await api.sendVerification()
      if (result.already_verified) { await refresh(); return }
      setAvailableAt(result.resend_available_at)
      setPhase('idle')
      notify(`We sent a new link to ${maskEmail(user?.email ?? '')}.`, 'success')
    } catch (e: any) {
      notify(e?.message || 'Could not send the email. Try again shortly.', 'error')
      await refresh() // picks up the server's resend time for the countdown
    } finally {
      setSending(false)
    }
  }

  const recheck = async () => {
    setChecking(true)
    await refresh()
    setChecking(false)
  }

  const leave = () => { signOut(); navigate('/') }

  const card = (children: ReactNode) => (
    <div className="auth-page">
      <div className="auth-card verify-card">
        <BrandMark size={36} />
        {children}
      </div>
    </div>
  )

  if (token || phase === 'verifying') {
    return card(<>
      <h1>Verify your college email</h1>
      <p className="auth-lede">Confirm that this email address belongs to you to finish setting up CampusPulse.</p>
      <Button size="lg" block icon={<ShieldCheck size={18} aria-hidden="true" />} loading={phase === 'verifying'} onClick={verify}>
        Verify my email
      </Button>
    </>)
  }

  if (phase === 'verified' || (phase === 'idle' && user?.email_verified)) {
    return card(<>
      <span className="verify-icon verify-ok" aria-hidden="true"><MailCheck size={26} /></span>
      <h1>Your college email is verified.</h1>
      <p className="auth-lede">You can now report items, see matches, make claims and get notifications.</p>
      <LinkButton to="/browse" size="lg" block>Continue</LinkButton>
    </>)
  }

  if (phase === 'verified-signed-out') {
    return card(<>
      <span className="verify-icon verify-ok" aria-hidden="true"><MailCheck size={26} /></span>
      <h1>Your college email is verified.</h1>
      <p className="auth-lede">Sign in to continue to CampusPulse.</p>
      <LinkButton to={loginHref('/browse')} size="lg" block>Sign in</LinkButton>
    </>)
  }

  if (phase === 'other-account') {
    return card(<>
      <span className="verify-icon verify-ok" aria-hidden="true"><MailCheck size={26} /></span>
      <h1>Email verified</h1>
      <p className="auth-lede">This email was verified. Sign in with the account that owns this email.</p>
      <Button variant="secondary" block icon={<LogOut size={16} aria-hidden="true" />} onClick={() => { signOut(); navigate(loginHref('/browse')) }}>
        Sign out and switch account
      </Button>
    </>)
  }

  if (sessionLoading) return <div className="container page"><LoadingBlock label="Checking your account" /></div>

  if (!user) {
    return card(<>
      <h1>{phase === 'invalid' ? 'This link is invalid or has expired' : 'Verify your college email'}</h1>
      <p className="auth-lede">Sign in to see your verification status or to get a new link.</p>
      <LinkButton to={loginHref('/verify-email')} size="lg" block>Sign in</LinkButton>
    </>)
  }

  return card(<>
    {phase === 'invalid' && (
      <Alert tone="danger" title="This link is invalid or has expired">Links work once and expire after 24 hours. Send yourself a new one below.</Alert>
    )}
    <span className="verify-icon" aria-hidden="true">{phase === 'invalid' ? <ShieldX size={26} /> : <MailCheck size={26} />}</span>
    <h1>Check your college email</h1>
    <p className="auth-lede">
      We sent a verification link to <b>{maskEmail(user.email)}</b>. Open it and choose “Verify my email”.
      The link works once and expires after 24 hours.
    </p>
    <p className="verify-note">Until you verify, browsing, reporting, claims and notifications stay locked for your account.</p>
    <Button block icon={<Send size={16} aria-hidden="true" />} loading={sending} disabled={wait > 0} onClick={resend}>
      {wait > 0 ? `Resend available in ${formatWait(wait)}` : 'Resend verification email'}
    </Button>
    <Button variant="secondary" block icon={<RefreshCw size={16} aria-hidden="true" />} loading={checking} onClick={recheck}>
      I’ve verified, refresh
    </Button>
    <Button variant="ghost" block icon={<LogOut size={16} aria-hidden="true" />} onClick={leave}>Sign out</Button>
  </>)
}
