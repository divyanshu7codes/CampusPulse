import { ButtonHTMLAttributes, ReactNode } from 'react'
import { Link } from '../../lib/router'

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'inverse'
export type ButtonSize = 'sm' | 'md' | 'lg'

type Common = { variant?: ButtonVariant; size?: ButtonSize; block?: boolean; icon?: ReactNode; children?: ReactNode; className?: string }

const classes = ({ variant = 'primary', size = 'md', block, className }: Common) =>
  ['btn', `btn-${variant}`, `btn-${size}`, block ? 'btn-block' : '', className ?? ''].filter(Boolean).join(' ')

type ButtonProps = Common & ButtonHTMLAttributes<HTMLButtonElement> & { loading?: boolean }

export function Button({ variant, size, block, icon, children, className, loading, disabled, type = 'button', ...rest }: ButtonProps) {
  return (
    <button type={type} className={classes({ variant, size, block, className })} disabled={disabled || loading} aria-busy={loading || undefined} {...rest}>
      {loading ? <span className="spinner" aria-hidden="true" /> : icon}
      {children && <span>{children}</span>}
    </button>
  )
}

type LinkButtonProps = Common & { to: string; onClick?: () => void; 'aria-label'?: string }

export function LinkButton({ variant, size, block, icon, children, className, to, ...rest }: LinkButtonProps) {
  return (
    <Link to={to} className={classes({ variant, size, block, className })} {...rest}>
      {icon}
      {children && <span>{children}</span>}
    </Link>
  )
}

type IconButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { label: string; children: ReactNode }

export function IconButton({ label, children, className, type = 'button', ...rest }: IconButtonProps) {
  return (
    <button type={type} className={`icon-button ${className ?? ''}`} aria-label={label} title={label} {...rest}>
      {children}
    </button>
  )
}
