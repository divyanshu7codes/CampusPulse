import { useEffect, useRef, useState } from 'react'
import { Lock, ShieldCheck, ShieldX } from 'lucide-react'
import { api, ClaimQuestion, ClaimReceipt, Item } from '../../api'
import { loginHref, navigate } from '../../lib/router'
import { useApp } from '../../state/AppState'
import { Button } from '../ui/Button'
import { TextAreaField, TextField } from '../ui/Field'

type Stage = 'idle' | 'question' | 'answer' | 'result'
const STEPS: { stage: Stage; label: string }[] = [
  { stage: 'question', label: 'Private question' },
  { stage: 'answer', label: 'Your claim' },
  { stage: 'result', label: 'Result' },
]

/**
 * The verified-claim state machine, moved out of the old App.tsx with the
 * same stages, requests, payload and validation rules:
 *   idle → question (GET claim-question) → answer → result (POST claims)
 * The answer is never displayed back and is cleared after sending.
 */
export function ClaimFlow({ item, hasPendingClaim = false }: { item: Item; hasPendingClaim?: boolean }) {
  const { user, refresh, notify } = useApp()
  const [claimStage, setClaimStage] = useState<Stage>('idle')
  const [claimQuestion, setClaimQuestion] = useState<ClaimQuestion | null>(null)
  const [claimAnswer, setClaimAnswer] = useState('')
  const [claimText, setClaimText] = useState('')
  const [claimReceipt, setClaimReceipt] = useState<ClaimReceipt | null>(null)
  const [claimBusy, setClaimBusy] = useState(false)
  const [starting, setStarting] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const startArea = useRef<HTMLDivElement>(null)
  const lastStage = useRef<Stage>('idle')

  // Keep keyboard/screen-reader focus with the flow as steps replace each other.
  useEffect(() => {
    if (claimStage === lastStage.current) return
    const previous = lastStage.current
    lastStage.current = claimStage
    if (claimStage !== 'idle') heading.current?.focus()
    else if (previous !== 'idle') startArea.current?.querySelector<HTMLElement>('button')?.focus()
  }, [claimStage])

  const closeClaim = () => {
    setClaimStage('idle'); setClaimQuestion(null); setClaimAnswer(''); setClaimText(''); setClaimReceipt(null)
  }
  useEffect(closeClaim, [item.id])

  const startClaim = async () => {
    if (!user) { navigate(loginHref()); return }
    setStarting(true)
    try {
      const question = await api.claimQuestion(item.id)
      setClaimQuestion(question); setClaimAnswer(''); setClaimText(''); setClaimReceipt(null); setClaimStage('question')
    } catch (e: any) {
      notify(e?.message || 'Could not start the claim.', 'error')
    } finally {
      setStarting(false)
    }
  }

  const sendClaim = async () => {
    if (!claimQuestion) return
    setClaimBusy(true)
    try {
      const receipt = await api.claim(item.id, { message: claimText, ...(claimQuestion.required ? { verification_answer: claimAnswer } : {}) })
      setClaimReceipt(receipt); setClaimAnswer(''); setClaimStage('result')
      await refresh()
    } catch (e: any) {
      notify(e?.message || 'Could not submit the claim.', 'error')
    } finally {
      setClaimBusy(false)
    }
  }

  if (claimStage === 'idle' && hasPendingClaim) {
    return (
      <div className="claim-start" ref={startArea}>
        <p className="claim-start-pending"><ShieldCheck size={16} aria-hidden="true" />Your claim on this item is waiting for the finder’s review.</p>
      </div>
    )
  }

  if (claimStage === 'idle') {
    return (
      <div className="claim-start" ref={startArea}>
        <Button variant="primary" size="lg" block icon={<ShieldCheck size={18} aria-hidden="true" />} onClick={startClaim} loading={starting}>
          {user ? 'This is mine — start a verified claim' : 'Sign in to claim this item'}
        </Button>
        <p className="claim-start-note"><Lock size={13} aria-hidden="true" />If the finder set a private question, your answer is checked privately and never shown to anyone.</p>
      </div>
    )
  }

  const currentIndex = STEPS.findIndex(step => step.stage === claimStage)
  const canSend = !(claimBusy || claimText.trim().length < 5 || (!!claimQuestion?.required && claimAnswer.trim().length < 2))

  return (
    <section className="claim-flow" aria-labelledby="claim-flow-title">
      <div className="claim-flow-head">
        <h3 id="claim-flow-title" ref={heading} tabIndex={-1}>Claim this item</h3>
        {claimStage !== 'result' && <Button variant="ghost" size="sm" onClick={closeClaim}>Cancel</Button>}
      </div>
      <ol className="stepper" aria-label="Claim steps">
        {STEPS.map((step, index) => (
          <li key={step.stage} className={index < currentIndex ? 'is-done' : index === currentIndex ? 'is-current' : ''} aria-current={index === currentIndex ? 'step' : undefined}>
            <span className="stepper-num" aria-hidden="true">{index + 1}</span>
            <span>{step.label}</span>
          </li>
        ))}
      </ol>

      {claimStage === 'question' && (
        <div className="claim-step">
          <div className="question-card">
            <p className="question-card-label"><Lock size={14} aria-hidden="true" />{claimQuestion?.required ? 'The finder asks' : 'No private question'}</p>
            <p className="question-card-text">{claimQuestion?.required ? claimQuestion.question : 'The finder didn’t set a private question. They will review your claim themselves.'}</p>
          </div>
          <Button variant="primary" block onClick={() => setClaimStage('answer')} data-autofocus>Continue</Button>
        </div>
      )}

      {claimStage === 'answer' && (
        <div className="claim-step">
          <TextAreaField
            label="Why do you believe this item is yours?"
            hint="Add details only the owner would know: marks, contents, where you last had it. At least 5 characters."
            value={claimText}
            onChange={event => setClaimText(event.target.value)}
            rows={4}
            maxLength={1500}
            data-autofocus
          />
          {claimQuestion?.required && (
            <TextField
              label="Your answer to the private question"
              hint="Checked privately. It isn’t stored or shown to the finder."
              type="password"
              autoComplete="off"
              value={claimAnswer}
              onChange={event => setClaimAnswer(event.target.value)}
              maxLength={500}
            />
          )}
          <Button variant="primary" block disabled={!canSend} loading={claimBusy} onClick={sendClaim}>
            {claimBusy ? 'Checking privately…' : 'Submit claim'}
          </Button>
        </div>
      )}

      {claimStage === 'result' && claimReceipt && (
        <div className="claim-step" aria-live="polite">
          <div className={`claim-result ${claimReceipt.verification_passed === false ? 'is-failed' : 'is-passed'}`}>
            {claimReceipt.verification_passed === false ? <ShieldX size={22} aria-hidden="true" /> : <ShieldCheck size={22} aria-hidden="true" />}
            <div>
              <p className="claim-result-title">
                {claimReceipt.verification_passed === false ? 'Verification failed' : claimReceipt.verification_passed === true ? 'Verification passed' : 'Claim submitted'}
              </p>
              <p>
                {claimReceipt.verification_passed === false
                  ? 'Your answer didn’t match, so this claim can’t move to the finder’s review.'
                  : claimReceipt.verification_passed === true
                    ? 'Your claim is waiting for the finder’s review. Follow it under My activity.'
                    : 'No private question was set. Your claim is waiting for the finder’s review.'}
              </p>
            </div>
          </div>
          <Button variant="secondary" block onClick={closeClaim}>Done</Button>
        </div>
      )}
    </section>
  )
}
