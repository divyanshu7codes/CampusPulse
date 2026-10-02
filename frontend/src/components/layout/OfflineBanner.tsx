import { useEffect, useState } from 'react'
import { CheckCircle2, WifiOff } from 'lucide-react'

const BACK_ONLINE_MS = 4000

/**
 * Informational connection status from the browser's online/offline events. "Back online" only means the
 * device has a connection again; it says nothing about the server. Nothing is stored.
 */
export function OfflineBanner() {
  const [state, setState] = useState<'online' | 'offline' | 'back'>(() => (navigator.onLine ? 'online' : 'offline'))

  useEffect(() => {
    let timer: number | undefined
    const offline = () => { window.clearTimeout(timer); setState('offline') }
    const online = () => {
      window.clearTimeout(timer)
      setState(current => (current === 'offline' ? 'back' : current))
      timer = window.setTimeout(() => setState('online'), BACK_ONLINE_MS)
    }
    window.addEventListener('offline', offline)
    window.addEventListener('online', online)
    return () => { window.clearTimeout(timer); window.removeEventListener('offline', offline); window.removeEventListener('online', online) }
  }, [])

  // The live region is always present (so changes are announced); it is only visible with a message.
  return (
    <div className={`offline-banner ${state === 'online' ? '' : `is-visible offline-banner-${state}`}`} role="status" aria-live="polite">
      {state === 'offline' && <><WifiOff size={16} aria-hidden="true" /><span>You’re offline. Some actions may not work.</span></>}
      {state === 'back' && <><CheckCircle2 size={16} aria-hidden="true" /><span>Back online.</span></>}
    </div>
  )
}
