import { useEffect, useRef, useState } from 'react'
import { Fingerprint, Lock, Palette, ScanText, Shapes } from 'lucide-react'
import { api, ImageAnalysis, Item } from '../../api'
import { Button } from '../ui/Button'
import { Alert, Skeleton } from '../ui/Feedback'

const SWATCH: Record<string, string> = {
  black: '#1f2328', white: '#ffffff', gray: '#9aa0a6', brown: '#7a4b26', beige: '#e3d3b0', red: '#d93a2b',
  orange: '#f08a24', yellow: '#f2c230', green: '#3a9b4a', teal: '#1f9e95', blue: '#2f6fde', navy: '#1e2f66',
  purple: '#7d4cc2', pink: '#e86fa6',
}
const POLL_MS = 2000
const MAX_POLLS = 45

const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

/** "Mostly black", "Blue accents": plain words for the colour shares the server measured. */
export function describeColors(colors: ImageAnalysis['colors']) {
  return colors.filter(color => color.share >= 0.1).map((color, index) =>
    index === 0 && color.share >= 0.5 ? `Mostly ${color.name}` : index === 0 ? capitalize(color.name) : `${capitalize(color.name)} accents`)
}

/** Owner/admin only. Shows safe, derived details; raw text, codes and fingerprints are never sent here. */
export function PhotoAnalysisPanel({ item }: { item: Item }) {
  const [analysis, setAnalysis] = useState<ImageAnalysis | null>(null)
  const [error, setError] = useState('')
  const [reloadKey, setReloadKey] = useState(0)
  const polls = useRef(0)

  useEffect(() => {
    let active = true
    let timer: number | undefined
    polls.current = 0
    setAnalysis(null)
    setError('')
    const load = () => {
      api.imageAnalysis(item.id)
        .then(result => {
          if (!active) return
          setAnalysis(result)
          // The photo is analysed in the background after upload: keep checking until it settles.
          if (result.status === 'pending' && ++polls.current < MAX_POLLS) timer = window.setTimeout(load, POLL_MS)
        })
        .catch((e: any) => { if (active) setError(e?.message || 'Could not load the photo analysis.') })
    }
    load()
    return () => { active = false; window.clearTimeout(timer) }
  }, [item.id, item.image_path, item.status, reloadKey])

  return (
    <section className="detail-section" aria-labelledby="detected-title">
      <div className="section-head">
        <div>
          <h2 id="detected-title"><ScanText size={20} aria-hidden="true" />What we detected</h2>
          <p>Read from your photo on this server. Only you and your college’s admins can see this.</p>
        </div>
      </div>
      {error ? (
        <Alert tone="danger" title="Couldn’t load the photo analysis" action={<Button variant="secondary" size="sm" onClick={() => setReloadKey(k => k + 1)}>Try again</Button>}>{error}</Alert>
      ) : !analysis ? (
        <div className="panel" aria-busy="true"><Skeleton style={{ height: 18, width: '40%' }} /><Skeleton style={{ height: 14, width: '70%', marginTop: 12 }} /></div>
      ) : <AnalysisBody analysis={analysis} onRetry={() => setReloadKey(k => k + 1)} stillPending={analysis.status === 'pending' && polls.current >= MAX_POLLS} />}
    </section>
  )
}

function AnalysisBody({ analysis, onRetry, stillPending }: { analysis: ImageAnalysis; onRetry: () => void; stillPending: boolean }) {
  if (analysis.status === 'none') {
    return <div className="panel detected-empty">This photo hasn’t been analysed yet. Matching still uses the photo itself.</div>
  }
  if (analysis.status === 'pending') {
    return (
      <div className="panel detected-empty" role="status">
        {stillPending ? <>Still analysing this photo. <Button variant="ghost" size="sm" onClick={onRetry}>Check again</Button></>
          : <><span className="detected-spinner" aria-hidden="true" />Analysing the photo…</>}
      </div>
    )
  }
  if (analysis.status !== 'done') {
    return (
      <div className="panel detected-empty">
        {analysis.status === 'skipped' ? 'The stored photo could not be found, so it wasn’t analysed.' : 'We couldn’t analyse this photo.'} Matching still uses the other signals.
      </div>
    )
  }
  const colorWords = describeColors(analysis.colors)
  const objects = analysis.labels.filter(label => label.kind === 'object')
  const materials = analysis.labels.filter(label => label.kind === 'material')
  const textUnavailable = analysis.error_code === 'ocr_unavailable' || analysis.error_code === 'ocr_failed'

  return (
    <div className="panel detected">
      {analysis.sensitive_text_detected && (
        <Alert tone="warning" title="Sensitive text detected: consider cropping the photo">
          Something like a phone number, email, ID or roll number appears in the photo. We didn’t store it, but anyone who opens the photo can still read it.
        </Alert>
      )}
      <dl className="detected-list">
        <div>
          <dt><Palette size={15} aria-hidden="true" />Colours</dt>
          <dd>
            {colorWords.length ? (
              <ul className="detected-chips">
                {analysis.colors.filter(c => c.share >= 0.1).map((color, index) => (
                  <li key={color.name} className="detected-chip">
                    <span className="detected-swatch" style={{ background: SWATCH[color.name] ?? '#ccc' }} aria-hidden="true" />
                    {colorWords[index]}<span className="detected-share">{Math.round(color.share * 100)}%</span>
                  </li>
                ))}
              </ul>
            ) : 'No clear colour'}
          </dd>
        </div>
        {(objects.length > 0 || materials.length > 0) && (
          <div>
            <dt><Shapes size={15} aria-hidden="true" />Looks like</dt>
            <dd>{[...objects, ...materials].map(label => `${label.label} (${Math.round(label.confidence * 100)}%)`).join(' · ')}</dd>
          </div>
        )}
        <div>
          <dt><ScanText size={15} aria-hidden="true" />Visible text</dt>
          <dd>
            {analysis.text_cleared ? 'Text details were removed when this item was returned.'
              : textUnavailable ? 'Text reading wasn’t available for this photo.'
              : analysis.text_terms.length ? <>Brand/model text detected: <span className="detected-terms">{analysis.text_terms.join(' · ')}</span></>
              : analysis.visible_text_found ? 'Some text was found, but none of it was kept.'
              : 'No readable text found.'}
          </dd>
        </div>
        {analysis.identifier_count > 0 && (
          <div>
            <dt><Fingerprint size={15} aria-hidden="true" />Identifying code</dt>
            <dd>{analysis.identifier_count === 1 ? 'A serial number or asset tag was found.' : `${analysis.identifier_count} serial numbers or asset tags were found.`} Only a one-way fingerprint is kept, to recognise the same code on another report.</dd>
          </div>
        )}
      </dl>
      <p className="detected-foot"><Lock size={13} aria-hidden="true" />The photo’s raw text is never stored. Phone numbers, emails and ID numbers are discarded.</p>
    </div>
  )
}
