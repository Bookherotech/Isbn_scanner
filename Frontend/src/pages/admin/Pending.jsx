import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, Check, X } from 'lucide-react'
import { listItems, savePendingView } from '../../services/adminApi'
import { useAutoRefresh, useDebounce, useQuery, useTicker } from '../../hooks/useStore'
import { DataTable, Pagination } from '../../components/ui/Data'
import { PageHeader } from '../../components/ui/Misc'
import { Checkbox, SearchInput, Select } from '../../components/ui/Form'
import { Button } from '../../components/ui/Button'
import { EmptyState } from '../../components/ui/Feedback'
import { FlagChips, ShelfTag, StatusChip } from '../../components/ui/Status'
import { BookCell } from '../../components/books/BookCover'
import { ShopifyMark, SourceBadge } from '../../components/books/BookBits'
import { Person, ShelfFilter, StaffFilter } from '../../components/inventory/Filters'
import { formatDateTime, timeAgo } from '../../utils/format'
import { ApproveAllDialog, RejectAllDialog } from './BulkReviewDialogs'

export default function Pending() {
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [shelf, setShelf] = useState('')
  const [staff, setStaff] = useState('')
  const [source, setSource] = useState('')
  const [sort, setSort] = useState('oldest')
  const [page, setPage] = useState(1)
  const [bulk, setBulk] = useState(null) // 'approve' | 'reject' | 'selected': the open dialog
  const [picked, setPicked] = useState(() => new Set()) // ticked books (ids)
  const dq = useDebounce(q)
  const { data, loading, error, reload, refresh, refreshing } = useQuery(
    () => listItems({ statuses: ['pending'], hideHeld: true, q: dq, shelf, staff, source, sort, page, pageSize: 15 }),
    [dq, shelf, staff, source, sort, page],
  )
  useAutoRefresh(refresh)
  useTicker()
  useEffect(() => savePendingView({ q: dq, shelf, staff, source, sort }), [dq, shelf, staff, source, sort]) // Previous / Next on the review page
  const filtered = dq || shelf || staff || source
  const total = data?.total ?? 0
  const filters = { q: dq, shelf, staff, source }
  const reset = (fn) => (v) => {
    fn(v)
    setPage(1)
  }

  const rows = data?.rows ?? []
  const pageAllPicked = rows.length > 0 && rows.every((r) => picked.has(r.id))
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
      rows.forEach((r) => (pageAllPicked ? n.delete(r.id) : n.add(r.id)))
      return n
    })

  const columns = [
    {
      key: 'book',
      header: (
        <span className="staff-pick">
          <Checkbox checked={pageAllPicked} onChange={togglePage} aria-label="Select all books on this page" disabled={!rows.length} />
          Book
        </span>
      ),
      card: 'title',
      render: (r) => (
        <span className="staff-pick" onClick={(e) => e.stopPropagation()}>
          <Checkbox checked={picked.has(r.id)} onChange={() => toggle(r.id)} aria-label={`Select ${r.title}`} />
          <BookCell item={r} sub={r.editedFields?.length ? `Staff edited ${r.editedFields.join(', ')}` : <SourceBadge source={r.source} className="source--bare" />} />
        </span>
      ),
    },
    { key: 'author', header: 'Author', card: 'meta', render: (r) => <span className="td-clip">{r.author}</span> },
    { key: 'isbn', header: 'ISBN', card: 'meta', hide: 1600, render: (r) => <span className="td-mono">{r.isbn}</span> },
    { key: 'shelf', header: 'Shelf', card: 'meta', render: (r) => <ShelfTag id={r.shelfId} size="sm" /> },
    { key: 'qty', header: 'Qty', align: 'right', card: 'meta', render: (r) => <span className="num td-strong">{r.quantity}</span> },
    { key: 'by', header: 'Submitted by', card: 'meta', render: (r) => <Person id={r.submittedBy} name={r.submittedByName} /> },
    { key: 'at', header: 'Submitted', card: 'meta', hide: 1200, render: (r) => <span className="td-muted" title={formatDateTime(r.submittedAt)}>{timeAgo(r.submittedAt)}</span> },
    {
      key: 'status',
      header: 'Status',
      card: 'badge',
      render: (r) => (
        <span className="cell-stack cell-stack--col">
          <StatusChip status="pending" size="sm" />
          <ShopifyMark status={r.storeStatus} />
          {r.flagHold && <FlagChips flags={r.flags.filter((f) => f.mode === 'hold')} size="sm" max={1} />}
        </span>
      ),
    },
    {
      key: 'action',
      header: '',
      align: 'right',
      card: 'action',
      render: (r) => (
        <Button size="sm" variant="dark" iconRight={ArrowRight} onClick={() => navigate(`/admin/pending/${r.id}`)}>
          Review
        </Button>
      ),
    },
  ]

  return (
    <div>
      <PageHeader
        title="Pending review"
        description="Submitted by staff and passed the duplicate check (no same title + author on any shelf). Verify each book, edit if needed, then approve to create the Shopify product."
        actions={
          total > 0 && (
            <>
              <Button variant="danger-ghost" icon={X} onClick={() => setBulk('reject')}>
                Reject all
              </Button>
              <Button variant="primary" icon={Check} onClick={() => setBulk('approve')}>
                Approve all
              </Button>
            </>
          )
        }
      />
      {picked.size > 0 && (
        <div className="bulkbar" role="toolbar" aria-label="Selected books" style={{ marginBottom: 12 }}>
          <strong>{picked.size} selected</strong>
          <Button size="sm" variant="primary" icon={Check} onClick={() => setBulk('selected')}>
            Approve selected ({picked.size})
          </Button>
          <Button size="sm" variant="ghost" icon={X} onClick={() => setPicked(new Set())}>
            Clear
          </Button>
        </div>
      )}
      <div className="toolbar">
        <SearchInput value={q} onChange={reset(setQ)} placeholder="Search title, author, ISBN or shelf" />
        <ShelfFilter value={shelf} onChange={reset(setShelf)} />
        <StaffFilter value={staff} onChange={reset(setStaff)} />
        <Select value={source} onChange={(e) => reset(setSource)(e.target.value)} aria-label="Metadata source">
          <option value="">Any source</option>
          <option value="isbndb">ISBNdb</option>
          <option value="google">Google Books</option>
          <option value="openlibrary">Open Library</option>
          <option value="manual">Manual entry</option>
          <option value="title">Title search</option>
        </Select>
        <span className="toolbar__spacer" />
        <Select value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort">
          <option value="oldest">Oldest first</option>
          <option value="newest">Newest first</option>
          <option value="title">Title A–Z</option>
        </Select>
      </div>
      <DataTable
        columns={columns}
        rows={data?.rows}
        loading={loading}
        error={error}
        onRetry={reload}
        refreshing={refreshing}
        onRowClick={(r) => navigate(`/admin/pending/${r.id}`)}
        caption="Books pending review"
        empty={
          filtered ? (
            <EmptyState art="search" title="No books found" action={<Button onClick={() => { setQ(''); setShelf(''); setStaff(''); setSource('') }}>Clear filters</Button>}>
              No pending book matches these filters.
            </EmptyState>
          ) : (
            <EmptyState art="check" title="No books waiting for approval">
              Everything submitted by staff has been reviewed. New scans will appear here.
            </EmptyState>
          )
        }
      />
      {data && <Pagination page={data.page} pages={data.pages} total={data.total} pageSize={data.pageSize} onPage={setPage} noun="pending books" />}
      {bulk === 'approve' && <ApproveAllDialog open onClose={() => setBulk(null)} total={total} filtered={Boolean(filtered)} filters={filters} />}
      {bulk === 'selected' && (
        <ApproveAllDialog open onClose={() => setBulk(null)} total={picked.size} filters={filters} ids={[...picked]} onDone={() => { setPicked(new Set()); refresh() }} />
      )}
      {bulk === 'reject' && <RejectAllDialog open onClose={() => setBulk(null)} total={total} filtered={Boolean(filtered)} filters={filters} />}
    </div>
  )
}
