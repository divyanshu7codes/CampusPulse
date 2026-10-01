import { LogIn } from 'lucide-react'
import { LinkButton } from '../components/ui/Button'
import { LoadingBlock } from '../components/ui/Feedback'
import { loginHref } from '../lib/router'

/** Shown on pages that need an account. */
export function SignInGate({ title, text, loading }: { title: string; text: string; loading?: boolean }) {
  if (loading) return <div className="container page"><LoadingBlock label="Checking your session" /></div>
  return (
    <div className="container page page-narrow">
      <div className="gate">
        <LogIn size={26} aria-hidden="true" />
        <h1>{title}</h1>
        <p>{text}</p>
        <div className="gate-actions">
          <LinkButton to={loginHref()}>Sign in</LinkButton>
          <LinkButton to="/register" variant="secondary">Create an account</LinkButton>
        </div>
      </div>
    </div>
  )
}
