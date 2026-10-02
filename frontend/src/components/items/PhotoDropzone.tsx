import { ChangeEvent, DragEvent, useEffect, useId, useRef, useState } from 'react'
import { Camera, ImagePlus, Images, Trash2 } from 'lucide-react'
import { ImagePreparationError, prepareImage } from '../../lib/image'
import { IconButton } from '../ui/Button'

const ACCEPTED = ['image/jpeg', 'image/png', 'image/webp']
const MAX_BYTES = 8 * 1024 * 1024 // mirrors the API's own limit; checked on the prepared photo that is uploaded

type Details = { width: number; height: number; originalBytes: number }
const formatBytes = (bytes: number) => (bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`)

/**
 * Photo picker. Desktop: drop zone / file chooser. Touch screens (mobile.css): "Take photo" (camera hint;
 * browsers may ignore it) and "Choose from gallery". Every photo is prepared in the browser (resized,
 * metadata removed, generic name) and only the prepared copy is passed on; nothing is stored.
 */
export function PhotoDropzone({ file, onChange, hint }: { file: File | null; onChange: (file: File | null) => void; hint?: string }) {
  const id = useId()
  const [preview, setPreview] = useState<string | null>(null)
  const [details, setDetails] = useState<Details | null>(null)
  const [dragging, setDragging] = useState(false)
  const [processing, setProcessing] = useState(false)
  const [error, setError] = useState('')
  const latest = useRef(0) // only the most recent selection may update the picker

  useEffect(() => {
    if (!file) { setPreview(null); return }
    const url = URL.createObjectURL(file)
    setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [file])
  useEffect(() => { if (!file) setDetails(null) }, [file])

  const accept = async (candidate: File | undefined | null) => {
    if (!candidate) return
    const attempt = ++latest.current
    if (!ACCEPTED.includes(candidate.type)) { setError('Use a JPG, PNG, or WebP image.'); return }
    setError('')
    setProcessing(true)
    try {
      const prepared = await prepareImage(candidate)
      if (attempt !== latest.current) return
      if (prepared.file.size > MAX_BYTES) { setError('The photo must be 8 MB or smaller. Try another photo.'); return }
      setDetails({ width: prepared.width, height: prepared.height, originalBytes: prepared.originalBytes })
      onChange(prepared.file)
    } catch (e) {
      if (attempt !== latest.current) return
      setError(e instanceof ImagePreparationError ? e.message : 'This photo couldn’t be prepared. Try another one.')
    } finally {
      if (attempt === latest.current) setProcessing(false)
    }
  }

  // accept() reports its own errors in the picker, so these calls are intentionally not awaited.
  const fromInput = (event: ChangeEvent<HTMLInputElement>) => { const picked = event.target.files?.[0]; event.target.value = ''; void accept(picked) }
  const onDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault()
    setDragging(false)
    void accept(event.dataTransfer.files?.[0])
  }

  if (file && preview) {
    const reduced = details && details.originalBytes > file.size * 1.1
    return (
      <div>
        <div className="dropzone dropzone-filled">
          <img src={preview} alt="Selected photo preview" />
          <div className="dropzone-file">
            <b>Photo ready</b>
            <span>{formatBytes(file.size)}{details ? ` · ${details.width} × ${details.height}` : ''}</span>
            {reduced && <span>Reduced from {formatBytes(details.originalBytes)} before upload</span>}
          </div>
          <IconButton label="Remove photo" onClick={() => { latest.current++; setError(''); onChange(null) }}><Trash2 size={17} /></IconButton>
        </div>
        {error && <p className="field-error" role="alert">{error}</p>}
      </div>
    )
  }

  return (
    <div className="photo-picker" aria-busy={processing}>
      <label
        htmlFor={id}
        className={`dropzone ${dragging ? 'is-dragging' : ''} ${error ? 'field-invalid' : ''}`}
        onDragOver={event => { event.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <ImagePlus size={26} strokeWidth={1.6} aria-hidden="true" />
        <span className="dropzone-title">Add a photo</span>
        <span className="dropzone-sub">Drag it here or choose a file. JPG, PNG or WebP, up to 8 MB.</span>
        <input id={id} className="visually-hidden-input" type="file" accept={ACCEPTED.join(',')} onChange={fromInput} aria-describedby={`${id}-hint`} disabled={processing} />
      </label>
      <div className="photo-actions">
        <label className="btn btn-primary btn-md photo-action">
          <Camera size={17} aria-hidden="true" /><span>Take photo</span>
          <input className="visually-hidden-input" type="file" accept="image/*" capture="environment" onChange={fromInput} aria-describedby={`${id}-hint`} disabled={processing} />
        </label>
        <label className="btn btn-secondary btn-md photo-action">
          <Images size={17} aria-hidden="true" /><span>Choose from gallery</span>
          <input className="visually-hidden-input" type="file" accept={ACCEPTED.join(',')} onChange={fromInput} aria-describedby={`${id}-hint`} disabled={processing} />
        </label>
      </div>
      {processing && <p className="photo-processing" role="status"><span className="spinner" aria-hidden="true" />Preparing your photo…</p>}
      <p id={`${id}-hint`} className={error ? 'field-error' : 'field-hint'} role={error ? 'alert' : undefined}>{error || hint}</p>
    </div>
  )
}
