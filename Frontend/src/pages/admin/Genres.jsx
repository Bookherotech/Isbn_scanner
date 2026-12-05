import { useMemo, useState } from 'react'
import { Lock, Pencil, Plus, Trash2 } from 'lucide-react'
import { addGenre, deleteGenre, getGenrePage, renameGenre } from '../../services/adminApi'
import { useDebounce, useQuery } from '../../hooks/useStore'
import { useToast } from '../../hooks/useToast'
import { PageHeader } from '../../components/ui/Misc'
import { Field, Input, SearchInput } from '../../components/ui/Form'
import { Button, IconButton } from '../../components/ui/Button'
import { EmptyState, ErrorState, Skeleton } from '../../components/ui/Feedback'
import { Modal } from '../../components/ui/Overlay'
import { cn } from '../../utils/format'

const NOT_IN_STORE = 'Not on Shopify yet: the tag is created when the first book with it is approved.'

/**
 * Genres, categories and languages staff pick after scanning. The store's own ones (from Shopify) are locked; admins
 * can add more, and rename or delete those while no book uses them. A language is a choice of the Genre list too.
 */
export default function Genres() {
  const { toast } = useToast()
  const [q, setQ] = useState('')
  const dq = useDebounce(q, 150).trim().toLowerCase()
  const { data, loading, error, reload, refreshing } = useQuery(() => getGenrePage(), [])
  const [dialog, setDialog] = useState(null) // { parent?, parentName?, language? } to add | { item, parentName?, language? } to edit

  const genres = useMemo(() => {
    if (!data) return []
    if (!dq) return data.genres
    return data.genres
      .map((g) => (g.name.toLowerCase().includes(dq) ? g : { ...g, subs: g.subs.filter((s) => s.name.toLowerCase().includes(dq)) }))
      .filter((g) => g.name.toLowerCase().includes(dq) || g.subs.length)
  }, [data, dq])
  const languages = useMemo(() => (data ? data.languages.filter((l) => !dq || l.name.toLowerCase().includes(dq)) : []), [data, dq])
  const totals = data && {
    genres: data.genres.length,
    subs: data.genres.reduce((n, g) => n + g.subs.length, 0),
    added: data.genres.reduce((n, g) => n + (g.added ? 1 : 0) + g.subs.filter((s) => s.added).length, 0) + data.languages.filter((l) => l.added).length,
  }

  return (
    <div>
      <PageHeader
        title="Genres & categories"
        eyebrow="Masters"
        description="What staff choose after scanning. Genres from Shopify are locked. Ones you add show in the pickers at once and are created on Shopify, as product tags, when the first book with them is approved."
        actions={
          <Button variant="primary" icon={Plus} onClick={() => setDialog({ parent: '' })}>
            Add genre
          </Button>
        }
      />
      <div className="toolbar">
        <SearchInput value={q} onChange={setQ} placeholder="Search genre or category" />
        {totals && (
          <span className="toolbar__note">
            {totals.genres} genres · {totals.subs} categories · {totals.added} added
          </span>
        )}
        <span className="toolbar__spacer" />
        <span className="genre-legend">
          <span className="genre-tag is-store">
            <Lock size={11} aria-hidden /> From Shopify
          </span>
          <span className="genre-tag is-added">Added here</span>
        </span>
      </div>

      {error ? (
        <ErrorState error={error} onRetry={reload} />
      ) : loading ? (
        <Skeleton h={360} r={10} />
      ) : genres.length === 0 && languages.length === 0 ? (
        <EmptyState art="shelf" title="Nothing found">
          No genre or category matches “{q.trim()}”.
        </EmptyState>
      ) : (
        <div className={cn('genre-grid', refreshing && 'is-refreshing')}>
          {genres.map((g) => (
            <section key={g.key} className={cn('panel genre-card', g.added && 'is-added')} aria-label={g.name}>
              <header className="genre-card__head">
                <div className="genre-card__title">
                  <h2>{g.name}</h2>
                  {g.added ? (
                    <span className={cn('genre-tag is-added', !g.inStore && 'is-new')} title={g.inStore ? 'On Shopify' : NOT_IN_STORE}>
                      Added
                    </span>
                  ) : (
                    <span className="genre-tag is-store" title="From Shopify: can’t be changed here">
                      <Lock size={11} aria-hidden /> Shopify
                    </span>
                  )}
                </div>
                <span className="genre-card__actions">
                  {g.added && <IconButton icon={Pencil} label={`Edit genre ${g.name}`} size={15} onClick={() => setDialog({ item: g })} />}
                  <Button size="sm" variant="ghost" icon={Plus} onClick={() => setDialog({ parent: g.key, parentName: g.name })}>
                    Category
                  </Button>
                </span>
              </header>
              {g.subs.length ? (
                <div className="genre-chips">
                  {g.subs.map((s) =>
                    s.added ? (
                      <button
                        key={s.name}
                        type="button"
                        className={cn('chip-btn genre-chip genre-chip--added', !s.inStore && 'is-new')}
                        title={s.inStore ? 'Added here · on Shopify. Click to rename or delete.' : `Added here. ${NOT_IN_STORE} Click to rename or delete.`}
                        onClick={() => setDialog({ item: s, parentName: g.name })}
                      >
                        {s.name}
                        <Pencil size={11} aria-hidden />
                      </button>
                    ) : (
                      <span key={s.name} className="chip-btn genre-chip genre-chip--store" title="From Shopify: can’t be changed here">
                        {s.name}
                      </span>
                    ),
                  )}
                </div>
              ) : (
                <p className="genre-card__empty">No categories. Staff pick just the genre.</p>
              )}
            </section>
          ))}
          {(!dq || languages.length > 0 || 'languages'.includes(dq)) && (
            <section className="panel genre-card" aria-label="Languages">
              <header className="genre-card__head">
                <div className="genre-card__title">
                  <h2>Languages</h2>
                  <span className="genre-tag is-store">
                    <Lock size={11} aria-hidden /> Shopify
                  </span>
                </div>
                <span className="genre-card__actions">
                  <Button size="sm" variant="ghost" icon={Plus} onClick={() => setDialog({ language: true })}>
                    Language
                  </Button>
                </span>
              </header>
              <div className="genre-chips">
                {(dq && !'languages'.includes(dq) ? languages : data.languages).map((l) =>
                  l.added ? (
                    <button
                      key={l.name}
                      type="button"
                      className={cn('chip-btn genre-chip genre-chip--added', !l.inStore && 'is-new')}
                      title={l.inStore ? 'Added here · on Shopify. Click to rename or delete.' : `Added here. ${NOT_IN_STORE} Click to rename or delete.`}
                      onClick={() => setDialog({ item: l, language: true })}
                    >
                      {l.name}
                      <Pencil size={11} aria-hidden />
                    </button>
                  ) : (
                    <span key={l.name} className="chip-btn genre-chip genre-chip--store" title="From Shopify: can’t be changed here">
                      {l.name}
                    </span>
                  ),
                )}
              </div>
              <p className="genre-card__empty">Each language is its own choice in the staff Genre list. A book with a language gets no genre.</p>
            </section>
          )}
        </div>
      )}

      <GenreDialog
        dialog={dialog}
        onClose={() => setDialog(null)}
        onDone={(title, description) => toast({ title, description, tone: 'info' })}
      />
    </div>
  )
}

function GenreDialog({ dialog, onClose, onDone }) {
  const item = dialog?.item
  const isCategory = item ? Boolean(dialog.parentName) : Boolean(dialog?.parent)
  const what = dialog?.language ? 'language' : isCategory ? 'category' : 'genre'
  const title = item ? `Edit ${what}` : isCategory ? `Add category to ${dialog.parentName}` : `Add ${what}`
  return (
    <Modal
      open={!!dialog}
      onClose={onClose}
      size="sm"
      title={title}
      description={
        item
          ? undefined
          : `It shows in the staff and admin Genre list right away${what === 'language' ? ' as its own choice' : ''}, and is created on Shopify when the first book with it is approved.`
      }
    >
      {dialog && <GenreForm key={item?.id ?? `new-${what}-${dialog.parent}`} dialog={dialog} what={what} onClose={onClose} onDone={onDone} />}
    </Modal>
  )
}

function GenreForm({ dialog, what, onClose, onDone }) {
  const item = dialog.item
  const [name, setName] = useState(item?.name || '')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState('')
  const [confirm, setConfirm] = useState(false)
  const used = item?.books > 0
  const hasAdded = what === 'genre' && item?.subs?.some((s) => s.added)
  const locked = used ? `${item.books} book${item.books === 1 ? '' : 's'} use${item.books === 1 ? 's' : ''} this ${what}, so it can’t be renamed or deleted.` : ''

  const submit = async (e) => {
    e.preventDefault()
    setBusy('save')
    setErr('')
    try {
      const clean = name.trim().replace(/\s+/g, ' ')
      if (item) await renameGenre(item.id, clean)
      else await addGenre({ name: clean, parent: dialog.parent, language: what === 'language' })
      onDone(item ? `Renamed to “${clean}”` : `${what[0].toUpperCase()}${what.slice(1)} “${clean}” added`, item ? undefined : 'Staff can pick it now.')
      onClose()
    } catch (x) {
      setErr(x.message)
    } finally {
      setBusy('')
    }
  }

  const remove = async () => {
    setBusy('delete')
    setErr('')
    try {
      await deleteGenre(item.id)
      onDone(`“${item.name}” deleted`)
      onClose()
    } catch (x) {
      setErr(x.message)
      setConfirm(false)
    } finally {
      setBusy('')
    }
  }

  return (
    <form onSubmit={submit} className="form-stack">
      {dialog.parentName && item && <p className="field__hint">Category of {dialog.parentName}</p>}
      <Field label="Name" htmlFor="genre-name" error={err} hint={locked || (item ? undefined : 'Spelled as it should show on Shopify. No commas.')}>
        <Input
          id="genre-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={what === 'language' ? 20 : 40}
          disabled={used}
          placeholder={{ genre: 'e.g. Poetry', category: 'e.g. Fantasy', language: 'e.g. German' }[what]}
          data-autofocus
        />
      </Field>
      {item && (
        <dl className="kv kv--inline">
          <div>
            <dt>Books</dt>
            <dd className="num">{item.books ?? 0}</dd>
          </div>
          <div>
            <dt>Shopify</dt>
            <dd>{item.inStore ? 'Tag exists' : 'Not yet'}</dd>
          </div>
        </dl>
      )}
      {confirm ? (
        <div className="form-actions form-actions--split">
          <span className="field__hint">Delete “{item.name}”? This can’t be undone.</span>
          <div className="form-actions__group form-actions__group--end">
            <Button onClick={() => setConfirm(false)}>Keep</Button>
            <Button variant="danger" icon={Trash2} loading={busy === 'delete'} onClick={remove}>
              Delete
            </Button>
          </div>
        </div>
      ) : (
        <div className="form-actions form-actions--split">
          {item && (
            <div className="form-actions__group">
              <Button
                variant="danger-ghost"
                icon={Trash2}
                disabled={used || hasAdded}
                title={used ? locked : hasAdded ? 'Delete the categories added under it first.' : `Delete this ${what}`}
                onClick={() => setConfirm(true)}
              >
                Delete
              </Button>
            </div>
          )}
          <div className="form-actions__group form-actions__group--end">
            <Button onClick={onClose}>Cancel</Button>
            <Button type="submit" variant="dark" loading={busy === 'save'} disabled={used || !name.trim()}>
              {item ? 'Save' : `Add ${what}`}
            </Button>
          </div>
        </div>
      )}
      {hasAdded && !used && <p className="field__hint">To delete this genre, first delete the categories added under it.</p>}
    </form>
  )
}
