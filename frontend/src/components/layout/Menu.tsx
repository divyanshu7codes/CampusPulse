import { ReactNode, useEffect, useId, useRef, useState } from 'react'

/** Small disclosure menu: toggles on click, closes on Escape, outside click or selection. */
export function Menu({ trigger, label, children, align = 'end', triggerClassName }: {
  trigger: ReactNode
  label: string
  children: (close: () => void) => ReactNode
  align?: 'start' | 'end'
  triggerClassName?: string
}) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const id = useId()

  useEffect(() => {
    if (!open) return
    const onPointer = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false) }
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') { setOpen(false); button.current?.focus() } }
    document.addEventListener('pointerdown', onPointer)
    document.addEventListener('keydown', onKey)
    root.current?.querySelector<HTMLElement>('.menu-panel a, .menu-panel button')?.focus()
    return () => { document.removeEventListener('pointerdown', onPointer); document.removeEventListener('keydown', onKey) }
  }, [open])

  return (
    <div className="menu" ref={root}>
      <button ref={button} type="button" className={triggerClassName} aria-label={label} aria-expanded={open} aria-controls={id} onClick={() => setOpen(v => !v)}>
        {trigger}
      </button>
      {open && <div id={id} className={`menu-panel menu-${align}`}>{children(() => setOpen(false))}</div>}
    </div>
  )
}
