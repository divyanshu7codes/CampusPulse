import { ClaimRecord, Item } from '../api'
import { parseApiDate } from './format'
import { itemHref } from './items'

/*
 * CampusPulse has no notification endpoint. This view is derived entirely
 * on the client from GET /api/claims (plus the item list for titles), so it
 * reflects the data as of the last refresh. Read/unread state lives in
 * localStorage per user; nothing is sent to the server.
 */

export type ActivityTone = 'info' | 'success' | 'warning' | 'danger'

export type ActivityEvent = {
  id: string
  at: string
  tone: ActivityTone
  title: string
  body: string
  href: string
  itemId: number
  /** The viewer caused this event and already saw its outcome, so it never counts as unread. */
  self?: boolean
}

type Viewer = { id: number; is_admin: boolean }

export function deriveActivity(claims: ClaimRecord[], items: Item[], viewer: Viewer): ActivityEvent[] {
  const byId = new Map(items.map(item => [item.id, item]))
  const titleOf = (claim: ClaimRecord) => claim.item?.title ?? byId.get(claim.item_id)?.title ?? `Report #${claim.item_id}`
  const events: ActivityEvent[] = []

  for (const claim of claims) {
    const title = titleOf(claim)
    const href = itemHref(claim.item_id)
    const ownerId = claim.item?.owner_id ?? byId.get(claim.item_id)?.owner_id

    if (claim.claimant_id === viewer.id) {
      if (claim.verification_passed === false) {
        events.push({
          id: `claim-${claim.id}-failed`, at: claim.created_at, tone: 'danger', itemId: claim.item_id, href, self: true,
          title: `Your answer for “${title}” didn’t match`,
          body: 'The claim was closed automatically. Check the details and try again only if you are sure it is yours.',
        })
        continue
      }
      events.push({
        id: `claim-${claim.id}-submitted`, at: claim.created_at, tone: 'info', itemId: claim.item_id, href, self: true,
        title: `You claimed “${title}”`,
        body: claim.verification_passed === true
          ? 'Your private answer matched. The finder will review your claim.'
          : 'The finder will review your claim.',
      })
      if (claim.status === 'approved' && claim.reviewed_at) {
        events.push({
          id: `claim-${claim.id}-approved`, at: claim.reviewed_at, tone: 'success', itemId: claim.item_id, href,
          title: `Your claim on “${title}” was approved`,
          body: 'The finder can now see your name and email to arrange the handover.',
        })
      }
      if (claim.status === 'rejected' && claim.reviewed_at) {
        events.push({
          id: `claim-${claim.id}-rejected`, at: claim.reviewed_at, tone: 'warning', itemId: claim.item_id, href,
          title: `Your claim on “${title}” was declined`,
          body: 'The item may have been returned to someone else, or the finder could not confirm it was yours.',
        })
      }
      continue
    }

    if (ownerId === viewer.id) {
      const who = claim.claimant_name || 'Someone'
      events.push({
        id: `claim-${claim.id}-received`, at: claim.created_at, itemId: claim.item_id, href,
        tone: claim.verification_passed === false ? 'warning' : 'info',
        title: `${who} claimed “${title}”`,
        body: claim.verification_passed === false
          ? 'Their answer to your private question did not match, so the claim was closed automatically.'
          : claim.verification_passed === true
            ? 'Their answer to your private question matched. Review the claim when you are ready.'
            : 'No private question was set, so this claim needs your review.',
      })
      if (claim.reviewed_at && claim.status !== 'pending' && claim.verification_passed !== false) {
        const byYou = claim.reviewed_by_id === viewer.id
        events.push({
          id: `claim-${claim.id}-reviewed`, at: claim.reviewed_at, itemId: claim.item_id, href, self: byYou,
          tone: claim.status === 'approved' ? 'success' : 'info',
          title: `${byYou ? 'You' : 'A reviewer'} ${claim.status === 'approved' ? 'approved' : 'declined'} ${who}’s claim`,
          body: claim.status === 'approved' ? `“${title}” is now marked as returned.` : `“${title}” stays open for other claims.`,
        })
      }
    }
  }

  return events.sort((a, b) => (parseApiDate(b.at)?.getTime() ?? 0) - (parseApiDate(a.at)?.getTime() ?? 0))
}

const storageKey = (userId: number) => `campuspulse.activity-read.${userId}`

export function loadReadIds(userId: number): Set<string> {
  try {
    const raw = localStorage.getItem(storageKey(userId))
    return new Set(raw ? (JSON.parse(raw) as string[]) : [])
  } catch {
    return new Set()
  }
}

export function saveReadIds(userId: number, ids: Set<string>) {
  try {
    localStorage.setItem(storageKey(userId), JSON.stringify([...ids].slice(-500)))
  } catch {
    /* storage can be unavailable (private mode); read state then lasts for the session */
  }
}
