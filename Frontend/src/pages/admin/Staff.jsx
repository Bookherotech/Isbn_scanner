import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Crown, KeyRound, Pencil, Power, ShieldCheck, ShieldOff, Trash2, UserPlus, X } from 'lucide-react'
import { useAuth } from '../../hooks/useAuth'
import { useQuery } from '../../hooks/useStore'
import { useToast } from '../../hooks/useToast'
import { deleteStaff, fetchStaff, setAdminRole, updateStaff } from '../../services/authApi'
import { DataTable } from '../../components/ui/Data'
import { Avatar, PageHeader } from '../../components/ui/Misc'
import { Button, IconButton } from '../../components/ui/Button'
import { EmptyState } from '../../components/ui/Feedback'
import { Checkbox } from '../../components/ui/Form'
import { Modal } from '../../components/ui/Overlay'
import { cn, timeAgo } from '../../utils/format'
import AddStaffForm from './AddStaffForm'
import ChangePasswordForm from './ChangePasswordForm'
import EditStaffForm from './EditStaffForm'
import AdminTransfer from './AdminTransfer'

const displayName = (u) => u.full_name || u.email
const isAdmin = (u) => u.role === 'subadmin'
const names = (list) => (list.length === 1 ? displayName(list[0]) : `${list.length} people`)

export default function Staff() {
  return (
    <div>
      <PageHeader
        eyebrow="Management"
        title="Staff"
        description="People who scan and submit books from the Staff app, and the Admins who help run the admin panel. Tick people to make them Admin. Deactivated accounts can’t sign in."
      />
      <StaffList />
    </div>
  )
}

function StaffList() {
  const { toast } = useToast()
  const { signOut } = useAuth()
  const navigate = useNavigate()
  const [transferTo, setTransferTo] = useState(null) // ...being made the Super Admin
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState(null) // the staff member being edited
  const [toggling, setToggling] = useState(null) // ...being activated / deactivated
  const [deleting, setDeleting] = useState(null) // ...being deleted
  const [passwordFor, setPasswordFor] = useState(null) // ...getting a new password
  const [busy, setBusy] = useState(false)
  const [picked, setPicked] = useState(() => new Set()) // ticked rows (ids)
  const [roleChange, setRoleChange] = useState(null) // { people, admin }: confirm making them Admin / staff
  const [more, setMore] = useState({ rows: [], next: undefined, loading: false })
  const { data, loading, error, reload, refreshing } = useQuery(() => fetchStaff(), [])

  const rows = [...(data?.results || []), ...more.rows]
  const next = more.next === undefined ? data?.next : more.next

  const refresh = () => {
    setMore({ rows: [], next: undefined, loading: false })
    reload()
  }

  const toggle = (id) =>
    setPicked((p) => {
      const n = new Set(p)
      if (n.has(id)) n.delete(id)
      else n.add(id)
      return n
    })
  const pickedRows = rows.filter((u) => picked.has(u.id))
  const allPicked = rows.length > 0 && pickedRows.length === rows.length
  const toAdmin = pickedRows.filter((u) => !isAdmin(u) && u.is_active)
  const toStaff = pickedRows.filter(isAdmin)

  const confirmRole = async () => {
    const { people, admin } = roleChange
    setBusy(true)
    try {
      const { changed } = await setAdminRole(people.map((u) => u.id), admin)
      toast({
        title: admin ? `${names(changed.length ? changed : people)} now Admin` : `${names(changed.length ? changed : people)} back to staff`,
        description: admin ? 'They sign in to the admin panel with their email and a code sent to it. Signed in now? They need to sign in again.' : 'They can only use the Staff app now.',
      })
      setPicked(new Set())
    } catch (e) {
      toast({ title: e.status === 0 ? 'Cannot reach the server' : e.message || 'Could not change the role', tone: 'error' })
    } finally {
      setBusy(false)
      setRoleChange(null)
      refresh()
    }
  }

  const loadMore = async () => {
    setMore((m) => ({ ...m, loading: true }))
    try {
      const page = await fetchStaff(next)
      setMore((m) => ({ rows: [...m.rows, ...page.results], next: page.next, loading: false }))
    } catch {
      setMore((m) => ({ ...m, loading: false }))
      toast({ title: 'Could not load more staff', tone: 'error' })
    }
  }

  const failure = (e, fallback) =>
    toast({ title: e.status === 404 ? 'That staff member no longer exists' : e.status === 0 ? 'Cannot reach the server' : fallback, tone: 'error' })

  const confirmToggle = async () => {
    const person = toggling
    setBusy(true)
    try {
      await updateStaff(person.id, { isActive: !person.is_active })
      toast({ title: `${displayName(person)} ${person.is_active ? 'deactivated' : 'activated'}`, tone: 'info' })
      setToggling(null)
      refresh()
    } catch (e) {
      failure(e, 'Could not change the status')
      setToggling(null)
      refresh()
    } finally {
      setBusy(false)
    }
  }

  const confirmDelete = async () => {
    const person = deleting
    setBusy(true)
    try {
      await deleteStaff(person.id)
      toast({ title: `${displayName(person)} deleted`, tone: 'info' })
      setDeleting(null)
      refresh()
    } catch (e) {
      failure(e, 'Could not delete the account')
      setDeleting(null)
      refresh()
    } finally {
      setBusy(false)
    }
  }

  const columns = [
    {
      key: 'name',
      header: (
        <span className="staff-pick">
          <Checkbox checked={allPicked} onChange={() => setPicked(allPicked ? new Set() : new Set(rows.map((u) => u.id)))} aria-label="Select everyone" disabled={!rows.length} />
          Name
        </span>
      ),
      card: 'title',
      render: (u) => (
        <span className="person person--lg staff-pick">
          <Checkbox checked={picked.has(u.id)} onChange={() => toggle(u.id)} aria-label={`Select ${displayName(u)}`} />
          <Avatar name={displayName(u)} hue={(u.id * 47) % 360} size={32} />
          <span>
            <strong>
              {displayName(u)}
              {isAdmin(u) && (
                <span className="role-tag" title="Can use the admin panel, but not manage staff or admins">
                  <ShieldCheck size={11} aria-hidden /> Admin
                </span>
              )}
            </strong>
            <span className="muted" title={u.email}>{u.email}</span>
            {!u.email_verified && <span className="email-unverified">Email not verified</span>}
          </span>
        </span>
      ),
    },
    { key: 'phone', header: 'Phone', card: 'meta', render: (u) => <span className="td-mono">{u.phone_number || '—'}</span> },
    {
      key: 'status',
      header: 'Status',
      card: 'badge',
      render: (u) => (
        <button
          type="button"
          className={cn('state-pill', u.is_active ? 'is-on' : 'is-off')}
          title={u.is_active ? `Click to deactivate ${displayName(u)}` : `Click to activate ${displayName(u)}`}
          aria-label={`${displayName(u)} is ${u.is_active ? 'active' : 'inactive'}. ${u.is_active ? 'Deactivate' : 'Activate'}`}
          onClick={() => setToggling(u)}
        >
          {u.is_active ? 'Active' : 'Inactive'}
        </button>
      ),
    },
    { key: 'last', header: 'Last sign-in', card: 'meta', render: (u) => <span className="td-muted">{u.last_login ? timeAgo(Date.parse(u.last_login)) : 'Never'}</span> },
    {
      key: 'actions',
      header: '',
      align: 'right',
      card: 'action',
      render: (u) => (
        <span className="row-actions">
          <IconButton icon={Pencil} label={`Edit ${displayName(u)}`} size={15} onClick={() => setEditing(u)} />
          <IconButton icon={KeyRound} label={`Change password for ${displayName(u)}`} size={15} onClick={() => setPasswordFor(u)} />
          {isAdmin(u) ? (
            <IconButton icon={ShieldOff} label={`Remove admin: make ${displayName(u)} staff again`} size={15} onClick={() => setRoleChange({ people: [u], admin: false })} />
          ) : (
            u.is_active && <IconButton icon={ShieldCheck} label={`Make ${displayName(u)} an Admin`} size={15} onClick={() => setRoleChange({ people: [u], admin: true })} />
          )}
          {u.is_active && <IconButton icon={Crown} label={`Make ${displayName(u)} the Super Admin`} size={15} onClick={() => setTransferTo(u)} />}
          <IconButton icon={Trash2} label={`Delete ${displayName(u)}`} size={15} onClick={() => setDeleting(u)} />
        </span>
      ),
    },
  ]

  return (
    <>
      <div className="toolbar">
        {pickedRows.length > 0 ? (
          <div className="bulkbar" role="toolbar" aria-label="Selected people">
            <strong>{pickedRows.length} selected</strong>
            <Button size="sm" variant="dark" icon={ShieldCheck} disabled={!toAdmin.length} onClick={() => setRoleChange({ people: toAdmin, admin: true })} title={toAdmin.length ? undefined : 'Pick active staff who are not Admin yet'}>
              Make admin{toAdmin.length ? ` (${toAdmin.length})` : ''}
            </Button>
            <Button size="sm" icon={ShieldOff} disabled={!toStaff.length} onClick={() => setRoleChange({ people: toStaff, admin: false })} title={toStaff.length ? undefined : 'Pick Admins to make them staff again'}>
              Remove admin{toStaff.length ? ` (${toStaff.length})` : ''}
            </Button>
            <Button size="sm" variant="ghost" icon={X} onClick={() => setPicked(new Set())}>
              Clear
            </Button>
          </div>
        ) : (
          <span className="toolbar__note">Tick people to make them Admin.</span>
        )}
        <span style={{ flex: 1 }} />
        <Button variant="primary" icon={UserPlus} onClick={() => setAdding(true)}>
          Add staff
        </Button>
      </div>

      <DataTable
        columns={columns}
        rows={rows}
        loading={loading}
        error={error}
        onRetry={reload}
        refreshing={refreshing}
        caption="Staff"
        empty={
          <EmptyState art="books" title="No staff yet" action={<Button variant="primary" icon={UserPlus} onClick={() => setAdding(true)}>Add staff</Button>}>
            Staff accounts you add will appear here.
          </EmptyState>
        }
      />
      {next && (
        <p style={{ textAlign: 'center', marginTop: 12 }}>
          <Button onClick={loadMore} loading={more.loading}>
            Load more
          </Button>
        </p>
      )}

      <Modal open={adding} onClose={() => setAdding(false)} title="Add staff member" description="Create a Staff account. They can sign in right away." size="sm">
        {adding && (
          <AddStaffForm
            onClose={() => setAdding(false)}
            onCreated={(created) => {
              setAdding(false)
              refresh()
              toast({ title: `${displayName(created)} added`, description: 'They can sign in with their email and password.' })
            }}
          />
        )}
      </Modal>

      <Modal open={!!editing} onClose={() => setEditing(null)} title={editing ? `Edit ${displayName(editing)}` : ''} description="Change their name, phone or email." size="sm">
        {editing && (
          <EditStaffForm
            key={editing.id}
            staff={editing}
            onClose={() => setEditing(null)}
            onSaved={(saved) => {
              setEditing(null)
              refresh()
              toast({ title: `${displayName(saved)} updated` })
            }}
            onEmailChanged={(changed) => {
              setEditing(changed) // keep the dialog open with the new email
              refresh()
            }}
          />
        )}
      </Modal>

      <Modal open={!!passwordFor} onClose={() => setPasswordFor(null)} title={`Change password${passwordFor ? ` for ${displayName(passwordFor)}` : ''}`} description="Set a new password for this account." size="sm">
        {passwordFor && (
          <ChangePasswordForm
            key={passwordFor.id}
            staff={passwordFor}
            onClose={() => setPasswordFor(null)}
            onDone={() => {
              toast({ title: `Password changed for ${displayName(passwordFor)}`, description: 'They were signed out and must use the new password.' })
              setPasswordFor(null)
            }}
          />
        )}
      </Modal>

      <Modal
        open={!!transferTo}
        onClose={() => setTransferTo(null)}
        title={transferTo ? `Make ${displayName(transferTo)} the Super Admin` : ''}
        description="Hand over the Super Admin role. This needs a code from you and a code from them."
        size="sm"
      >
        {transferTo && (
          <AdminTransfer
            key={transferTo.id}
            staff={transferTo}
            onClose={() => setTransferTo(null)}
            onDone={({ new_admin: newAdmin }) => {
              toast({ title: `${displayName(newAdmin)} is now the Super Admin`, description: 'Your account is now a staff account. Sign in again to continue.' })
              setTransferTo(null)
              signOut()
              navigate('/login', { replace: true })
            }}
          />
        )}
      </Modal>

      <Modal
        open={!!toggling}
        onClose={() => !busy && setToggling(null)}
        size="sm"
        title={toggling?.is_active ? `Deactivate ${toggling && displayName(toggling)}?` : `Activate ${toggling && displayName(toggling)}?`}
        description={
          toggling?.is_active
            ? 'They will be signed out right away and can’t sign in until you activate them again. Their account and details stay.'
            : 'They will be able to sign in to the Staff app again.'
        }
        footer={
          <>
            <Button onClick={() => setToggling(null)} disabled={busy}>
              Cancel
            </Button>
            <Button variant={toggling?.is_active ? 'danger' : 'dark'} icon={Power} loading={busy} onClick={confirmToggle}>
              {toggling?.is_active ? 'Deactivate' : 'Activate'}
            </Button>
          </>
        }
      />

      <Modal
        open={!!roleChange}
        onClose={() => !busy && setRoleChange(null)}
        size="sm"
        title={roleChange ? (roleChange.admin ? `Make ${names(roleChange.people)} Admin?` : `Remove admin from ${names(roleChange.people)}?`) : ''}
        description={
          roleChange?.admin
            ? 'Admins use the admin panel like you: approve books, shelves, genres and more. They can’t add or remove staff, make admins, or become Super Admin without your handover. They sign in with a code sent to their email.'
            : 'They go back to a staff account and can only use the Staff app.'
        }
        footer={
          <>
            <Button onClick={() => setRoleChange(null)} disabled={busy}>
              Cancel
            </Button>
            <Button variant={roleChange?.admin ? 'dark' : 'danger'} icon={roleChange?.admin ? ShieldCheck : ShieldOff} loading={busy} onClick={confirmRole}>
              {roleChange?.admin ? 'Make admin' : 'Remove admin'}
            </Button>
          </>
        }
      >
        {roleChange && roleChange.people.length > 1 && (
          <ul className="role-list">
            {roleChange.people.map((u) => (
              <li key={u.id}>{displayName(u)}</li>
            ))}
          </ul>
        )}
      </Modal>

      <Modal
        open={!!deleting}
        onClose={() => !busy && setDeleting(null)}
        size="sm"
        title={`Delete ${deleting ? displayName(deleting) : ''}?`}
        description="This permanently removes their account and they are signed out right away. It can’t be undone. To only block sign-in for now, deactivate them instead."
        footer={
          <>
            <Button onClick={() => setDeleting(null)} disabled={busy}>
              Cancel
            </Button>
            <Button variant="danger" icon={Trash2} loading={busy} onClick={confirmDelete}>
              Delete
            </Button>
          </>
        }
      />
    </>
  )
}
