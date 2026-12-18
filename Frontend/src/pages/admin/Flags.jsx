import { useLayoutEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Check, Flag, Pencil, Plus, ShieldCheck, Tag, Trash2, X } from 'lucide-react'
import { approveAllFlagged, deleteFlagCategory, getFlagCategories, getFlaggedItems, rejectAllFlagged, reviewFlag, saveFlagCategory, setFlagCategoryEnabled } from '../../services/adminApi'
import { useQuery, useTicker } from '../../hooks/useStore'
import { useToast } from '../../hooks/useToast'
import { DataTable } from '../../components/ui/Data'
import { PageHeader } from '../../components/ui/Misc'
import { Checkbox, Field, Input, Segmented, Select, Textarea } from '../../components/ui/Form'
import { Button } from '../../components/ui/Button'
import { EmptyState, ErrorState, Skeleton } from '../../components/ui/Feedback'
import { Modal } from '../../components/ui/Overlay'
import { FlagChips, ShelfTag, StatusChip } from '../../components/ui/Status'
import { BookCell } from '../../components/books/BookCover'
import { Person } from '../../components/inventory/Filters'
import { cn, timeAgo } from '../../utils/format'
import { ApproveAllDialog, RejectAllDialog } from './BulkReviewDialogs'

export default function Flags() {
  // The tab and category live in the address, so Back from a book's review page returns to the same view.
  const [params, setParams] = useSearchParams()
  const tab = ['review', 'reviewed', 'categories'].includes(params.get('tab')) ? params.get('tab') : 'review'
  const category = params.get('category') || ''
  const setView = (next) => {
    const view = { tab, category, ...next }
    setParams({ ...(view.tab !== 'review' && { tab: view.tab }), ...(view.category && { category: view.category }) }, { replace: true })
  }
  const setTab = (t) => setView({ tab: t })
  const setCategory = (c) => setView({ category: c })
  const cats = useQuery(() => getFlagCategories(), [])
  const items = useQuery(() => getFlaggedItems({ tab: tab === 'categories' ? 'all' : tab, category }), [tab, category])
  const counts = items.data?.counts
  const [bulk, setBulk] = useState(null) // 'approve' | 'reject' | 'selected': the open dialog
  const [picked, setPicked] = useState(() => new Set()) // ticked books (ids)
  const held = counts?.review ?? 0
  const ready = tab === 'review' ? (items.data?.rows ?? []).filter(canApprove) : [] // pending, off the Covers page: what Approve can do now
  const pickedReady = ready.filter((r) => picked.has(r.id))
  const switchTab = (t) => {
    setTab(t)
    setPicked(new Set())
  }
  const heldBooks = `${held} ${held === 1 ? 'book' : 'books'}`

  return (
    <div>
      <PageHeader
        title="Content flags"
        eyebrow="Inventory"
        description="Admin-defined categories matched against each book’s subjects and title. “Hold for review” sends matching books here before approval; “Label only” just tags them. A flag never rejects a book — the admin decides."
        actions={
          tab === 'review' &&
          held > 0 && (
            <>
              <Button variant="danger-ghost" icon={X} onClick={() => setBulk('reject')}>
                Reject all
              </Button>
              {ready.length > 0 && (
                <Button variant="primary" icon={Check} onClick={() => setBulk('approve')}>
                  Approve all
                </Button>
              )}
            </>
          )
        }
      />
      {pickedReady.length > 0 && (
        <div className="bulkbar" role="toolbar" aria-label="Selected books" style={{ marginBottom: 12 }}>
          <strong>{pickedReady.length} selected</strong>
          <Button size="sm" variant="primary" icon={Check} onClick={() => setBulk('selected')}>
            Approve selected ({pickedReady.length})
          </Button>
          <Button size="sm" variant="ghost" icon={X} onClick={() => setPicked(new Set())}>
            Clear
          </Button>
        </div>
      )}
      <div className="toolbar">
        <Segmented
          label="Flags view"
          value={tab}
          onChange={switchTab}
          options={[
            { value: 'review', label: 'Needs review', count: counts?.review },
            { value: 'reviewed', label: 'Reviewed & labelled', count: counts?.reviewed },
            { value: 'categories', label: 'Categories', count: cats.data?.length },
          ]}
        />
        {tab !== 'categories' && cats.data && (
          <Select value={category} onChange={(e) => { setCategory(e.target.value); setPicked(new Set()) }} aria-label="Filter by category">
            <option value="">All categories</option>
            {cats.data.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
        )}
      </div>
      {tab === 'categories' ? <Categories query={cats} /> : <FlaggedBooks query={items} tab={tab} ready={ready} picked={picked} setPicked={setPicked} />}
      {bulk === 'approve' && (
        <ApproveAllDialog
          open
          onClose={() => setBulk(null)}
          total={ready.length}
          onApprove={() => approveAllFlagged(category)}
          onDone={() => items.refresh()}
          description={`This approves the ${ready.length} pending ${ready.length === 1 ? 'book' : 'books'} waiting for review${category ? ' in this category' : ''}. Waiting-list entries and books still on the Covers page are not included. They go live, staff are notified, and they go to Shopify over the next few minutes.`}
        />
      )}
      {bulk === 'selected' && (
        <ApproveAllDialog
          open
          onClose={() => setBulk(null)}
          total={pickedReady.length}
          onApprove={() => approveAllFlagged(category, pickedReady.map((r) => r.id))}
          onDone={() => {
            setPicked(new Set())
            items.refresh()
          }}
          description={`This approves the ${pickedReady.length} ${pickedReady.length === 1 ? 'book' : 'books'} you ticked. They go live, staff are notified, and they go to Shopify over the next few minutes.`}
        />
      )}
      {bulk === 'reject' && (
        <RejectAllDialog
          open
          onClose={() => setBulk(null)}
          total={held}
          onReject={(decision) => rejectAllFlagged(category, decision)}
          description={`This rejects the ${heldBooks} waiting for review${category ? ' in this category' : ''} with the same reason, including any waiting-list entries, and notifies the staff who submitted them. Rejection can’t be undone.`}
        />
      )}
    </div>
  )
}

/** A held book Approve can act on now: pending and not on the Covers page. */
const canApprove = (r) => r.flagHold && r.status === 'pending' && !r.coverHold

function FlaggedBooks({ query, tab, ready, picked, setPicked }) {
  const navigate = useNavigate()
  const { toast } = useToast()
  const [busy, setBusy] = useState('')
  useTicker()
  const { data, loading, error, reload, refreshing } = query

  const allPicked = ready.length > 0 && ready.every((r) => picked.has(r.id))
  const toggle = (id) =>
    setPicked((p) => {
      const n = new Set(p)
      if (n.has(id)) n.delete(id)
      else n.add(id)
      return n
    })
  const togglePage = () =>
    setPicked((p) => {
      const n = new Set(p)
      ready.forEach((r) => (allPicked ? n.delete(r.id) : n.add(r.id)))
      return n
    })

  const columns = [
    {
      key: 'book',
      header: ready.length ? (
        <span className="staff-pick">
          <Checkbox checked={allPicked} onChange={togglePage} aria-label="Select all approvable books" />
          Book
        </span>
      ) : (
        'Book'
      ),
      width: '24%',
      card: 'title',
      render: (r) =>
        canApprove(r) && tab === 'review' ? (
          <span className="staff-pick" onClick={(e) => e.stopPropagation()}>
            <Checkbox checked={picked.has(r.id)} onChange={() => toggle(r.id)} aria-label={`Select ${r.title}`} />
            <BookCell item={r} />
          </span>
        ) : tab === 'review' ? (
          <span className="staff-pick">
            <span style={{ width: 18, flex: 'none' }} aria-hidden />
            <BookCell item={r} />
          </span>
        ) : (
          <BookCell item={r} />
        ),
    },
    { key: 'flags', header: 'Flags', card: 'meta', render: (r) => <FlagChips flags={r.flags} size="sm" reviewed={!r.flagHold} /> },
    {
      key: 'matched',
      header: 'Matched on',
      card: 'meta',
      hide: 1200,
      render: (r) => <span className="td-muted td-clip">{[...new Set(r.flags.map((f) => f.matched))].join(', ')}</span>,
    },
    { key: 'shelf', header: 'Shelf', card: 'meta', render: (r) => <ShelfTag id={r.shelfId} size="sm" /> },
    { key: 'by', header: 'Submitted by', card: 'meta', hide: 1600, render: (r) => <Person id={r.submittedBy} name={r.submittedByName} /> },
    {
      key: 'review',
      header: tab === 'review' ? 'Submitted' : 'Reviewed',
      card: 'meta',
      render: (r) =>
        r.flagReviewedAt ? (
          <span className="td-muted" title={`${r.flagReviewedByName} · ${r.flagNote}`}>
            {timeAgo(r.flagReviewedAt)}
          </span>
        ) : r.flagHold ? (
          <span className="td-muted">{timeAgo(r.submittedAt)}</span>
        ) : (
          <span className="td-muted">Label only</span>
        ),
    },
    { key: 'status', header: 'Status', card: 'badge', render: (r) => <StatusChip status={r.status} ready={r.ready} syncStatus={r.syncStatus} size="sm" /> },
    {
      key: 'action',
      header: '',
      align: 'right',
      card: 'action',
      render: (r) =>
        r.flagHold ? (
          <span className="row-actions">
            <Button
              size="sm"
              icon={Check}
              loading={busy === r.id}
              onClick={async () => {
                setBusy(r.id)
                await reviewFlag(r.id, 'Reviewed — fine to list')
                setBusy('')
                toast({ title: 'Flag reviewed', description: r.coverHold ? `“${r.title}” goes to Covers next.` : `“${r.title}” can continue to approval.` })
              }}
            >
              Mark reviewed
            </Button>
            {r.status === 'pending' && !r.coverHold && (
              <Button size="sm" variant="dark" onClick={() => navigate(`/admin/pending/${r.id}`)}>
                Open review
              </Button>
            )}
          </span>
        ) : (
          <Button size="sm" variant="ghost" onClick={() => navigate(r.status === 'pending' ? `/admin/pending/${r.id}` : `/admin/books/${r.id}`)}>
            View
          </Button>
        ),
    },
  ]

  return (
    <DataTable
      columns={columns}
      rows={data?.rows}
      loading={loading}
      error={error}
      onRetry={reload}
      refreshing={refreshing}
      onRowClick={(r) => navigate(r.status === 'pending' ? `/admin/pending/${r.id}` : `/admin/books/${r.id}`)}
      caption="Flagged books"
      empty={
        tab === 'review' ? (
          <EmptyState art="check" title="No flagged books waiting">
            Books matching a “Hold for review” category will appear here when staff submit them.
          </EmptyState>
        ) : (
          <EmptyState art="search" title="No flagged books">
            No books currently match an enabled flag category.
          </EmptyState>
        )
      }
    />
  )
}

function Categories({ query }) {
  const { toast } = useToast()
  const [editing, setEditing] = useState(null)
  const [deleting, setDeleting] = useState(null)
  const [busy, setBusy] = useState(false)
  const { data, loading, error, reload } = query
  const remove = async () => {
    setBusy(true)
    try {
      await deleteFlagCategory(deleting.id)
      toast({ title: `${deleting.name} deleted`, tone: 'info' })
      setDeleting(null)
    } catch (err) {
      toast({ title: 'Couldn’t delete', description: err.message, tone: 'error' })
    } finally {
      setBusy(false)
    }
  }
  if (loading) return <Skeleton h={320} r={10} />
  if (error) return <ErrorState error={error} onRetry={reload} />
  return (
    <>
      <div className="flagcats">
        {data.map((c) => (
          <article key={c.id} className={cn('flagcat', !c.enabled && 'is-off')} style={{ '--fh': c.hue }}>
            <header className="flagcat__head">
              <span className="flagcat__icon" aria-hidden>
                <Flag size={16} />
              </span>
              <div>
                <h3>{c.name}</h3>
                <span className={cn('flagcat__mode', c.mode === 'hold' ? 'is-hold' : 'is-label')}>
                  {c.mode === 'hold' ? <ShieldCheck size={12} aria-hidden /> : <Tag size={12} aria-hidden />}
                  {c.mode === 'hold' ? 'Hold for review' : 'Label only'}
                </span>
              </div>
              <label className="switch" title={c.enabled ? 'Disable category' : 'Enable category'}>
                <input
                  type="checkbox"
                  checked={c.enabled}
                  onChange={async (e) => {
                    await setFlagCategoryEnabled(c.id, e.target.checked)
                    toast({ title: `${c.name} ${e.target.checked ? 'enabled' : 'disabled'}`, tone: 'info', duration: 2200 })
                  }}
                  aria-label={`${c.name} enabled`}
                />
                <span aria-hidden />
              </label>
            </header>
            {c.description && <FlagDescription text={c.description} />}
            <ul className="flagcat__keys" aria-label="Keywords">
              {c.keywords.map((k) => (
                <li key={k}>{k}</li>
              ))}
            </ul>
            <footer className="flagcat__foot">
              <span>
                {c.enabled ? `${c.matches} book${c.matches === 1 ? '' : 's'} match` : `Would match ${c.matches}`}
                {c.awaiting > 0 && <strong> · {c.awaiting} awaiting review</strong>}
              </span>
              <span className="flagcat__actions">
                <Button size="sm" variant="ghost" icon={Pencil} onClick={() => setEditing(c)}>
                  Edit
                </Button>
                <Button size="sm" variant="danger-ghost" icon={Trash2} onClick={() => setDeleting(c)} aria-label={`Delete ${c.name}`}>
                  Delete
                </Button>
              </span>
            </footer>
          </article>
        ))}
        <button className="flagcat flagcat--add" onClick={() => setEditing({})}>
          <Plus size={20} aria-hidden />
          <strong>Add category</strong>
          <span>Match by subject keywords, e.g. “true crime”, “erotica”</span>
        </button>
      </div>
      <Modal open={!!editing} onClose={() => setEditing(null)} title={editing?.id ? `Edit “${editing.name}”` : 'Add flag category'} description="Keywords are matched against the subjects returned by Google Books / Open Library and the title." size="md">
        {editing && <CategoryForm key={editing.id || 'new'} cat={editing} onClose={() => setEditing(null)} onSaved={(name) => toast({ title: editing.id ? 'Category updated' : `${name} added`, description: 'Applied to all current and new books.' })} />}
      </Modal>
      <Modal
        open={!!deleting}
        onClose={() => !busy && setDeleting(null)}
        title={deleting ? `Delete “${deleting.name}”?` : ''}
        description="Books are no longer flagged or held for review by this category. This cannot be undone — to pause it instead, use the switch."
        size="sm"
        footer={
          <>
            <Button onClick={() => setDeleting(null)} disabled={busy}>
              Cancel
            </Button>
            <Button variant="danger" icon={Trash2} loading={busy} onClick={remove}>
              Delete category
            </Button>
          </>
        }
      >
        {deleting && (deleting.awaiting > 0 ? <p className="muted">{deleting.awaiting} book{deleting.awaiting === 1 ? '' : 's'} waiting for review will go back to the normal queue.</p> : null)}
      </Modal>
    </>
  )
}

/** The description, cut to a few lines with More / Less so a long one does not stretch the card. */
function FlagDescription({ text }) {
  const ref = useRef(null)
  const [open, setOpen] = useState(false)
  const [long, setLong] = useState(false)
  useLayoutEffect(() => {
    const el = ref.current
    if (el && !open) setLong(el.scrollHeight > el.clientHeight + 1)
  }, [text, open])
  return (
    <div className="flagcat__descwrap">
      <p ref={ref} className={`flagcat__desc${open ? '' : ' is-clamped'}`}>
        {text}
      </p>
      {(long || open) && (
        <button type="button" className="flagcat__more" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
          {open ? 'Less' : 'More'}
        </button>
      )}
    </div>
  )
}

function CategoryForm({ cat, onClose, onSaved }) {
  const [name, setName] = useState(cat.name || '')
  const [description, setDescription] = useState(cat.description || '')
  const [keywords, setKeywords] = useState(cat.keywords || [])
  const [draft, setDraft] = useState('')
  const [mode, setMode] = useState(cat.mode || 'hold')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  const addKeyword = () => {
    const parts = draft.split(',').map((k) => k.trim().toLowerCase()).filter(Boolean)
    if (parts.length) setKeywords((k) => [...new Set([...k, ...parts])])
    setDraft('')
  }

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setErr('')
    try {
      await saveFlagCategory({ id: cat.id, name, description, keywords: [...keywords, ...draft.split(',')], mode, enabled: cat.enabled ?? true })
      onSaved(name)
      onClose()
    } catch (x) {
      setErr(x.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="form-stack" onSubmit={submit}>
      <Field label="Category name" htmlFor="fc-name">
        <Input id="fc-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Graphic violence" data-autofocus />
      </Field>
      <Field label="Description" optional htmlFor="fc-desc">
        <Textarea id="fc-desc" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What this category covers" style={{ minHeight: 60 }} />
      </Field>
      <Field label="Keywords / subjects" htmlFor="fc-key" hint="Press Enter or comma to add. Whole-word, case-insensitive match." error={err}>
        <div className="keyinput">
          {keywords.map((k) => (
            <span key={k} className="keyinput__chip">
              {k}
              <button type="button" aria-label={`Remove ${k}`} onClick={() => setKeywords((x) => x.filter((y) => y !== k))}>
                <X size={12} />
              </button>
            </span>
          ))}
          <input
            id="fc-key"
            value={draft}
            onChange={(e) => {
              const parts = e.target.value.split(',')
              if (parts.length > 1) {
                const done = parts.slice(0, -1).map((k) => k.trim().toLowerCase()).filter(Boolean)
                setKeywords((k) => [...new Set([...k, ...done])])
              }
              setDraft(parts[parts.length - 1])
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                addKeyword()
              } else if (e.key === 'Backspace' && !draft && keywords.length) setKeywords((x) => x.slice(0, -1))
            }}
            onBlur={addKeyword}
            placeholder={keywords.length ? '' : 'e.g. lgbtq, queer'}
          />
        </div>
      </Field>
      <fieldset className="reasons">
        <legend className="field__label">When a book matches</legend>
        {[
          ['hold', 'Hold for review', 'Shows in Needs review; the admin marks it reviewed before or while approving.'],
          ['label', 'Label only', 'Adds a label to the book. No extra review step.'],
        ].map(([v, l, d]) => (
          <label key={v} className={cn('reason reason--two', mode === v && 'is-active')}>
            <input type="radio" name="mode" value={v} checked={mode === v} onChange={() => setMode(v)} />
            <span className="reason__dot" aria-hidden />
            <span>
              <strong>{l}</strong>
              <em>{d}</em>
            </span>
          </label>
        ))}
      </fieldset>
      <div className="form-actions">
        <span style={{ flex: 1 }} />
        <Button onClick={onClose}>Cancel</Button>
        <Button type="submit" variant="dark" loading={busy}>
          {cat.id ? 'Save category' : 'Add category'}
        </Button>
      </div>
    </form>
  )
}
