import { HttpError, request } from './apiClient'

/**
 * Staff portal API (Django `staff_api`). Every call needs a signed-in Staff user.
 * Responses are mapped to the shape the staff screens already render: camelCase keys and
 * timestamps as milliseconds (what utils/format.js expects).
 */

const NETWORK_DOWN = 'Cannot reach the server. Check your connection and try again.'

const ms = (iso) => (iso ? Date.parse(iso) : null)

/** The first message in a DRF error body, however deeply nested ({field: ['…']} or {field: {0: ['…']}}). */
function firstMessage(value) {
  if (typeof value === 'string') return value
  const items = Array.isArray(value) ? value : value && typeof value === 'object' ? Object.values(value) : []
  for (const item of items) {
    const found = firstMessage(item)
    if (found) return found
  }
  return null
}

/** Gives backend errors the `code` the screens check (e.g. 'not_found', 'network') and a readable message. */
function staffError(error) {
  if (!(error instanceof HttpError)) return error
  if (error.status === 0) return Object.assign(new HttpError(0, NETWORK_DOWN, error.data), { code: 'network' })
  const data = error.data || {}
  const fieldMessage = data.detail ? null : firstMessage(data)
  const out = new HttpError(error.status, data.detail || fieldMessage || 'Something went wrong. Please try again.', data)
  out.code = data.code
  out.blocked = data.blocked || null // 'blocked': {isbn, title, author, reason} from the admin's Blocked books list
  return out
}

async function call(path, options) {
  try {
    return await request(path, options)
  } catch (error) {
    throw staffError(error)
  }
}

function mapMatch(m) {
  if (!m) return null
  return { itemId: m.item_id, title: m.title, author: m.author, isbn: m.isbn, shelfId: m.shelf_id, quantity: m.quantity, status: m.status, syncStatus: m.sync_status, shopify: Boolean(m.shopify) }
}

/** A submission row from the backend -> the item shape used by SubmissionCard / SubmissionDetail. */
function mapItem(r) {
  return {
    id: r.id,
    isbn: r.isbn,
    title: r.title,
    author: r.author,
    publisher: r.publisher,
    year: r.year ?? '',
    pages: r.pages ?? '',
    format: r.format || '',
    dimensions: r.dimensions || '',
    price: r.price ?? '', // AED, '' = not set
    source: r.source,
    subjects: r.subjects,
    genre: r.genre || '',
    subgenres: r.subgenres || [],
    language: r.language || '',
    coverUrl: r.cover_url,
    description: r.description || '',
    coverPhotoUrl: r.cover_photo_url || null, // staff photo; BookCover shows it instead of the Open Library cover
    editedFields: r.edited_fields,
    edited: (r.edited_fields || []).length > 0, // details, ISBN or photo changed from what was fetched
    missingFields: r.missing_fields,
    shelfId: r.shelf_id,
    quantity: r.quantity,
    stock: r.stock,
    status: r.status,
    syncStatus: r.sync_status,
    ready: r.ready,
    linked: r.linked ? { id: r.linked.id, shelfId: r.linked.shelf_id, status: r.linked.status, syncStatus: r.linked.sync_status, stock: r.linked.stock, quantity: r.linked.quantity } : null,
    match: mapMatch(r.match),
    submittedAt: ms(r.submitted_at),
    submittedByName: r.submitted_by_name,
    approvedAt: ms(r.approved_at),
    approvedByName: r.approved_by_name,
    rejectedAt: ms(r.rejected_at),
    rejectedBy: r.auto_rejected ? 'system' : r.rejected_by_name,
    rejectedByName: r.rejected_by_name,
    rejectReason: r.reject_reason,
    rejectNote: r.reject_note,
    waitingReadyAt: ms(r.waiting_ready_at),
    stockOutAt: ms(r.stock_out_at),
    closedAt: ms(r.closed_at),
    flags: r.flags,
    flagHold: r.flag_hold,
  }
}

/**
 * GET /api/staff/isbn/<isbn>/ -> { isbn, title, author, publisher, year, pages, subjects, genre, subgenres, language, genreSource, coverUrl, source, fallback, missing, filled }
 * `genre` / `language`: from the store's Shopify product with this ISBN (genreSource 'shopify'), else guessed from the
 * book data and matched to the store's genres ('guess'); '' when unknown. Staff confirm them.
 * Errors carry `code`: 'invalid_isbn' | 'not_found' | 'service_unavailable' | 'network' | 'blocked' (on the admin's Blocked books
 * list; `error.blocked` is {isbn, title, author, reason}).
 * `refresh`: skip the server's saved lookup and ask the book sources again ("Refresh details").
 * A 'service_unavailable' answer (a book source was slow or down) is asked once more by itself before it is shown.
 */
export async function lookupIsbn(isbn13, { refresh = false } = {}) {
  const url = `/api/staff/isbn/${encodeURIComponent(isbn13)}/${refresh ? '?refresh=1' : ''}`
  let m
  try {
    m = await call(url)
  } catch (error) {
    if (error?.code !== 'service_unavailable') throw error
    m = await call(url)
  }
  return mapLookup(m)
}

/**
 * GET /api/staff/isbn/<isbn>/late/ -> the same shape as lookupIsbn, from the server's saved lookup. Asked while
 * `pending` (a slow book source is still being waited for on the server): it then has what that source added.
 */
export async function getLateDetails(isbn13) {
  return mapLookup(await call(`/api/staff/isbn/${encodeURIComponent(isbn13)}/late/`))
}

function mapLookup(m) {
  return {
    isbn: m.isbn,
    title: m.title,
    author: m.author,
    publisher: m.publisher,
    year: m.year ?? '',
    pages: m.pages ?? '',
    format: m.format || '',
    dimensions: m.dimensions || '',
    subjects: m.subjects,
    genre: m.genre || '',
    subgenres: m.subgenres || [],
    ages: m.ages || [], // Kids age groups guessed from the book data, ticked when staff choose Kids
    language: m.language || '',
    genreSource: m.genre_source || '',
    description: m.description || '',
    coverUrl: m.cover_url,
    source: m.source,
    fallback: m.fallback,
    missing: m.missing,
    filled: m.filled || [], // fields from a Google Books title match: staff should verify them
    pending: !!m.pending, // a slow book source may still add details: see getLateDetails
  }
}

/** GET /api/staff/isbn/<isbn>/description/ -> { description, format } ('' when there is none; `format` is a guess from the text). Can take several seconds. */
export async function getDescription({ isbn, title = '', author = '' }) {
  const query = new URLSearchParams({ title, author })
  const data = await call(`/api/staff/isbn/${encodeURIComponent(isbn)}/description/?${query}`)
  return { description: data.description || '', format: data.format || '' }
}

/**
 * GET /api/staff/book-search/?title=&author=&deep= -> [{ title, author, publisher, year, pages, coverUrl, source, editionIsbn, ... }]
 * Matches for a typed title, for staff to pick from: Google Books; `deep` (Search by title) asks ISBNdb too.
 * `editionIsbn` is the found edition's ISBN, only a hint: the scanned ISBN is always kept.
 */
export async function searchBooks({ title, author = '', deep = false }) {
  const query = new URLSearchParams({ title, author, ...(deep ? { deep: '1' } : {}) })
  const res = await call(`/api/staff/book-search/?${query}`)
  return res.results.map((r) => ({
    title: r.title,
    author: r.author,
    publisher: r.publisher,
    year: r.year ?? '',
    pages: r.pages ?? '',
    description: r.description || '',
    genre: r.genre || '',
    subgenres: r.subgenres || [],
    ages: r.ages || [],
    language: r.language || '',
    format: r.format || '',
    dimensions: r.dimensions || '',
    subjects: r.subjects || [],
    coverUrl: r.cover_url || '',
    source: r.source || 'google', // the provider that listed it
    editionIsbn: r.edition_isbn || '',
  }))
}

// Shelves are loaded once and kept, so the shelf step opens instantly; every load refreshes the copy.
let shelfCache = null

/** The last loaded list of active shelves ([{ id, code, status }]), or null if not loaded yet. */
export function getCachedShelves() {
  return shelfCache
}

/** GET /api/staff/shelves/ -> active shelves, sorted by code. */
export async function loadShelves() {
  shelfCache = await call('/api/staff/shelves/')
  return shelfCache
}

/**
 * POST /api/staff/submissions/ -> { result: 'pending' | 'waiting' | 'rejected', match, ready, blocked, flags, flagHold, item, key }
 * `blocked` ({ reason }): the ISBN is on the admin's Blocked books list, so it was rejected; else null.
 * `draft` is what the Review screen sends: { isbn, title, author, publisher, year, pages, price, source, subjects, genre, subgenres, language, description, fetched, photo, shelfId, quantity }.
 * `fetched.isbn` is the ISBN first scanned/typed (a corrected ISBN counts as an edit); `photo` is a JPEG data URL.
 */
export async function submitBook(draft) {
  const res = await call('/api/staff/submissions/', {
    method: 'POST',
    body: {
      isbn: draft.isbn,
      title: draft.title,
      author: draft.author,
      publisher: draft.publisher || '',
      year: draft.year ?? '',
      pages: draft.pages ?? '',
      format: draft.format?.trim() || '',
      dimensions: draft.dimensions?.trim() || '',
      price: String(draft.price ?? '').trim(), // AED; '' = not set
      source: draft.source || 'manual',
      subjects: draft.subjects || [],
      description: draft.description?.trim() || '',
      genre: draft.genre || '',
      subgenres: draft.genre ? draft.subgenres || [] : [],
      language: draft.language || '',
      fetched: draft.fetched || null,
      cover_photo: draft.photo || '',
      cover_url: draft.coverUrl || '', // source 'title': the picked book's cover
      shelf_id: draft.shelfId,
      quantity: Number(draft.quantity),
    },
  })
  return { result: res.result, match: mapMatch(res.match), ready: res.ready, blocked: res.blocked || null, flags: res.flags, flagHold: res.flag_hold, item: mapItem(res.item), key: res.key }
}

/** GET /api/staff/home/ -> { today: { scanned, pending, approved, waiting }, recent: [item] } */
export async function getStaffHome() {
  const res = await call('/api/staff/home/')
  return { today: res.today, recent: res.recent.map(mapItem) }
}

/** GET /api/staff/submissions/?status=&limit= -> { rows, total, counts } ("Show more" asks for a bigger pageSize). */
export async function getMySubmissions({ status = 'all', pageSize = 12 } = {}) {
  const query = new URLSearchParams({ status, limit: String(pageSize) })
  const res = await call(`/api/staff/submissions/?${query}`)
  return { rows: res.results.map(mapItem), total: res.count, counts: res.counts }
}

/** GET /api/staff/submissions/<id>/ -> one of your own submissions. */
export async function getSubmission(id) {
  return mapItem(await call(`/api/staff/submissions/${encodeURIComponent(id)}/`))
}

/** DELETE /api/staff/submissions/<id>/ -> your own pending / waiting submission (scanned by mistake) is removed:
 * the admin never reviews it or sets its cover. 409 once an admin reviewed it. */
export async function deleteSubmission(id) {
  await call(`/api/staff/submissions/${encodeURIComponent(id)}/`, { method: 'DELETE' })
}

/** GET /api/staff/books/<id>/ -> a read-only approved book, which may be another staff member's. */
export async function getBook(id) {
  const b = await call(`/api/staff/books/${encodeURIComponent(id)}/`)
  return {
    id: b.id,
    isbn: b.isbn,
    title: b.title,
    author: b.author,
    publisher: b.publisher,
    year: b.year ?? '',
    pages: b.pages ?? '',
    description: b.description || '',
    coverPhotoUrl: b.cover_photo_url || null,
    shelfId: b.shelf_id,
    quantity: b.quantity,
    stock: b.stock,
    status: b.status,
  }
}

/** GET {role}/genres/ -> { genres, languages }: the store's genre tags from Shopify (built-in lists when Shopify is unavailable). */
export async function getGenres() {
  const res = await call('/api/staff/genres/')
  return { genres: res.genres, languages: res.languages }
}
