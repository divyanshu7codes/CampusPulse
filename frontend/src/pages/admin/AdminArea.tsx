import '../../styles/admin.css'
import { ReactElement } from 'react'
import { matchPath } from '../../lib/router'
import NotFound from '../NotFound'
import AuditLog from './AuditLog'
import ClaimDetail from './ClaimDetail'
import Claims from './Claims'
import Dashboard from './Dashboard'
import Moderation from './Moderation'
import ReportDetail from './ReportDetail'
import UserDetail from './UserDetail'
import Users from './Users'
import { AdminGate } from './shared'
import { adminTitle } from './titles'

/*
 * The admin area: one lazily loaded chunk (code + admin.css) that ordinary members never download.
 * Pages live under /admin on the existing History-API router. Access decisions are the server's.
 */

const numeric = (value: string | undefined) => (value && /^\d+$/.test(value) ? Number(value) : null)

function page(path: string): ReactElement | null {
  if (path === '/admin') return <Dashboard />
  if (path === '/admin/users') return <Users />
  const user = numeric(matchPath('/admin/users/:id', path)?.id)
  if (user) return <UserDetail key={user} id={user} />
  if (path === '/admin/moderation') return <Moderation />
  const report = numeric(matchPath('/admin/moderation/reports/:id', path)?.id)
  if (report) return <ReportDetail key={report} id={report} />
  if (path === '/admin/claims') return <Claims />
  const claim = numeric(matchPath('/admin/claims/:id', path)?.id)
  if (claim) return <ClaimDetail key={claim} id={claim} />
  if (path === '/admin/audit') return <AuditLog />
  return null
}

export default function AdminArea({ path }: { path: string }) {
  const element = page(path)
  if (!element) return <NotFound />
  return <AdminGate title={adminTitle(path)}>{element}</AdminGate>
}
