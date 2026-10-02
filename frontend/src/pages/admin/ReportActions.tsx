import { useState } from 'react'
import { CheckCircle2, Eye, EyeOff, XCircle } from 'lucide-react'
import { adminApi, ListingReport } from '../../api'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog, useAdminAction } from './shared'

type Kind = 'hide' | 'restore' | 'resolve' | 'dismiss'

/**
 * Hide/restore the listing and resolve/dismiss the report: four separate server decisions. Hiding never closes the
 * report and closing a report never hides anything. Buttons only appear where the server would accept them.
 */
export function ReportActions({ report, onChanged }: { report: ListingReport; onChanged: () => Promise<unknown> | void }) {
  const { busy, run } = useAdminAction()
  const [confirm, setConfirm] = useState<Kind | null>(null)
  const hidden = report.item.moderation_status === 'hidden'
  const open = report.status === 'open'
  const title = report.item.title

  const copy: Record<Kind, { title: string; label: string; tone: 'primary' | 'danger'; body: string; success: string; action: () => Promise<unknown> }> = {
    hide: { title: `Hide “${title}”?`, label: 'Hide listing', tone: 'danger', success: 'Listing hidden. The report is still open until you resolve or dismiss it.',
      body: 'The listing disappears from browsing, search, maps and matching for everyone except its owner and admins. It takes no new claims. Nothing is deleted: its photo, details and existing claims are kept. This report stays open. Recorded in the audit log.',
      action: () => adminApi.moderateItem(report.item_id, 'hidden', report.id) },
    restore: { title: `Restore “${title}”?`, label: 'Restore listing', tone: 'primary', success: 'Listing restored.',
      body: 'The listing becomes visible and claimable again exactly as it was. Recorded in the audit log.',
      action: () => adminApi.moderateItem(report.item_id, 'active', report.id) },
    resolve: { title: 'Resolve this report?', label: 'Resolve report', tone: 'primary', success: 'Report resolved.',
      body: 'Marks the report as handled. It does not hide or restore the listing. Closed reports can’t be reopened. Recorded in the audit log.',
      action: () => adminApi.reviewReport(report.id, 'resolved') },
    dismiss: { title: 'Dismiss this report?', label: 'Dismiss report', tone: 'danger', success: 'Report dismissed.',
      body: 'Closes the report without action. It does not change the listing. Closed reports can’t be reopened. Recorded in the audit log.',
      action: () => adminApi.reviewReport(report.id, 'dismissed') },
  }

  const submit = async () => {
    if (!confirm) return
    const step = copy[confirm]
    if (await run(confirm, step.action, step.success, onChanged)) setConfirm(null)
  }
  const disabled = busy !== null

  return (
    <div className="admin-actions" role="group" aria-label={`Actions for report #${report.id}`}>
      {hidden
        ? <Button variant="secondary" size="sm" icon={<Eye size={15} aria-hidden="true" />} disabled={disabled} onClick={() => setConfirm('restore')}>Restore listing</Button>
        : <Button variant="danger" size="sm" icon={<EyeOff size={15} aria-hidden="true" />} disabled={disabled} onClick={() => setConfirm('hide')}>Hide listing</Button>}
      {open && <>
        <Button variant="secondary" size="sm" icon={<CheckCircle2 size={15} aria-hidden="true" />} disabled={disabled} onClick={() => setConfirm('resolve')}>Resolve report</Button>
        <Button variant="ghost" size="sm" icon={<XCircle size={15} aria-hidden="true" />} disabled={disabled} onClick={() => setConfirm('dismiss')}>Dismiss report</Button>
      </>}
      {confirm && (
        <ConfirmDialog open onClose={() => setConfirm(null)} busy={busy === confirm} tone={copy[confirm].tone}
          title={copy[confirm].title} confirmLabel={copy[confirm].label} onConfirm={submit} description={<p>{copy[confirm].body}</p>} />
      )}
    </div>
  )
}
