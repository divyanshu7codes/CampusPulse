/*
 * Date and number formatting. Everything is shown in the viewer's local
 * time zone. The API returns ISO timestamps; SQLite (local dev) drops the
 * offset even though the stored values are UTC, so zone-less timestamps
 * are read as UTC instead of being misread as local time.
 */

const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i

export function parseApiDate(value: string | null | undefined): Date | null {
  if (!value) return null
  const date = new Date(hasZone.test(value) ? value : `${value}Z`)
  return Number.isNaN(date.getTime()) ? null : date
}

/** Value for <input type="datetime-local"> in the viewer's local time. */
export function toLocalInputValue(date = new Date()) {
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
  return shifted.toISOString().slice(0, 16)
}

export function formatDate(value: string | null | undefined) {
  const date = parseApiDate(value)
  return date ? date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : 'Unknown date'
}

export function formatDateTime(value: string | null | undefined) {
  const date = parseApiDate(value)
  return date
    ? date.toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' })
    : 'Unknown time'
}

const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })

export function formatRelative(value: string | null | undefined, now = Date.now()) {
  const date = parseApiDate(value)
  if (!date) return ''
  const seconds = Math.round((date.getTime() - now) / 1000)
  const abs = Math.abs(seconds)
  if (abs < 45) return 'just now'
  if (abs < 3600) return relative.format(Math.round(seconds / 60), 'minute')
  if (abs < 86_400) return relative.format(Math.round(seconds / 3600), 'hour')
  if (abs < 86_400 * 7) return relative.format(Math.round(seconds / 86_400), 'day')
  return formatDate(value)
}

export function formatDistance(meters: number) {
  if (!Number.isFinite(meters)) return 'Distance unknown'
  if (meters < 1000) return `${Math.round(meters)} m away`
  return `${(meters / 1000).toFixed(meters < 10_000 ? 1 : 0)} km away`
}

export function formatHoursApart(hours: number) {
  if (!Number.isFinite(hours)) return 'Timing unknown'
  if (hours < 1) return 'Within an hour'
  if (hours < 48) return `${Math.round(hours)} h apart`
  return `${Math.round(hours / 24)} days apart`
}

export const percent = (value: number | null | undefined) => `${Math.round((value ?? 0) * 100)}%`
