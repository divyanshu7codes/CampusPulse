import { DragEvent, useEffect, useId, useState } from 'react'
import { ImagePlus, Trash2 } from 'lucide-react'
import { IconButton } from '../ui/Button'

const ACCEPTED = ['image/jpeg', 'image/png', 'image/webp']
const MAX_BYTES = 8 * 1024 * 1024 // mirrors the API's own limit

export function PhotoDropzone({ file, onChange, hint }: { file: File | null; onChange: (file: File | null) => void; hint?: string }) {
  const id = useId()
  const [preview, setPreview] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!file) { setPreview(null); return }
    const url = URL.createObjectURL(file)
    setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [file])

  const accept = (candidate: File | undefined | null) => {
    if (!candidate) return
    if (!ACCEPTED.includes(candidate.type)) { setError('Use a JPG, PNG, or WebP image.'); return }
    if (candidate.size > MAX_BYTES) { setError('The photo must be 8 MB or smaller.'); return }
    setError('')
    onChange(candidate)
  }

  const onDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault()
    setDragging(false)
    accept(event.dataTransfer.files?.[0])
  }

  if (file && preview) {
    return (
      <div className="dropzone dropzone-filled">
        <img src={preview} alt="Selected photo preview" />
        <div className="dropzone-file">
          <b>{file.name}</b>
          <span>{(file.size / 1024 / 1024).toFixed(1)} MB</span>
        </div>
        <IconButton label="Remove photo" onClick={() => onChange(null)}><Trash2 size={17} /></IconButton>
      </div>
    )
  }

  return (
    <div>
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
        <input id={id} className="visually-hidden-input" type="file" accept={ACCEPTED.join(',')} onChange={event => { accept(event.target.files?.[0]); event.target.value = '' }} aria-describedby={`${id}-hint`} />
      </label>
      <p id={`${id}-hint`} className={error ? 'field-error' : 'field-hint'} role={error ? 'alert' : undefined}>{error || hint}</p>
    </div>
  )
}
