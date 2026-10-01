import { ReactNode } from 'react'
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react'
import { useApp } from '../../state/AppState'
import { IconButton } from './Button'

type Tone = 'info' | 'success' | 'warning' | 'danger'

const TONE_ICON = { info: Info, success: CheckCircle2, warning: AlertTriangle, danger: XCircle }

export function Alert({ tone = 'info', title, children, action }: { tone?: Tone; title?: ReactNode; children?: ReactNode; action?: ReactNode }) {
  const Icon = TONE_ICON[tone]
  return (
    <div className={`alert alert-${tone}`} role={tone === 'danger' ? 'alert' : 'status'}>
      <Icon size={18} aria-hidden="true" className="alert-icon" />
      <div className="alert-copy">
        {title && <p className="alert-title">{title}</p>}
        {children && <div className="alert-body">{children}</div>}
      </div>
      {action && <div className="alert-action">{action}</div>}
    </div>
  )
}

export function EmptyState({ icon, title, children, action, compact }: { icon?: ReactNode; title: string; children?: ReactNode; action?: ReactNode; compact?: boolean }) {
  return (
    <div className={`empty-state ${compact ? 'empty-compact' : ''}`}>
      {icon && <div className="empty-icon" aria-hidden="true">{icon}</div>}
      <h3>{title}</h3>
      {children && <div className="empty-body">{children}</div>}
      {action && <div className="empty-action">{action}</div>}
    </div>
  )
}

export function Skeleton({ className, style }: { className?: string; style?: React.CSSProperties }) {
  return <span className={`skeleton ${className ?? ''}`} style={style} aria-hidden="true" />
}

export function LoadingBlock({ label = 'Loading' }: { label?: string }) {
  return (
    <div className="loading-block" role="status">
      <span className="spinner spinner-lg" aria-hidden="true" />
      <span>{label}</span>
    </div>
  )
}

export function ToastRegion() {
  const { toast, dismissToast } = useApp()
  const Icon = toast ? (toast.tone === 'error' ? XCircle : toast.tone === 'success' ? CheckCircle2 : Info) : Info
  return (
    <div className="toast-region" aria-live={toast?.tone === 'error' ? 'assertive' : 'polite'} aria-atomic="true">
      {toast && (
        <div key={toast.id} className={`toast toast-${toast.tone}`}>
          <Icon size={18} aria-hidden="true" />
          <p>{toast.message}</p>
          <IconButton label="Dismiss message" onClick={dismissToast} className="toast-close"><X size={16} /></IconButton>
        </div>
      )}
    </div>
  )
}
