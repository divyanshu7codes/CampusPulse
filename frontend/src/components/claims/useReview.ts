import { useCallback, useState } from 'react'
import { api } from '../../api'
import { useApp } from '../../state/AppState'

/**
 * Owner/admin review. Same call as before (PATCH /api/claims/{id}) followed by
 * a full refresh, because approval resolves the item and auto-declines other
 * pending claims on the server.
 */
export function useReview() {
  const { refresh, notify } = useApp()
  const [busyId, setBusyId] = useState<number | null>(null)
  const review = useCallback(async (id: number, status: 'approved' | 'rejected') => {
    setBusyId(id)
    try {
      await api.review(id, status)
      await refresh()
      notify(status === 'approved' ? 'Claim approved. The item is now marked as returned.' : 'Claim declined. The report stays open.', 'success')
      return true
    } catch (e: any) {
      notify(e?.message || 'Could not update the claim.', 'error')
      return false
    } finally {
      setBusyId(null)
    }
  }, [refresh, notify])
  return { review, busyId }
}
