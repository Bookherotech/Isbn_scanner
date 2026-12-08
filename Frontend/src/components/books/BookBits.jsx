import { ArrowRight, BookOpen, Database, Equal, Keyboard, Library, Search, Sparkles, Store } from 'lucide-react'
import { cn, SOURCE_LABEL } from '../../utils/format'
import { normalizeAuthor, normalizeTitle } from '../../services/normalize'
import { ShelfTag, StatusChip } from '../ui/Status'

const SOURCE_ICON = { isbndb: Database, google: BookOpen, openlibrary: Library, manual: Keyboard, title: Search }

/**
 * Whether the Shopify store already has this book (item.storeStatus): 'on' = approving updates that product,
 * 'off' = approving creates a new product. Nothing while it is not known yet (being checked).
 */
export function ShopifyMark({ status, className }) {
  if (status === 'on')
    return (
      <span className={cn('chip chip--sm chip--live', className)} title="Already in the Shopify store: approving updates that product instead of creating a new one">
        <Store size={12} aria-hidden strokeWidth={2.3} /> On Shopify
      </span>
    )
  if (status === 'off')
    return (
      <span className={cn('chip chip--sm chip--pending', className)} title="Not in the Shopify store: approving creates a new product">
        <Sparkles size={12} aria-hidden strokeWidth={2.3} /> Not on Shopify
      </span>
    )
  return null
}

export function SourceBadge({ source, fallback, className }) {
  const Icon = SOURCE_ICON[source] || Keyboard
  return (
    <span className={cn('source', `source--${source}`, className)}>
      <Icon size={13} aria-hidden />
      {source === 'manual' ? 'Manual entry' : source === 'title' ? 'From title search' : `via ${SOURCE_LABEL[source] || source}`}
      {fallback && <span className="source__note">· Google Books unavailable</span>}
    </span>
  )
}

/**
 * Shows *why* two entries are the same book: normalized title + author match,
 * even when ISBN, publisher or author spelling differ.
 */
export function DuplicateExplainer({ mine, match, compact }) {
  const rows = [
    { label: 'Title', a: mine.title, b: match.title, na: normalizeTitle(mine.title), nb: normalizeTitle(match.title) },
    { label: 'Author', a: mine.author, b: match.author, na: normalizeAuthor(mine.author), nb: normalizeAuthor(match.author) },
  ]
  const isbnDiffers = mine.isbn && match.isbn && mine.isbn !== match.isbn
  return (
    <div className={cn('dupx', compact && 'dupx--compact')}>
      <div className="dupx__head">
        <span>This submission</span>
        <span />
        <span>Already registered</span>
      </div>
      {rows.map((r) => (
        <div className="dupx__row" key={r.label}>
          <div>
            <span className="dupx__label">{r.label}</span>
            <span className="dupx__val">{r.a}</span>
            <span className="dupx__norm mono">{r.na}</span>
          </div>
          <span className="dupx__eq" aria-label="matches">
            <Equal size={14} />
          </span>
          <div>
            <span className="dupx__label">{r.label}</span>
            <span className="dupx__val">{r.b}</span>
            <span className="dupx__norm mono">{r.nb}</span>
          </div>
        </div>
      ))}
      <div className="dupx__row dupx__row--meta">
        <div>
          <span className="dupx__label">ISBN</span>
          <span className="mono">{mine.isbn}</span>
        </div>
        <span className={cn('dupx__eq', isbnDiffers && 'is-diff')}>{isbnDiffers ? '≠' : '='}</span>
        <div>
          <span className="dupx__label">ISBN</span>
          <span className="mono">{match.isbn}</span>
        </div>
      </div>
      <p className="dupx__foot">
        Matched on <strong>normalized title + author</strong>
        {isbnDiffers ? ' — different ISBN, same book (another publisher or edition).' : '.'}
      </p>
    </div>
  )
}

export function ShelfMove({ from, to, fromLabel = 'Current', toLabel = 'Waiting', fromStatus, compact }) {
  return (
    <span className={cn('shelfmove', compact && 'shelfmove--compact')}>
      <span className="shelfmove__end">
        {!compact && <span className="shelfmove__lbl">{fromLabel}</span>}
        <ShelfTag id={from} variant={fromStatus === 'closed' ? 'muted' : 'solid'} size="sm" />
      </span>
      <ArrowRight size={14} aria-hidden className="shelfmove__arrow" />
      <span className="shelfmove__end">
        {!compact && <span className="shelfmove__lbl">{toLabel}</span>}
        <ShelfTag id={to} variant="outline" size="sm" />
      </span>
    </span>
  )
}

export function MatchLine({ match }) {
  if (!match) return null
  return (
    <span className="matchline">
      <ShelfTag id={match.shelfId} size="sm" /> qty <strong className="num">{match.quantity}</strong> <StatusChip status={match.status} syncStatus={match.syncStatus} size="sm" />
    </span>
  )
}

/** Genre, its categories and language as tags (what the book is tagged with on Shopify). Nothing when none is set. */
export function GenreTags({ item, className }) {
  const subs = item?.subgenres || []
  if (!item?.genre && !item?.language) return null
  return (
    <span className={cn('genre-tags', className)}>
      {item.genre && <span className="genre-tag genre-tag--main">{item.genre}</span>}
      {subs.map((s) => (
        <span key={s} className="genre-tag">
          {s}
        </span>
      ))}
      {item.language && <span className="genre-tag genre-tag--lang">{item.language}</span>}
    </span>
  )
}

/** A full-width "Genre" row for the detail fact lists (<dl>). */
export function GenreFact({ item }) {
  return (
    <div className="fact--wide">
      <dt>Genre</dt>
      <dd>{item?.genre || item?.language ? <GenreTags item={item} /> : <span className="muted">Not set</span>}</dd>
    </div>
  )
}
