import { useState } from 'react'
import { Keyboard, Search, SearchX } from 'lucide-react'
import { searchBooks } from '../../services/staffApi'
import { BookCover } from '../books/BookCover'
import { Button } from '../ui/Button'
import { Field, Input } from '../ui/Form'
import { Skeleton } from '../ui/Feedback'
import { SOURCE_LABEL } from '../../utils/format'

const MIN_TITLE = 3

/**
 * "Search by title": for a book whose ISBN found nothing (or a wrong one). ISBNdb and Google Books are searched by
 * title (+ author); staff pick the matching book and its details fill the form. The scanned ISBN is kept: a found
 * book is often another edition, so its own ISBN is only shown as a hint.
 */
export function TitleSearch({ isbn, initialTitle = '', initialAuthor = '', onPick, onManual }) {
  const [title, setTitle] = useState(initialTitle)
  const [author, setAuthor] = useState(initialAuthor)
  const [state, setState] = useState({ status: 'idle' }) // idle | loading | done | error
  const [titleError, setTitleError] = useState('')

  const search = async () => {
    const t = title.trim()
    if (t.length < MIN_TITLE) {
      setTitleError(`Type at least ${MIN_TITLE} letters of the title.`)
      document.getElementById('ts-title')?.focus()
      return
    }
    setTitleError('')
    setState({ status: 'loading' })
    try {
      const results = await searchBooks({ title: t, author: author.trim(), deep: true })
      setState({ status: 'done', results, query: t })
    } catch (error) {
      setState({ status: 'error', message: error.code === 'network' ? 'No connection. Try again.' : error.message })
    }
  }

  return (
    <div className="tsearch">
      <div className="tsearch__intro">
        <h2>Search by title</h2>
        <p className="muted">
          Type the title from the cover (and the author, to narrow it down), then pick the matching book. The ISBN <span className="mono">{isbn}</span> is kept.
        </p>
      </div>
      <form
        className="tsearch__form"
        onSubmit={(e) => {
          e.preventDefault()
          search()
        }}
        noValidate
      >
        <Field label="Title" htmlFor="ts-title" error={titleError}>
          <Input id="ts-title" size="lg" value={title} onChange={(e) => setTitle(e.target.value)} autoFocus autoComplete="off" />
        </Field>
        <Field label="Author" htmlFor="ts-author" optional>
          <Input id="ts-author" size="lg" value={author} onChange={(e) => setAuthor(e.target.value)} autoComplete="off" />
        </Field>
        <Button type="submit" variant="dark" size="lg" icon={Search} loading={state.status === 'loading'} className="tsearch__go">
          Search
        </Button>
      </form>

      {state.status === 'loading' && (
        <div className="tsearch__list" aria-busy="true" aria-label="Searching">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} h={92} r={10} />
          ))}
        </div>
      )}
      {state.status === 'error' && (
        <p className="field__error" role="alert">
          {state.message}
        </p>
      )}
      {state.status === 'done' && state.results.length === 0 && (
        <div className="tsearch__empty" role="status">
          <SearchX size={22} aria-hidden />
          <p>
            <strong>No books found for “{state.query}”.</strong> Check the spelling, try fewer words, or enter the details yourself.
          </p>
        </div>
      )}
      {state.status === 'done' && state.results.length > 0 && (
        <>
          <p className="tsearch__count muted">{state.results.length === 1 ? '1 book found. Pick it if it matches.' : `${state.results.length} books found. Pick the one that matches the book in your hand.`}</p>
          <ul className="tsearch__list" aria-label="Books found">
            {state.results.map((r, i) => (
              <li key={`${r.source}|${r.title}|${r.author}|${r.year}|${i}`}>
                <button type="button" className="tsearch__item" onClick={() => onPick(r)}>
                  <BookCover title={r.title} author={r.author} photo={r.coverUrl || null} noRemote size="md" />
                  <span className="tsearch__text">
                    <strong>{r.title}</strong>
                    <span>{r.author}</span>
                    <span className="tsearch__meta">{[r.publisher, r.year, r.format, r.pages && `${r.pages} pages`].filter(Boolean).join(' · ')}</span>
                    <span className="tsearch__meta">
                      {SOURCE_LABEL[r.source] || r.source}
                      {r.editionIsbn && r.editionIsbn !== isbn && <span className="mono"> · edition ISBN {r.editionIsbn}</span>}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      <div className="tsearch__manual">
        <Button variant="ghost" icon={Keyboard} onClick={onManual}>
          Enter details manually instead
        </Button>
      </div>
    </div>
  )
}
