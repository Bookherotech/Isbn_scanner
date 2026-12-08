import { useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { ArrowRight, Ban, Camera, ScanLine, CircleAlert, Keyboard, PencilLine, RefreshCw, RotateCcw, Search, SearchX, ServerCrash, Trash2 } from 'lucide-react'
import { getDescription, getGenres, getLateDetails, loadShelves, lookupIsbn, searchBooks } from '../../services/staffApi'
import { addRecentIsbn, setRecentIsbnTitle } from '../../services/recentIsbns'
import { shrinkPhoto } from '../../services/photo'
import { checkIsbn } from '../../services/isbn'
import { FORMATS, useGenres, withCurrent } from '../../services/genres'
import { useAuth } from '../../hooks/useAuth'
import { isDraftEdited, useDraft } from '../../hooks/useDraft'
import { useDebounce } from '../../hooks/useStore'
import { FlowHeader, BottomBar } from '../../components/staff/StaffBits'
import { TitleSearch } from '../../components/staff/TitleSearch'
import { BookCover } from '../../components/books/BookCover'
import { SourceBadge } from '../../components/books/BookBits'
import { Barcode } from '../../components/ui/Misc'
import { Button } from '../../components/ui/Button'
import { Field, Input, Select, Textarea } from '../../components/ui/Form'
import { GenrePicker } from '../../components/books/GenrePicker'
import { PhotoDrop } from '../../components/books/PhotoDrop'
import { Skeleton } from '../../components/ui/Feedback'
import { cn, priceError, SOURCE_LABEL } from '../../utils/format'
import { PriceBox } from '../../components/books/PriceBox'

const FIELDS = ['title', 'author', 'publisher', 'year', 'pages', 'format', 'dimensions', 'price', 'description', 'genre', 'language'] // price: typed by staff, never fetched
const QUICK_PRICES = [5, 10, 20, 30, 40] // AED, one tap instead of typing
const EMPTY = { title: '', author: '', publisher: '', year: '', pages: '', format: '', dimensions: '', price: '', description: '', genre: '', subgenres: [], language: '' }
const pickValues = (m) => ({ ...Object.fromEntries(FIELDS.map((k) => [k, m?.[k] ?? ''])), subgenres: m?.subgenres || [] })
const isEmpty = (v) => String(v ?? '').trim() === ''
const same = (a, b) => JSON.stringify(a ?? '') === JSON.stringify(b ?? '')
const MIN_SEARCH = 3 // letters of the title before Google matches are looked up
const DETAIL_KEYS = ['title', 'author', 'publisher', 'year', 'pages']
const LATE_FIELDS = ['author', 'publisher', 'year', 'pages', 'format', 'dimensions', 'description']
const LATE_EVERY_MS = 1500 // while a slow book source is still waited for on the server (meta.pending)
const LATE_FOR_MS = 25000

/**
 * Details a slow book source sent after the page opened (getLateDetails). A field takes the new value only while staff
 * have not changed it (still what was fetched, usually empty); a genre only when none is chosen yet. -> { meta, values }
 */
function mergeLate(meta, values, late) {
  const m = { ...meta, pending: late.pending, subjects: late.subjects?.length ? late.subjects : meta.subjects, ages: late.ages?.length ? late.ages : meta.ages }
  const v = { ...values }
  const took = []
  for (const k of LATE_FIELDS) {
    if (isEmpty(late[k]) || String(late[k]) === String(meta[k] ?? '') || String(values[k] ?? '') !== String(meta[k] ?? '')) continue
    v[k] = late[k]
    m[k] = late[k]
    took.push(k)
  }
  const noGenre = [values.genre, values.language, meta.genre, meta.language].every(isEmpty)
  if (noGenre && (late.genre || late.language)) {
    Object.assign(v, { genre: late.genre, subgenres: late.subgenres, language: late.language })
    Object.assign(m, { genre: late.genre, subgenres: late.subgenres, language: late.language, genreSource: late.genreSource })
  }
  m.filled = [...new Set([...(meta.filled || []), ...late.filled.filter((k) => took.includes(k))])]
  m.missing = (meta.missing || []).filter((k) => isEmpty(m[k]))
  m.coverUrl = meta.coverUrl || late.coverUrl
  return { meta: m, values: v }
}

export default function BookMetadata() {
  const { isbn } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const { draft, setDraft } = useDraft()
  const { user } = useAuth()
  const genreLists = useGenres(getGenres)
  const preset = draft?.isbn === isbn ? draft : null

  const [state, setState] = useState(() =>
    preset?.meta || preset?.manual ? { status: 'ready' } : location.state?.error ? { status: 'error', error: location.state.error } : { status: 'loading' },
  )
  const [meta, setMeta] = useState(preset?.meta ?? null)
  const [manual, setManual] = useState(preset?.manual ?? false)
  const [values, setValues] = useState(() => preset?.values || (preset?.meta ? pickValues(preset.meta) : EMPTY))
  const [showErrors, setShowErrors] = useState(false)
  const [descriptionChecked, setDescriptionChecked] = useState(preset?.descriptionChecked ?? null) // the ISBN already asked about: a box staff cleared stays empty
  const [loadingDescription, setLoadingDescription] = useState(false)
  const [titleTouched, setTitleTouched] = useState(false) // title matches are offered once staff go to the title box
  const [searching, setSearching] = useState(false) // the "Search by title" screen (the ISBN found nothing, or the wrong book)

  // Cover photo taken by staff (JPEG data URL), and the ISBN box (editable like the other fields).
  const [photo, setPhoto] = useState(preset?.photo ?? null)
  const [photoError, setPhotoError] = useState('')
  const originalIsbn = preset?.originalIsbn ?? isbn // the ISBN first scanned/typed: a different one counts as an edit
  const [isbnInput, setIsbnInput] = useState(isbn)
  const [isbnError, setIsbnError] = useState('')
  const [lookingUp, setLookingUp] = useState(false)
  const isbnCheck = checkIsbn(isbnInput)
  const newIsbn = isbnCheck.isbn13 && isbnCheck.isbn13 !== isbn ? isbnCheck.isbn13 : null

  const load = async (retry = false) => {
    setState({ status: 'loading' })
    try {
      const m = await lookupIsbn(isbn, { retry })
      setRecentIsbnTitle(user, isbn, m.title) // name the entry in the "recently entered" list, if it is there
      setMeta(m)
      setValues(pickValues(m))
      setManual(false)
      setState({ status: 'ready' })
    } catch (e) {
      setState({ status: 'error', error: { code: e.code, message: e.message, blocked: e.blocked } })
    }
  }

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch when not prefetched by the scanner
    if (state.status === 'loading') load()
    loadShelves().catch(() => {}) // warm the shelf list so the next step opens instantly
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // The description takes extra provider calls, so it arrives after the other details and only ever fills an empty box.
  useEffect(() => {
    if (state.status !== 'ready' || manual || descriptionChecked === isbn || !values.title.trim()) return undefined
    let alive = true
    // the description and a format guessed from it ("A Little Golden Book" -> Hardcover) only fill empty boxes
    const fill = ({ description: text, format }) => (v) => ({
      ...v,
      ...(isEmpty(v.description) && text ? { description: text } : {}),
      ...(isEmpty(v.format) && format ? { format } : {}),
    })
    // eslint-disable-next-line react-hooks/set-state-in-effect -- show "looking" while the request runs
    setLoadingDescription(true)
    getDescription({ isbn, title: values.title.trim(), author: values.author.trim() })
      .catch(() => ({ description: '', format: '' })) // optional: staff can type one, or leave it empty
      .then((text) => {
        // Staff may have pressed Continue meanwhile: the draft gets it too.
        setDraft((d) => (d?.isbn === isbn && d.values ? { ...d, descriptionChecked: isbn, values: fill(text)(d.values) } : d))
        if (!alive) return
        setValues(fill(text))
        setDescriptionChecked(isbn)
        setLoadingDescription(false)
      })
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per book, when its details are on screen
  }, [state.status, manual, isbn, descriptionChecked])

  // A book source too slow for the first answer is still waited for on the server (meta.pending): what it sends fills
  // the fields staff have not touched, while they check the page. After Continue, the draft gets it instead.
  const latest = useRef({ meta, values })
  latest.current = { meta, values }
  const mounted = useRef(true)
  const lateRun = useRef(0)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  useEffect(() => {
    if (state.status !== 'ready' || manual || !meta?.pending) return
    const run = ++lateRun.current // a newer lookup (Refresh details) stops this one
    const until = Date.now() + LATE_FOR_MS
    ;(async () => {
      while (Date.now() < until && lateRun.current === run) {
        await new Promise((r) => setTimeout(r, LATE_EVERY_MS))
        let late
        try {
          late = await getLateDetails(isbn)
        } catch {
          continue // a missed poll: try again
        }
        if (lateRun.current !== run) return
        if (mounted.current) {
          const next = mergeLate(latest.current.meta, latest.current.values, late)
          latest.current = next
          setMeta(next.meta)
          setValues(next.values)
        } else {
          setDraft((d) => (d?.isbn === isbn && d.meta && d.values ? { ...d, ...mergeLate(d.meta, d.values, late) } : d))
        }
        if (!late.pending) return
      }
      if (mounted.current && lateRun.current === run) setMeta((m) => (m ? { ...m, pending: false } : m)) // gave up waiting
    })()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per lookup that is still being finished
  }, [state.status, manual, isbn, meta?.pending])

  // "Refresh details": the book sources again instead of the saved lookup. Fields staff changed are kept (a genre with
  // its categories); the others take the new values. The description is looked for again when its box is empty.
  const [refreshing, setRefreshing] = useState(false)
  const [refreshError, setRefreshError] = useState('')
  const refreshDetails = async () => {
    setRefreshError('')
    setRefreshing(true)
    try {
      const m = await lookupIsbn(isbn, { refresh: true })
      const old = pickValues(meta)
      const fresh = pickValues(m)
      setValues((v) => {
        const next = Object.fromEntries(Object.keys(fresh).map((k) => [k, same(v[k], old[k]) ? fresh[k] : v[k]]))
        if (!same(v.genre, old.genre) || !same(v.subgenres, old.subgenres)) Object.assign(next, { genre: v.genre, subgenres: v.subgenres })
        return next
      })
      setMeta(m)
      setDescriptionChecked(null)
    } catch (e) {
      setRefreshError(e.code === 'network' ? 'No connection. Try again.' : 'Couldn’t refresh the details. Try again in a moment.')
    } finally {
      setRefreshing(false)
    }
  }

  const goManual = () => {
    setSearching(false)
    setManual(true)
    setMeta(null)
    setValues((v) => ({ ...EMPTY, price: v.price })) // a typed price is kept
    setState({ status: 'ready' })
  }

  // A book picked in "Search by title" becomes the fetched details (source 'title'), like an ISBN lookup: staff changes
  // show as Edited, and the admin sees "From title search". The scanned ISBN is kept.
  const pickFromSearch = (r) => {
    const m = {
      isbn,
      title: r.title,
      author: r.author,
      publisher: r.publisher,
      year: r.year,
      pages: r.pages,
      format: r.format,
      dimensions: r.dimensions,
      subjects: r.subjects,
      genre: r.genre,
      subgenres: r.subgenres,
      ages: r.ages,
      language: r.language,
      genreSource: r.genre || r.language ? 'guess' : '',
      description: r.description,
      coverUrl: r.coverUrl,
      source: 'title',
      foundVia: r.source, // the provider that listed it
      editionIsbn: r.editionIsbn,
      noCover: true, // the cover is the picked book's, not one looked up by the scanned ISBN
      missing: DETAIL_KEYS.filter((k) => isEmpty(r[k])),
      filled: [],
      pending: false,
    }
    setRecentIsbnTitle(user, isbn, m.title)
    setMeta(m)
    setValues((v) => ({ ...pickValues(m), price: v.price })) // a typed price is kept
    setManual(false)
    setDescriptionChecked(r.description ? isbn : null) // no description: the usual search by title runs for one
    setSearching(false)
    setState({ status: 'ready' })
  }

  const set = (k) => (e) => setValues((v) => ({ ...v, [k]: e.target.value }))
  const errors = {
    title: !values.title.trim() && 'Title is required',
    author: !values.author.trim() && 'Author is required',
    year: values.year && !/^\d{4}$/.test(String(values.year)) && 'Use a 4-digit year',
    pages: values.pages && !/^\d+$/.test(String(values.pages)) && 'Numbers only',
    price: priceError(values.price),
  }
  const invalid = Object.values(errors).some(Boolean)
  const missing = meta?.missing || []
  const filled = meta?.filled || [] // from a Google Books title match, which may be another edition
  const edited = (k) => meta && String(meta[k] ?? '') !== String(values[k] ?? '') && String(meta[k] ?? '') !== ''
  const fieldTag = (k) => (edited(k) ? <EditedTag /> : filled.includes(k) ? <VerifyTag /> : null)
  // Shown next to the source badge (and on Review / Submissions): details, ISBN or photo changed.
  const bookEdited = isDraftEdited({ manual, meta, values, photo, isbn, originalIsbn })

  const draftFor = (targetIsbn, extra) => ({ isbn: targetIsbn, originalIsbn, meta, manual, values, photo, descriptionChecked, ...extra })

  const choosePhoto = (e) => {
    const file = e.target.files?.[0]
    e.target.value = '' // the same file can be picked again
    if (file) takePhoto(file)
  }
  const takePhoto = async (file) => {
    setPhotoError('')
    try {
      setPhoto(await shrinkPhoto(file))
    } catch (error) {
      setPhotoError(error.message)
    }
  }

  /** Fetch the details for a corrected ISBN; the page then shows that book (its address changes too). */
  const lookUpNewIsbn = async () => {
    if (!newIsbn) return
    setIsbnError('')
    setLookingUp(true)
    addRecentIsbn(user, newIsbn)
    try {
      const m = await lookupIsbn(newIsbn)
      setRecentIsbnTitle(user, newIsbn, m.title)
      setDraft(draftFor(newIsbn, { meta: m, manual: false, values: { ...pickValues(m), price: values.price } })) // a typed price is kept
      navigate(`/staff/book/${newIsbn}`, { replace: true })
    } catch (error) {
      setLookingUp(false)
      setIsbnError(
        error.code === 'not_found'
          ? manual
            ? 'No record for this ISBN. You can keep it and enter the details yourself.'
            : 'No record for this ISBN. Check the number on the book.'
          : error.message,
      )
    }
  }

  // Google Books matches by title: offered when the ISBN was not found (manual entry) or came back with
  // fields missing. Staff pick the matching book; it fills the empty fields. The scanned ISBN is never changed.
  const [suggestions, setSuggestions] = useState([])
  const [pickedTitle, setPickedTitle] = useState(null) // no new search until the title changes after a pick
  const [dismissed, setDismissed] = useState(null)
  // Only while something is still empty: coming back to a filled-in page must not open the list again.
  const fillable = ['author', 'publisher', 'year', 'pages'].some((k) => isEmpty(values[k]))
  const canSuggest = state.status === 'ready' && (manual || (missing.length > 0 && titleTouched)) && fillable
  const query = canSuggest && values.title.trim().length >= MIN_SEARCH && values.title !== pickedTitle ? values.title.trim() : ''
  const searched = useDebounce(query, 500)

  useEffect(() => {
    let alive = true
    if (!searched) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clear old matches when there is nothing to search
      setSuggestions([])
      return undefined
    }
    searchBooks({ title: searched, author: values.author.trim() })
      .then((found) => alive && setSuggestions(found))
      .catch(() => alive && setSuggestions([])) // no matches shown; staff simply keep typing
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- search again only when the title changes
  }, [searched])

  const showSuggestions = suggestions.length > 0 && query !== '' && searched === query && dismissed !== query

  const pickSuggestion = (s) => {
    const next = { ...values }
    if (manual || isEmpty(next.title)) next.title = s.title // a typed (maybe partial) title becomes the full one
    if (isEmpty(next.genre) && isEmpty(next.language)) {
      // genre or language: one choice in the Genre list
      if (!isEmpty(s.language)) next.language = s.language
      else if (!isEmpty(s.genre)) {
        next.genre = s.genre
        next.subgenres = s.subgenres || []
      }
    }
    for (const k of ['author', 'publisher', 'year', 'pages', 'description']) {
      if (isEmpty(next[k]) && !isEmpty(s[k])) next[k] = String(s[k]) // only empty fields: found values are never overwritten
    }
    setValues(next)
    setPickedTitle(next.title)
    setSuggestions([])
  }

  const proceed = () => {
    setShowErrors(true)
    if (!isbnCheck.isbn13) {
      setIsbnError('Enter a valid ISBN-10 or ISBN-13.')
      return
    }
    if (newIsbn && !manual) {
      setIsbnError('Look up the new ISBN first, so the details match the number.')
      return
    }
    if (invalid) {
      const first = ['title', 'author', 'price'].find((k) => errors[k])
      if (first) document.getElementById(`m-${first}`)?.focus() // e.g. no author found: straight to it
      return
    }
    const finalIsbn = isbnCheck.isbn13 // manual entry may keep a corrected ISBN without a lookup
    setDraft((d) => ({
      ...(d?.isbn === isbn ? d : {}),
      ...draftFor(finalIsbn),
      values: { ...values, title: values.title.trim(), author: values.author.trim() },
      source: manual ? 'manual' : meta.source,
    }))
    navigate('/staff/shelf')
  }

  return (
    <div className="flow">
      <FlowHeader title="Book details" step={1} onBack={() => (searching ? setSearching(false) : navigate('/staff/scan'))} />
      <div className="flow__body">
        {searching && (
          <TitleSearch
            isbn={isbn}
            initialTitle={manual || meta?.source === 'title' ? values.title : ''} // a wrongly found book's title is no help
            initialAuthor={manual || meta?.source === 'title' ? values.author : ''}
            onPick={pickFromSearch}
            onManual={goManual}
          />
        )}
        {!searching && state.status === 'loading' && (
          <div className="meta-skel" aria-busy="true" aria-label="Loading book information">
            <div className="meta-hero">
              <Skeleton w={96} h={144} r={4} />
              <div style={{ display: 'grid', gap: 8, alignContent: 'start', flex: 1 }}>
                <Skeleton w="45%" h={20} r={10} />
                <Skeleton w="80%" h={18} />
                <Skeleton w="55%" h={12} />
                <Skeleton w="100%" h={34} r={4} />
              </div>
            </div>
            {[0, 1, 2, 3].map((i) => (
              <div key={i} style={{ display: 'grid', gap: 6 }}>
                <Skeleton w={70} h={10} />
                <Skeleton h={44} r={8} />
              </div>
            ))}
            <p className="meta-skel__note">Looking up ISBNdb, Open Library and Google Books…</p>
          </div>
        )}

        {!searching && state.status === 'error' && state.error.code === 'blocked' && (
          <div className="flow-error" role="alert">
            <span className="flow-error__icon">
              <Ban size={26} />
            </span>
            <h2>Book not accepted</h2>
            <p className="mono flow-error__isbn">{isbn}</p>
            {state.error.blocked?.title && (
              <p>
                <strong>{state.error.blocked.title}</strong>
                {state.error.blocked.author && ` · ${state.error.blocked.author}`}
              </p>
            )}
            <p>{state.error.message}</p>
            {state.error.blocked?.reason && <p className="flow-error__reason">Reason: {state.error.blocked.reason}</p>}
            <p className="muted">Keep this book aside. Don’t put it on a shelf.</p>
            <div className="flow-error__actions">
              <Button variant="dark" size="lg" icon={ScanLine} onClick={() => navigate('/staff/scan')}>
                Scan next book
              </Button>
            </div>
          </div>
        )}

        {!searching && state.status === 'error' && state.error.code !== 'blocked' && (
          <div className="flow-error" role="alert">
            <span className="flow-error__icon">{state.error.code === 'not_found' ? <SearchX size={26} /> : <ServerCrash size={26} />}</span>
            <h2>{state.error.code === 'not_found' ? 'ISBN not found' : 'Metadata service unavailable'}</h2>
            <p className="mono flow-error__isbn">{isbn}</p>
            <p>{state.error.message}</p>
            <p className="muted">
              {state.error.code === 'not_found'
                ? 'Check the number on the book, search for it by title, or enter the details yourself — the admin will review them.'
                : 'This is usually temporary. Retry, or enter the details yourself.'}
            </p>
            <div className="flow-error__actions">
              <Button variant={state.error.code === 'not_found' ? 'dark' : 'secondary'} size="lg" icon={Search} onClick={() => setSearching(true)}>
                Search by title
              </Button>
              {state.error.code !== 'not_found' && (
                <Button variant="dark" size="lg" icon={RotateCcw} onClick={() => load(true)}>
                  Retry
                </Button>
              )}
              <Button size="lg" icon={Keyboard} onClick={goManual}>
                Enter details manually
              </Button>
            </div>
          </div>
        )}

        {!searching && state.status === 'ready' && (
          <div className="meta">
            <div className="meta-hero">
              <PhotoDrop className="meta-hero__cover" onFile={takePhoto}>
                <BookCover title={values.title || 'Untitled'} author={values.author} isbn={meta?.noCover ? null : isbn} photo={photo || (meta?.source === 'title' ? meta.coverUrl || null : null)} size="lg" />
                <Button as="label" size="sm" icon={Camera} className="meta-hero__photo-btn">
                  {photo || !manual ? 'Change photo' : 'Add photo'}
                  <input type="file" accept="image/*" onChange={choosePhoto} hidden />
                </Button>
                {photo && (
                  <Button variant="ghost" size="sm" icon={Trash2} onClick={() => setPhoto(null)}>
                    Remove photo
                  </Button>
                )}
                <span className="photo-drop__hint">or drag an image here</span>
                {photoError && (
                  <p className="field__error" role="alert">
                    {photoError}
                  </p>
                )}
              </PhotoDrop>
              <div className="meta-hero__info">
                {manual ? (
                  <SourceBadge source="manual" />
                ) : (
                  <span className="meta-hero__badges">
                    <SourceBadge source={meta.source} fallback={meta.fallback} />
                    {bookEdited && <EditedTag />}
                  </span>
                )}
                <p className="meta-hero__found">
                  {manual ? 'Entered manually' : meta.source === 'title' ? `Picked by title from ${SOURCE_LABEL[meta.foundVia] || 'a book source'}` : `Metadata found via ${SOURCE_LABEL[meta.source] || 'Open Library'}`}
                </p>
                {!manual && meta.pending && (
                  <p className="meta-hero__late" role="status">
                    <RefreshCw size={12} className="spin" aria-hidden /> Still looking for more details…
                  </p>
                )}
                {manual || meta.source === 'title' ? (
                  <div className="meta-hero__refresh">
                    <Button variant="ghost" size="sm" icon={Search} onClick={() => setSearching(true)}>
                      {manual ? 'Search by title' : 'Search again'}
                    </Button>
                  </div>
                ) : (
                  <div className="meta-hero__refresh">
                    <Button variant="ghost" size="sm" icon={RefreshCw} loading={refreshing} onClick={refreshDetails}>
                      Refresh details
                    </Button>
                    <Button variant="ghost" size="sm" icon={Search} onClick={() => setSearching(true)}>
                      Wrong book? Search by title
                    </Button>
                    {refreshError && (
                      <span className="field__error" role="alert">
                        {refreshError}
                      </span>
                    )}
                  </div>
                )}
                <div className="meta-hero__code">
                  <Barcode value={isbn} height={26} />
                </div>
                {meta?.subjects?.length > 0 && (
                  <ul className="subjects" aria-label="Subjects from metadata">
                    {meta.subjects.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ul>
                )}
              </div>
            </div>

            {!manual && meta.source === 'title' && (
              <div className="callout callout--warn" role="note">
                <CircleAlert size={17} aria-hidden />
                <p>
                  <strong>Picked by title: it may be another edition.</strong> Check the pages, format, year and cover against the book in your hand. The scanned ISBN {isbn} is kept
                  {meta.editionIsbn && meta.editionIsbn !== isbn ? ` (the found edition's ISBN is ${meta.editionIsbn})` : ''}.
                </p>
              </div>
            )}
            {!manual && filled.length > 0 && (
              <div className="callout callout--warn" role="note">
                <CircleAlert size={17} aria-hidden />
                <p>
                  <strong>Please verify {filled.join(', ')}.</strong> These came from a Google Books title match and may be from a different edition. Check them against the book.
                </p>
              </div>
            )}
            {(missing.length > 0 || manual) && (
              <div className="callout callout--warn">
                <CircleAlert size={17} aria-hidden />
                <p>{manual ? 'Enter the book details from the cover. Title and author are required.' : meta.pending ? 'Some details are still being looked for: empty fields fill in by themselves. You can type them meanwhile.' : 'Some information couldn’t be found. Please complete the fields manually.'}</p>
              </div>
            )}
            {!manual && missing.length === 0 && meta.source !== 'title' && (
              <div className="callout callout--note">
                <PencilLine size={16} aria-hidden />
                <p>Fetched details can be wrong. Check them against the book and correct any that are wrong.</p>
              </div>
            )}

            <form
              className="meta-form"
              onSubmit={(e) => {
                e.preventDefault()
                proceed()
              }}
              noValidate
            >
              {/* First and always editable: the books' sources have no price, staff type it. It becomes the Shopify price. */}
              <PriceBox id="m-price" className="meta-form__wide" value={values.price} onChange={set('price')} quick={QUICK_PRICES} onPick={(price) => setValues((v) => ({ ...v, price }))} error={showErrors && errors.price} hint="The price the book sells for on the store." />
              <Field label="Title" htmlFor="m-title" error={showErrors && errors.title} badge={edited('title') && <EditedTag />}>
                <Input
                  id="m-title"
                  size="lg"
                  value={values.title}
                  onChange={set('title')}
                  onFocus={() => setTitleTouched(true)}
                  onKeyDown={(e) => e.key === 'Escape' && setDismissed(query)}
                  className={cn(missing.includes('title') && !values.title && 'is-missing')}
                  aria-controls={showSuggestions ? 'm-title-matches' : undefined}
                />
                {showSuggestions && (
                  <div className="shelf-pop" id="m-title-matches">
                    <ul className="cmd__list" aria-label="Matching books from Google Books">
                      {suggestions.map((s, i) => (
                        <li key={`${s.title}|${s.author}|${s.publisher}|${s.year}|${i}`}>
                          <button type="button" className="cmd__item" onClick={() => pickSuggestion(s)}>
                            <BookCover title={s.title} author={s.author} size="xs" />
                            <span className="cmd__text">
                              <strong>{s.title}</strong>
                              <span>{[s.author, s.publisher, s.year].filter(Boolean).join(' · ')}</span>
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </Field>
              <Field label="Author" htmlFor="m-author" error={showErrors && errors.author} badge={fieldTag('author')}>
                <Input id="m-author" size="lg" value={values.author} onChange={set('author')} className={cn(missing.includes('author') && !values.author && 'is-missing')} />
              </Field>
              <Field label="Publisher" htmlFor="m-pub" optional badge={fieldTag('publisher')}>
                <Input id="m-pub" value={values.publisher} onChange={set('publisher')} className={cn(missing.includes('publisher') && !values.publisher && 'is-missing')} placeholder={missing.includes('publisher') ? 'Not found — add if printed on the book' : ''} />
              </Field>
              <div className="meta-form__row">
                <Field label="Year" htmlFor="m-year" optional error={showErrors && errors.year} badge={fieldTag('year')}>
                  <Input id="m-year" inputMode="numeric" value={values.year} onChange={set('year')} className={cn(missing.includes('year') && !values.year && 'is-missing')} />
                </Field>
                <Field label="Pages" htmlFor="m-pages" optional error={showErrors && errors.pages} badge={fieldTag('pages')}>
                  <Input id="m-pages" inputMode="numeric" value={values.pages} onChange={set('pages')} className={cn(missing.includes('pages') && !values.pages && 'is-missing')} />
                </Field>
              </div>
              {/* Desktop: ISBN | Format + Dimensions, under Publisher | Year + Pages */}
              <Field label="ISBN" htmlFor="m-isbn" error={isbnError} badge={isbnCheck.isbn13 && isbnCheck.isbn13 !== originalIsbn && !manual && <EditedTag />}>
                <div className="meta-isbn">
                  <Input
                    id="m-isbn"
                    mono
                    inputMode="numeric"
                    maxLength={17}
                    value={isbnInput}
                    onChange={(e) => {
                      setIsbnInput(e.target.value)
                      setIsbnError('')
                    }}
                    aria-invalid={isbnCheck.state === 'invalid'}
                  />
                  {newIsbn && (
                    <Button variant="dark" size="lg" icon={Search} onClick={lookUpNewIsbn} loading={lookingUp}>
                      Look up
                    </Button>
                  )}
                </div>
                {!isbnError && isbnInput !== isbn && <p className="field__hint">{isbnCheck.message}</p>}
              </Field>
              <div className="meta-form__row">
                {/* Always editable, like genre and language: often guessed, so staff check it against the book. */}
                <Field label="Format" htmlFor="m-format" optional badge={fieldTag('format')}>
                  <Select id="m-format" value={values.format ?? ''} onChange={set('format')}>
                    <option value="">Not set</option>
                    {withCurrent(FORMATS, values.format).map((f) => (
                      <option key={f} value={f}>
                        {f}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Dimensions" htmlFor="m-dimensions" optional hint="mm: width x height x thickness" badge={fieldTag('dimensions')}>
                  <Input id="m-dimensions" value={values.dimensions ?? ''} onChange={set('dimensions')} placeholder="126 x 176 x 21" />
                </Field>
              </div>
              {/* Always editable: taken from the store's Shopify product, or guessed from the book data; staff confirm it. */}
              <GenrePicker
                lists={genreLists}
                idPrefix="m"
                className="meta-form__wide"
                value={values}
                onChange={(patch) => {
                  // Kids chosen by hand: tick the age groups guessed from the book data (staff can untick them)
                  const ages = patch.genre && patch.genre.toLowerCase() === 'kids' ? meta?.ages || [] : null
                  setValues((v) => ({ ...v, ...patch, ...(ages?.length ? { subgenres: ages } : {}) }))
                }}
                badge={(meta?.language || meta?.genre) && (values.language || values.genre) === (meta.language || meta.genre) && <GenreTag source={meta.genreSource} />}
              />
              <Field label="Description" htmlFor="m-description" optional className="meta-form__wide" hint={loadingDescription ? 'Looking for a description…' : undefined}>
                <Textarea
                  id="m-description"
                  rows={5}
                  maxLength={5000}
                  value={values.description ?? ''}
                  onChange={set('description')}
                  placeholder={loadingDescription ? '' : 'What is this book about?'}
                />
              </Field>
              <button type="submit" hidden />
            </form>
          </div>
        )}
      </div>
      {!searching && state.status === 'ready' && (
        <BottomBar>
          <Button variant="primary" size="xl" block iconRight={ArrowRight} onClick={proceed}>
            Continue
          </Button>
        </BottomBar>
      )}
    </div>
  )
}

function EditedTag() {
  return <span className="edited-tag">Edited</span>
}

function VerifyTag() {
  return <span className="edited-tag edited-tag--verify">Verify</span>
}

/** Genre already set on the store's Shopify product, or a guess from the book data to check. */
function GenreTag({ source }) {
  return source === 'shopify' ? <span className="edited-tag">From Shopify</span> : <VerifyTag />
}
