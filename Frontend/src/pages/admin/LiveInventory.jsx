import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Download } from 'lucide-react'
import { getAuthors, listItems } from '../../services/adminApi'
import { useShopify } from '../../hooks/useShopify'
import { useAutoRefresh, useDebounce, useQuery, useTicker } from '../../hooks/useStore'
import { DataTable, Pagination } from '../../components/ui/Data'
import { PageHeader } from '../../components/ui/Misc'
import { SearchInput, Select } from '../../components/ui/Form'
import { Button } from '../../components/ui/Button'
import { EmptyState } from '../../components/ui/Feedback'
import { STATUS, ShelfTag, StatusChip, SyncChip, syncLabel } from '../../components/ui/Status'
import { BookCell } from '../../components/books/BookCover'
import { ShelfFilter } from '../../components/inventory/Filters'
import { useToast } from '../../hooks/useToast'
import { formatDate, formatDateTime, formatTime, plural, timeAgo } from '../../utils/format'
import { countBy, downloadXlsx } from '../../utils/xlsx'

const STATUS_FILTER = { 'live,out_of_stock': 'Live + out of stock', live: 'Live only', out_of_stock: 'Out of stock' }
const SORTS = { title: 'Title A–Z', newest: 'Recently added', stock: 'Lowest stock' }
const EXPORT_PAGE = 500 // the server's largest page
// Colours of the tags in the Excel export (same tones as the Reports exports)
const TAG_TONES = { Live: 'green', 'Out of stock': 'orange', Synced: 'green', Syncing: 'brand', 'Sync failed': 'red', 'Deleted on Shopify': 'red', 'Not on Shopify': 'grey' }
const AED = '#,##0.00;-#,##0.00;"–"'
const tagged = (header, key) => ({ header, key, tones: TAG_TONES })
const sum = (rows, key) => rows.reduce((s, r) => s + (Number(r[key]) || 0), 0)
const pct = (part, whole) => (whole ? `${Math.round((part / whole) * 100)}%` : '–')
const at = (t) => `${formatDate(t, { year: 'numeric' })}, ${formatTime(t)}`

export default function LiveInventory() {
  const navigate = useNavigate()
  const { toast } = useToast()
  const [exporting, setExporting] = useState(false)
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('live,out_of_stock')
  const [shelf, setShelf] = useState('')
  const [author, setAuthor] = useState('')
  const [sort, setSort] = useState('title')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(25)
  const dq = useDebounce(q)
  const shop = useShopify()
  const statuses = status.split(',')
  const { data, loading, error, reload, refresh, refreshing } = useQuery(
    () => listItems({ statuses, q: dq, shelf, author, sort, page, pageSize }),
    [dq, status, shelf, author, sort, page, pageSize],
  )
  const { data: authors } = useQuery(() => getAuthors(['live', 'out_of_stock']), [])
  useAutoRefresh(refresh)
  useTicker()
  const r1 = (fn) => (v) => {
    fn(v?.target ? v.target.value : v)
    setPage(1)
  }

  // A styled Excel workbook like the Reports exports: an Overview (cards, copies by shelf, highlights) and the full list
  // of every book matching the filters (fetched page by page: the server sends at most 500 at a time).
  const exportExcel = async () => {
    setExporting(true)
    try {
      const books = []
      for (let p = 1, pages = 1; p <= pages; p += 1) {
        const res = await listItems({ statuses, q: dq, shelf, author, sort, page: p, pageSize: EXPORT_PAGE })
        books.push(...res.rows)
        pages = res.pages
      }
      if (!books.length) {
        toast({ title: 'Nothing to export', description: 'No books match these filters.', tone: 'info' })
        return
      }
      const rows = books.map((r) => {
        const price = r.price === '' || r.price == null ? null : Number(r.price)
        const qty = r.stock ?? 0
        return {
          title: r.title,
          author: r.author,
          isbn: r.isbn,
          sku: r.shelfId && r.isbn ? `${r.shelfId}-${r.isbn}` : '',
          shelf: r.shelfId || '',
          qty,
          price,
          value: price == null ? null : price * qty,
          statusText: STATUS[r.status]?.label || r.status,
          shopify: syncLabel(r.syncStatus),
          productId: r.productId || '',
          lastSync: r.lastSync,
        }
      })
      const live = rows.filter((r) => r.statusText === 'Live').length
      const unpriced = rows.filter((r) => r.price == null).length
      const shelves = countBy(rows, 'shelf')
        .map((s) => ({ ...s, units: sum(rows.filter((r) => r.shelf === s.label), 'qty') }))
        .sort((x, y) => y.units - x.units)
      const top = shelves.slice(0, 10)
      const low = rows.filter((r) => r.statusText === 'Live' && r.qty === 1).length
      const problems = rows.filter((r) => r.shopify === 'Deleted on Shopify' || r.shopify === 'Sync failed').length
      downloadXlsx(`bookhero-live-inventory-${new Date().toISOString().slice(0, 10)}.xlsx`, {
        sheet: 'Live inventory',
        title: 'Live inventory',
        subtitle: [STATUS_FILTER[status], shelf ? `Shelf ${shelf}` : 'All shelves', author || 'All authors', dq && `Search "${dq}"`, `Sorted by ${SORTS[sort]}`].filter(Boolean).join('   ·   '),
        meta: `Exported ${at(Date.now())}`,
        columns: [
          { header: 'Title', key: 'title' },
          { header: 'Author', key: 'author' },
          { header: 'ISBN', key: 'isbn' },
          { header: 'SKU', key: 'sku' },
          { header: 'Active shelf', key: 'shelf' },
          { header: 'Quantity', key: 'qty', type: 'number' },
          { header: 'Price (AED)', key: 'price', type: 'number', format: AED, total: false },
          { header: 'Stock value (AED)', key: 'value', type: 'number', format: AED },
          tagged('Status', 'statusText'),
          tagged('Shopify', 'shopify'),
          { header: 'Shopify product', key: 'productId' },
          { header: 'Last sync', key: 'lastSync', type: 'datetime' },
        ],
        rows,
        totals: true,
        countLabel: 'Books',
        tiles: [
          { label: 'Books', value: rows.length, note: `on ${plural(shelves.length, 'shelf', 'shelves')}`, tone: 'ink' },
          { label: 'Copies', value: sum(rows, 'qty'), note: 'units on Shopify', tone: 'brand' },
          { label: 'Live', value: live, note: `${pct(live, rows.length)} of these books`, tone: 'green' },
          { label: 'Out of stock', value: rows.length - live, note: 'sold out or removed', tone: 'orange' },
          { label: 'Stock value', value: Math.round(sum(rows, 'value')), note: unpriced ? `AED · ${plural(unpriced, 'book')} without a price` : 'AED at the selling price', tone: 'violet' },
        ],
        chart: top.some((s) => s.units)
          ? { type: 'bar', title: 'Copies by shelf (top 10)', categories: top.map((s) => s.label), series: [{ name: 'Copies', values: top.map((s) => s.units), tone: 'brand' }] }
          : null,
        highlights: [
          top[0]?.units && { label: 'Fullest shelf', value: `${top[0].label} — ${plural(top[0].units, 'copy', 'copies')}` },
          { label: 'Running low', value: low ? `${plural(low, 'live book')} with 1 copy left` : 'No live book is down to its last copy' },
          { label: 'Shopify', value: problems ? `${plural(problems, 'book')} deleted on Shopify or failed to sync` : 'Every book matches its Shopify product' },
          shop.lastPollAt && { label: 'Last stock check', value: `${at(shop.lastPollAt)} · every ${shop.pollMinutes} min` },
        ].filter(Boolean),
      })
      toast({ title: `Exported ${plural(rows.length, 'book')}`, description: 'Excel file saved to your downloads.' })
    } catch (err) {
      toast({ title: 'Couldn’t export', description: err.message, tone: 'error' })
    } finally {
      setExporting(false)
    }
  }

  const columns = [
    { key: 'book', header: 'Book', card: 'title', render: (r) => <BookCell item={r} sub={r.author} /> },
    { key: 'isbn', header: 'ISBN', card: 'meta', render: (r) => <span className="td-mono">{r.isbn}</span> },
    { key: 'shelf', header: 'Active shelf', card: 'meta', render: (r) => <ShelfTag id={r.shelfId} size="sm" /> },
    { key: 'qty', header: 'Qty', align: 'right', card: 'meta', render: (r) => <span className={`num td-strong${r.stock === 0 ? ' is-zero' : ''}`}>{r.stock}</span> },
    {
      key: 'sync',
      header: 'Shopify',
      card: 'meta',
      render: (r) => <SyncChip status={r.syncStatus} />,
    },
    { key: 'last', header: 'Last sync', card: 'meta', render: (r) => <span className="td-muted" title={formatDateTime(r.lastSync)}>{timeAgo(r.lastSync)}</span> },
    { key: 'status', header: 'Status', card: 'badge', render: (r) => <StatusChip status={r.status} size="sm" /> },
  ]

  return (
    <div>
      <PageHeader
        title="Live inventory"
        description="Books approved and listed on Shopify. Quantities come from the scheduled stock check."
        actions={
          <Button icon={Download} onClick={exportExcel} loading={exporting}>
            Export Excel
          </Button>
        }
      />
      <div className="syncstrip">
        <span className="syncstrip__store">
          {shop.connected && <span className="live-dot" aria-hidden />} {shop.storeName}
        </span>
        <span>{shop.connected ? 'Connected' : 'Shopify not connected'}</span>
        <span>
          Last inventory sync <strong className="num">{formatTime(shop.lastPollAt)}</strong>
        </span>
        <span>Stock check every {shop.pollMinutes} min</span>
      </div>
      <div className="toolbar">
        <SearchInput value={q} onChange={r1(setQ)} placeholder="Search title, author, ISBN or shelf" />
        <Select value={status} onChange={r1(setStatus)} aria-label="Status">
          {Object.entries(STATUS_FILTER).map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </Select>
        <ShelfFilter value={shelf} onChange={r1(setShelf)} />
        <Select value={author} onChange={r1(setAuthor)} aria-label="Author" className="select--author">
          <option value="">All authors</option>
          {authors?.map((a) => (
            <option key={a} value={a}>
              {a}
            </option>
          ))}
        </Select>
        <span className="toolbar__spacer" />
        <Select value={sort} onChange={r1(setSort)} aria-label="Sort">
          {Object.entries(SORTS).map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </Select>
      </div>
      <DataTable
        columns={columns}
        rows={data?.rows}
        loading={loading}
        error={error}
        onRetry={reload}
        refreshing={refreshing}
        onRowClick={(r) => navigate(`/admin/books/${r.id}`)}
        caption="Live inventory"
        dense
        empty={
          <EmptyState art="search" title="No books found">
            No live books match these filters.
          </EmptyState>
        }
      />
      {data && (
        <div className="pager-row">
          <Pagination page={data.page} pages={data.pages} total={data.total} pageSize={data.pageSize} onPage={setPage} />
          <Select value={pageSize} onChange={(e) => r1(setPageSize)(Number(e.target.value))} aria-label="Rows per page" className="select--sm">
            {[25, 50, 100].map((n) => (
              <option key={n} value={n}>
                {n} per page
              </option>
            ))}
          </Select>
        </div>
      )}
    </div>
  )
}
