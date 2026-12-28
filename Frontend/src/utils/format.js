const MIN = 60_000
const HOUR = 60 * MIN
const DAY = 24 * HOUR

export const cn = (...parts) => parts.filter(Boolean).join(' ')

export const clockNow = () => Date.now()

/** Shelf codes grouped by their letters, then by number: 1RA 2RA ... 20RA, then 1RB 2RB ... 20RB, and so on. Codes in another
 * format (A-03) come after those, in natural order. Sorts shelf codes or {code} / {id} objects. */
const SHELF_CODE = /^(\d+)\s*([A-Z]+)$/i
export function compareShelves(a, b) {
  const x = String(a?.code ?? a?.id ?? a).trim()
  const y = String(b?.code ?? b?.id ?? b).trim()
  const mx = SHELF_CODE.exec(x)
  const my = SHELF_CODE.exec(y)
  if (mx && my) return mx[2].toUpperCase().localeCompare(my[2].toUpperCase()) || Number(mx[1]) - Number(my[1])
  if (mx || my) return mx ? -1 : 1
  return x.localeCompare(y, undefined, { numeric: true, sensitivity: 'base' })
}

export function timeAgo(t, now = clockNow()) {
  if (!t) return '—'
  const d = Math.max(0, now - t)
  if (d < 45_000) return 'just now'
  if (d < HOUR) return `${Math.round(d / MIN)} min ago`
  if (d < DAY) return `${Math.floor(d / HOUR)} h ago`
  if (d < 2 * DAY) return 'yesterday'
  if (d < 7 * DAY) return `${Math.floor(d / DAY)} days ago`
  return formatDate(t)
}

export function formatTime(t) {
  if (!t) return '—'
  return new Date(t).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
}

export function formatDate(t, opts = {}) {
  if (!t) return '—'
  return new Date(t).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', ...opts })
}

export function formatDateTime(t, now = clockNow()) {
  if (!t) return '—'
  const sameDay = new Date(t).toDateString() === new Date(now).toDateString()
  const yesterday = new Date(t).toDateString() === new Date(now - DAY).toDateString()
  if (sameDay) return `Today, ${formatTime(t)}`
  if (yesterday) return `Yesterday, ${formatTime(t)}`
  return `${formatDate(t)}, ${formatTime(t)}`
}

/** A fixed date and time for exported files, which are opened on other days: '2 Dec 2026, 21:26' (never "Today"). */
export function formatFullDateTime(t) {
  if (!t) return '—'
  return `${formatDate(t, { year: 'numeric' })}, ${formatTime(t)}`
}

export function weekday(t) {
  return new Date(t).toLocaleDateString('en-GB', { weekday: 'short' })
}

export function longDate(t) {
  return new Date(t).toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' })
}

export function greeting(t = clockNow()) {
  const h = new Date(t).getHours()
  if (h < 12) return 'Good morning'
  if (h < 17) return 'Good afternoon'
  return 'Good evening'
}

export const fmtNum = (n) => (n == null ? '—' : Number(n).toLocaleString('en-US'))

/** A book's AED price: '45' / 45 -> 'AED 45.00'; '' / null -> ''. */
export const formatPrice = (v) => (v === '' || v == null || Number.isNaN(Number(v)) ? '' : `AED ${Number(v).toFixed(2)}`)
/** The price box rule (same as the server): required, up to 6 digits and 2 decimals, more than 0. -> the message, or ''. */
export function priceError(value) {
  const text = String(value ?? '').trim()
  if (!text) return 'Enter the price in AED'
  if (!/^\d{1,6}(\.\d{1,2})?$/.test(text)) return 'Enter a price like 45 or 45.50'
  if (Number(text) <= 0) return 'The price must be more than 0'
  return ''
}

export function initials(name = '') {
  return name
    .split(' ')
    .map((p) => p[0])
    .slice(0, 2)
    .join('')
    .toUpperCase()
}

export const firstName = (name = '') => name.split(' ')[0]

export function plural(n, one, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`
}

export const SOURCE_LABEL = { isbndb: 'ISBNdb', google: 'Google Books', openlibrary: 'Open Library', manual: 'Manual entry', title: 'Title search' }
