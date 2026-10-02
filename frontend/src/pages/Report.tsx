import { FormEvent, useEffect, useRef, useState } from 'react'
import { Lightbulb, Lock, LogIn, PackageOpen, Search } from 'lucide-react'
import { api, Item } from '../api'
import { LocationPicker, Coordinates } from '../components/items/LocationPicker'
import { PhotoDropzone } from '../components/items/PhotoDropzone'
import { Button, LinkButton } from '../components/ui/Button'
import { Alert, LoadingBlock } from '../components/ui/Feedback'
import { SelectField, TextAreaField, TextField } from '../components/ui/Field'
import { toLocalInputValue } from '../lib/format'
import { CATEGORIES } from '../lib/items'
import { Link, loginHref, navigate } from '../lib/router'
import { useApp } from '../state/AppState'

type Kind = 'lost' | 'found'
type Errors = Partial<Record<'title' | 'location_name' | 'coords' | 'occurred_at' | 'verification_question' | 'verification_answer', string>>

const COPY = {
  lost: {
    title: 'Report a lost item',
    lede: 'Tell us what you lost. We’ll compare it with items people have found and show you likely matches.',
    itemLabel: 'What did you lose?',
    itemPlaceholder: 'e.g. Black JanSport backpack',
    descPlaceholder: 'Colour, brand, stickers, what was inside…',
    whereLabel: 'Where did you last have it?',
    whenLabel: 'When did you lose it?',
    photoHint: 'A photo of the item, or the same model, makes photo matching possible.',
    submit: 'Post lost report',
    tips: [
      'Mention anything distinctive: scratches, stickers, a name tag, a case colour.',
      'Pin the place you last remember having it. Nearby found reports score higher.',
      'A photo of the same model helps if you don’t have one of your own item.',
    ],
  },
  found: {
    title: 'Report a found item',
    lede: 'Thanks for helping. Post what you found and we’ll surface lost reports that could be the owner’s.',
    itemLabel: 'What did you find?',
    itemPlaceholder: 'e.g. Silver laptop in a grey sleeve',
    descPlaceholder: 'Colour, brand, condition. Keep one detail back for your private question.',
    whereLabel: 'Where did you find it?',
    whenLabel: 'When did you find it?',
    photoHint: 'Photos are the strongest matching signal. Avoid showing ID numbers or personal details.',
    submit: 'Post found report',
    tips: [
      'Keep one identifying detail out of the description and use it as your private question.',
      'Only the person who answers correctly can send you a claim for review.',
      'You approve the claim yourself, and only then is the item marked as returned.',
    ],
  },
}

export default function Report({ kind }: { kind: Kind }) {
  const { user, sessionLoading, refresh, notify, rememberItem, campusCenter } = useApp()
  const copy = COPY[kind]
  const [title, setTitle] = useState('')
  const [category, setCategory] = useState(CATEGORIES[0])
  const [description, setDescription] = useState('')
  const [locationName, setLocationName] = useState('')
  const [coords, setCoords] = useState<Coordinates>({ latitude: String(campusCenter[0]), longitude: String(campusCenter[1]) })
  // If the session (and so the college centre) loads after mount, move the untouched default pin there.
  const defaultCoords = useRef(coords)
  useEffect(() => {
    const next = { latitude: String(campusCenter[0]), longitude: String(campusCenter[1]) }
    setCoords(current => (current.latitude === defaultCoords.current.latitude && current.longitude === defaultCoords.current.longitude ? next : current))
    defaultCoords.current = next
  }, [campusCenter])
  // Local time, not UTC (the old default used toISOString(), which was hours off outside UTC).
  const [occurredAt, setOccurredAt] = useState(() => toLocalInputValue())
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')
  const [image, setImage] = useState<File | null>(null)
  const [errors, setErrors] = useState<Errors>({})
  const [formError, setFormError] = useState('')
  const [busy, setBusy] = useState(false)
  const alertRef = useRef<HTMLDivElement>(null)
  // Set when the report was created but its photo upload failed: retrying uploads to this report only.
  const [posted, setPosted] = useState<Item | null>(null)
  const [photoError, setPhotoError] = useState('')
  const photoAlertRef = useRef<HTMLDivElement>(null)

  if (!user) {
    if (sessionLoading) return <div className="container page"><LoadingBlock label="Checking your session" /></div>
    return (
      <div className="container page page-narrow">
        <div className="gate">
          <LogIn size={26} aria-hidden="true" />
          <h1>{copy.title}</h1>
          <p>Sign in to post a report. That way only you can manage it, and people who claim your item can be verified.</p>
          <div className="gate-actions">
            <LinkButton to={loginHref(`/report/${kind}`)}>Sign in</LinkButton>
            <LinkButton to={`/register?next=${encodeURIComponent(`/report/${kind}`)}`} variant="secondary">Create an account</LinkButton>
          </div>
          <Link to="/browse">Browse existing reports instead</Link>
        </div>
      </div>
    )
  }

  const validate = (): Errors => {
    const next: Errors = {}
    if (title.trim().length < 3) next.title = 'Give the item a name of at least 3 characters.'
    if (locationName.trim().length < 2) next.location_name = 'Describe the place, for example “Main library, ground floor”.'
    const lat = Number(coords.latitude), lng = Number(coords.longitude)
    if (coords.latitude === '' || coords.longitude === '' || !Number.isFinite(lat) || !Number.isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180) {
      next.coords = 'Pick a point on the map.'
    }
    if (!occurredAt || Number.isNaN(new Date(occurredAt).getTime())) next.occurred_at = 'Add the date and time.'
    if (kind === 'found') {
      const q = question.trim(), a = answer.trim()
      if (q && !a) next.verification_answer = 'Add the answer, or clear the question.'
      if (a && !q) next.verification_question = 'Add the question, or clear the answer.'
      if (q && q.length < 5) next.verification_question = 'Make the question at least 5 characters.'
      if (a && a.length < 2) next.verification_answer = 'Make the answer at least 2 characters.'
    }
    return next
  }

  const finish = async (item: Item, photoFailed: boolean) => {
    rememberItem(item)
    await refresh()
    navigate(`/items/${item.id}?created=1${photoFailed ? '&photo=failed' : ''}`)
  }

  /** One upload attempt for the already-created report (never re-creates it, never retries on its own). */
  const retryPhoto = async (item: Item) => {
    if (!image) { await finish(item, true); return }
    setBusy(true)
    setPhotoError('')
    try {
      const saved = await api.upload(item.id, image)
      notify('Photo added. We are looking for a match.', 'success')
      await finish(saved, false)
    } catch (error: any) {
      setPhotoError(error?.message || 'The photo could not be uploaded.')
      requestAnimationFrame(() => photoAlertRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' }))
    } finally {
      setBusy(false)
    }
  }

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (posted) { await retryPhoto(posted); return }
    const found = validate()
    setErrors(found)
    setFormError('')
    if (Object.keys(found).length) {
      const first = event.currentTarget.querySelector<HTMLElement>('[aria-invalid="true"], .location-picker.field-invalid button')
      first?.focus()
      return
    }
    setBusy(true)
    // Same fields and conversions the original form sent.
    const privateQuestion = question.trim()
    const privateAnswer = answer.trim()
    try {
      const item = await api.create({
        status: kind,
        title,
        category,
        description,
        verification_question: privateQuestion || undefined,
        verification_answer: privateAnswer || undefined,
        location_name: locationName,
        latitude: Number(coords.latitude),
        longitude: Number(coords.longitude),
        occurred_at: new Date(occurredAt).toISOString(),
      })
      let saved = item
      if (image) {
        try {
          saved = await api.upload(item.id, image)
        } catch (error: any) {
          // The report exists; keep the photo and offer a retry or continuing without it (no navigation).
          rememberItem(item)
          setPosted(item)
          setPhotoError(error?.message || 'The photo could not be uploaded.')
          notify('Report saved, but the photo didn’t upload.', 'error')
          requestAnimationFrame(() => photoAlertRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' }))
          return
        }
      }
      notify('Report posted. We are looking for a match.', 'success')
      await finish(saved, false)
    } catch (err: any) {
      const message = err?.message || 'The report could not be posted.'
      setFormError(message)
      notify(message, 'error')
      requestAnimationFrame(() => alertRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' }))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="container page">
      <div className="report-head">
        <div className="segmented segmented-lg" role="group" aria-label="Report type">
          <button type="button" aria-pressed={kind === 'lost'} disabled={Boolean(posted)} onClick={() => navigate('/report/lost', { replace: true })}><Search size={16} aria-hidden="true" />I lost something</button>
          <button type="button" aria-pressed={kind === 'found'} disabled={Boolean(posted)} onClick={() => navigate('/report/found', { replace: true })}><PackageOpen size={16} aria-hidden="true" />I found something</button>
        </div>
        <h1>{copy.title}</h1>
        <p>{copy.lede}</p>
      </div>

      <div className="report-layout">
        <form className="report-form" onSubmit={submit} noValidate>
          {formError && (
            <div ref={alertRef}>
              <Alert tone="danger" title="The report wasn’t posted">{formError}</Alert>
            </div>
          )}

          <fieldset className="form-section" disabled={Boolean(posted)}>
            <legend>The item</legend>
            <TextField label={copy.itemLabel} placeholder={copy.itemPlaceholder} value={title} onChange={e => setTitle(e.target.value)} error={errors.title} maxLength={160} required />
            <SelectField label="Category" value={category} onChange={e => setCategory(e.target.value)}>
              {CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
            </SelectField>
            <TextAreaField label="Description" optional placeholder={copy.descPlaceholder} value={description} onChange={e => setDescription(e.target.value)} rows={4} maxLength={2000} />
          </fieldset>

          <fieldset className="form-section" disabled={Boolean(posted)}>
            <legend>Where and when</legend>
            <TextField label={copy.whereLabel} placeholder="e.g. Main library, ground floor" value={locationName} onChange={e => setLocationName(e.target.value)} error={errors.location_name} maxLength={160} required />
            <LocationPicker value={coords} onChange={setCoords} error={errors.coords} />
            <TextField label={copy.whenLabel} type="datetime-local" value={occurredAt} onChange={e => setOccurredAt(e.target.value)} error={errors.occurred_at} hint="In your local time." required />
          </fieldset>

          <fieldset className="form-section">
            <legend>Photo</legend>
            {posted && (
              <div ref={photoAlertRef}>
                <Alert tone="warning" title="Your report was posted, but the photo didn’t upload">
                  {photoError} Retry the upload, choose a different photo, or continue without one.
                </Alert>
              </div>
            )}
            <PhotoDropzone file={image} onChange={setImage} hint={copy.photoHint} />
          </fieldset>

          {kind === 'found' && (
            <fieldset className="form-section" disabled={Boolean(posted)}>
              <legend><Lock size={16} aria-hidden="true" />Private question</legend>
              <p className="form-section-note">Optional, but recommended. Claimants must answer it before you review their claim. Set both fields or leave both blank.</p>
              <TextAreaField label="Question" optional placeholder="e.g. What sticker is on the back?" value={question} onChange={e => setQuestion(e.target.value)} error={errors.verification_question} rows={2} maxLength={500} />
              <TextField label="Answer" optional type="password" autoComplete="new-password" placeholder="Only used to check claims" value={answer} onChange={e => setAnswer(e.target.value)} error={errors.verification_answer} maxLength={500} hint="Stored as a one-way hash. Nobody can read it back, including you." />
            </fieldset>
          )}

          <div className="form-actions">
            {posted ? (
              <>
                <Button type="submit" size="lg" loading={busy}>{busy ? 'Uploading…' : image ? 'Retry photo upload' : 'Finish without a photo'}</Button>
                <Button variant="ghost" disabled={busy} onClick={() => finish(posted, true)}>Continue without photo</Button>
              </>
            ) : (
              <>
                <Button type="submit" size="lg" loading={busy}>{busy ? 'Posting…' : copy.submit}</Button>
                <Button variant="ghost" onClick={() => window.history.length > 1 ? window.history.back() : navigate('/browse')}>Cancel</Button>
              </>
            )}
          </div>
        </form>

        <aside className="report-aside" aria-labelledby="tips-title">
          <div className="tips">
            <h2 id="tips-title"><Lightbulb size={18} aria-hidden="true" />Tips for a good match</h2>
            <ul>{copy.tips.map(tip => <li key={tip}>{tip}</li>)}</ul>
          </div>
        </aside>
      </div>
    </div>
  )
}
