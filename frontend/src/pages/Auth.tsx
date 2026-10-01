import { FormEvent, useEffect, useState } from 'react'
import { Eye, EyeOff } from 'lucide-react'
import { api, CollegeOption } from '../api'
import { BrandMark } from '../components/layout/Brand'
import { Button, IconButton, LinkButton } from '../components/ui/Button'
import { Alert } from '../components/ui/Feedback'
import { FieldShell, SelectField, TextField } from '../components/ui/Field'
import { Link, navigate, safeNext, useLocation } from '../lib/router'
import { useApp } from '../state/AppState'

export default function Auth({ mode }: { mode: 'login' | 'register' }) {
  const { user, completeSignIn, notify, signOut } = useApp()
  const { search } = useLocation()
  const next = safeNext(search.get('next'))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const isLogin = mode === 'login'
  const [colleges, setColleges] = useState<CollegeOption[] | null>(null)
  const [collegesError, setCollegesError] = useState('')
  const [collegeId, setCollegeId] = useState('')
  const college = colleges?.find(option => String(option.id) === collegeId)

  // Signup needs the list of colleges that are open for registration.
  useEffect(() => {
    if (isLogin) return
    let active = true
    api.colleges()
      .then(list => { if (active) { setColleges(list); if (list.length === 1) setCollegeId(String(list[0].id)) } })
      .catch((e: any) => { if (active) { setColleges([]); setCollegesError(e?.message || 'Could not load colleges.') } })
    return () => { active = false }
  }, [isLogin])
  const switchHref = `${isLogin ? '/register' : '/login'}${search.get('next') ? `?next=${encodeURIComponent(next)}` : ''}`

  // Same request as before: the form's fields as JSON to /api/auth/login or /register,
  // then access_token is stored under localStorage 'token'.
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    const form = new FormData(event.currentTarget)
    try {
      const path = mode === 'register' ? '/api/auth/register' : '/api/auth/login'
      const fields: Record<string, unknown> = Object.fromEntries(form)
      if (!isLogin) {
        // The server validates membership of the chosen college; it never trusts this id on its own.
        delete fields.college
        fields.college_id = Number(collegeId)
        if (!fields.join_code) delete fields.join_code
      }
      const data = await api.request<any>(path, { method: 'POST', body: JSON.stringify(fields) })
      await completeSignIn(data.access_token)
      if (mode === 'register' || data.user?.email_verified === false) {
        // New and unverified accounts finish on the verification page.
        notify(mode === 'register' ? 'Account created. Check your college email to verify it.' : 'Verify your college email to continue.', 'success')
        navigate('/verify-email', { replace: true })
        return
      }
      notify(`Welcome${data.user?.name ? `, ${data.user.name}` : ''}!`, 'success')
      navigate(next, { replace: true })
    } catch (err: any) {
      setError(err?.message || 'Something went wrong. Try again.')
    } finally {
      setBusy(false)
    }
  }

  if (user) {
    return (
      <div className="auth-page">
        <div className="auth-card">
          <BrandMark size={36} />
          <h1>You’re signed in</h1>
          <p className="auth-lede">Signed in as {user.name} ({user.email}) at {user.college.name}.</p>
          <LinkButton to={next} block>Continue</LinkButton>
          <Button variant="ghost" block onClick={signOut}>Sign out and use another account</Button>
        </div>
      </div>
    )
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <BrandMark size={36} />
        <h1>{isLogin ? 'Sign in to CampusPulse' : 'Create your account'}</h1>
        <p className="auth-lede">{isLogin ? 'Report items, see possible matches, and follow your claims.' : 'Join your campus community to report items and claim what’s yours.'}</p>

        {error && <Alert tone="danger" title={isLogin ? 'Couldn’t sign you in' : 'Couldn’t create the account'}>{error}</Alert>}

        {!isLogin && colleges?.length === 0 && (
          <Alert tone="warning" title="Sign-up isn’t open yet">
            {collegesError || 'No college is accepting new accounts right now. Ask your campus CampusPulse admin to open registration.'}
          </Alert>
        )}

        <form className="auth-form" onSubmit={submit}>
          {!isLogin && (
            <SelectField label="Your college" name="college" required value={collegeId} onChange={event => setCollegeId(event.target.value)}
              disabled={!colleges?.length} hint="You’ll only see and match reports from this college.">
              <option value="" disabled>{colleges === null ? 'Loading colleges…' : 'Choose your college'}</option>
              {colleges?.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
            </SelectField>
          )}
          {!isLogin && <TextField label="Your name" name="name" autoComplete="name" required minLength={2} maxLength={100} />}
          <TextField label="Email" name="email" type="email" autoComplete="email" required
            hint={!isLogin && college?.email_domains.length ? emailHint(college) : undefined} />
          <FieldShell label="Password" hint={isLogin ? undefined : 'At least 8 characters.'}>
            {({ id, describedBy }) => (
              <div className="input-with-action">
                <input id={id} className="input" name="password" type={showPassword ? 'text' : 'password'} autoComplete={isLogin ? 'current-password' : 'new-password'} required minLength={8} maxLength={128} aria-describedby={describedBy} />
                <IconButton label={showPassword ? 'Hide password' : 'Show password'} aria-pressed={showPassword} onClick={() => setShowPassword(v => !v)}>
                  {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                </IconButton>
              </div>
            )}
          </FieldShell>
          {!isLogin && college && (college.requires_join_code || college.accepts_join_code) && (
            <TextField label="Join code" name="join_code" autoComplete="off" spellCheck={false} maxLength={128}
              required={college.requires_join_code} optional={!college.requires_join_code}
              hint={college.requires_join_code ? 'Your college shares this code with its members.' : 'Only needed if your email isn’t on the college domain.'} />
          )}
          <Button type="submit" size="lg" block loading={busy} disabled={!isLogin && !college}>{busy ? 'Please wait…' : isLogin ? 'Sign in' : 'Create account'}</Button>
        </form>

        <p className="auth-switch">
          {isLogin ? 'New to CampusPulse?' : 'Already have an account?'} <Link to={switchHref}>{isLogin ? 'Create an account' : 'Sign in'}</Link>
        </p>
      </div>
    </div>
  )
}

function emailHint(college: CollegeOption) {
  const domains = college.email_domains.map(domain => '@' + domain).join(', ')
  if (college.requires_email_domain) return `Use your college email (${domains}).`
  return `Use your college email (${domains}), or enter the join code below.`
}
