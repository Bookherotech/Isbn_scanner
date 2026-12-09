"""Admin decisions on a book: edit, approve, reject, approve a waiting-list entry.

Each one runs in a single transaction that locks the rows it changes, so two admins (or an admin and a
staff submission) can never both act on the same book. The duplicate check is the shared one in inventory.services.
"""

import logging
from contextlib import ExitStack, contextmanager

from django.db import transaction
from django.utils import timezone

from book_admin.exceptions import BookNotFound, DuplicateSameShelf, InvalidState, NotReady, ReviewBusy
from book_admin.models import ActivityLog, BlockedBook, Notification
from book_admin.services.activity_service import log_activity, notify, quoted
from book_admin.services.flag_service import load_categories, match_flags, needs_review
from inventory.constants import BookStatus
from inventory.models import Book
from inventory.services import DuplicateCheckBusy, duplicate_key, duplicate_key_lock, find_duplicates, match_summary, promote_waiting, to_isbn13
from inventory.services.submission_service import BLOCKED_REASON

logger = logging.getLogger(__name__)

TEXT_FIELDS = ('title', 'author', 'publisher', 'year', 'pages', 'quantity')
IDENTITY_FIELDS = ('title', 'author', 'shelf_id')
NO_PRICE = 'Add the price (AED) before approving: it is the Shopify price.'  # books scanned before the price box have none


def _text(value):
    return '' if value is None else str(value)


def _locked(book_id):
    """The book row, locked for this transaction (404 if it is gone)."""
    book = Book.objects.select_for_update().select_related('shelf').filter(pk=book_id).first()
    if book is None:
        raise BookNotFound
    return book


@contextmanager
def _key_locks(*keys):
    """The per-book locks for several duplicate keys, always taken in the same order (no deadlock between two admins)."""
    with ExitStack() as stack:
        for key in sorted(set(keys)):
            stack.enter_context(duplicate_key_lock(key))
        yield


def _recheck_waiters(book, why):
    """Entries waiting behind `book`, after it was rejected or its title, author or shelf changed.

    Each one runs the duplicate check again (oldest first): it waits behind the copy that is active now,
    or, when no copy is left, the first one becomes pending and the others wait behind it.
    Call inside the transaction, with the per-book lock of the old key held.
    """
    waiters = (
        Book.objects.select_for_update().select_related('shelf')
        .filter(status=BookStatus.WAITING, linked_item=book).exclude(pk=book.pk).order_by('id')
    )
    now = timezone.now()
    for entry in waiters:
        dup = find_duplicates(entry.title, entry.author, entry.shelf_id, exclude_id=entry.id, lock=True)
        # Another waiting entry is no copy to wait behind (the others still point at `book`): this one goes first.
        if dup.primary and dup.primary.status != BookStatus.WAITING:
            moved = dup.primary.id != book.id
            ready = dup.primary.status == BookStatus.OUT_OF_STOCK
            entry.linked_item, entry.match = dup.primary, match_summary(dup.primary)
            entry.waiting_ready_at = (entry.waiting_ready_at or now) if ready else None
            entry.save()
            if moved:
                log_activity(action='Waiting list updated', kind=ActivityLog.Kind.WAITING, target=quoted(entry), book=entry, result=ActivityLog.Result.INFO,
                             actor_type=ActivityLog.ActorType.SYSTEM, detail=f'{why} · now waits behind {dup.primary.shelf.code}')
        else:
            entry.status, entry.linked_item, entry.match, entry.waiting_ready_at = BookStatus.PENDING, None, None, None
            entry.save()
            log_activity(action='Moved to pending', kind=ActivityLog.Kind.WAITING, target=quoted(entry), book=entry, result=ActivityLog.Result.INFO,
                         actor_type=ActivityLog.ActorType.SYSTEM, detail=f'{why} · no other copy, ready for review')


def update_book(book_id, data, admin=None):
    """Apply an admin edit (already validated) -> (outcome, match, changes, book).

    Changing title, author or shelf of a pending / waiting entry runs the duplicate check again:
      same shelf as an active copy -> refused; other shelf -> a pending entry moves to the waiting list;
      no other copy any more -> a waiting entry moves back to pending.
    Entries waiting behind this book are checked again too (they may now wait behind another copy, or become pending).
    """
    current = Book.objects.select_related('shelf').filter(pk=book_id).first()
    if current is None:
        raise BookNotFound
    shelf = data.get('shelf_id', current.shelf)
    key = duplicate_key(data.get('title', current.title), data.get('author', current.author))
    try:
        with _key_locks(key, current.duplicate_key), transaction.atomic():
            book = _locked(book_id)
            if book.status not in (BookStatus.PENDING, BookStatus.WAITING):
                raise InvalidState('Only pending or waiting-list books can be edited.')

            photo = data.get('cover_photo')  # a new file, '' = remove, None = unchanged
            new = {k: v for k, v in data.items() if k not in ('shelf_id', 'cover_photo')}
            changes = [k for k, v in new.items() if _text(getattr(book, k)) != _text(v)]
            if 'shelf_id' in data and data['shelf_id'].id != book.shelf_id:
                changes.append('shelf_id')
            for field in new:
                setattr(book, field, new[field])
            if photo or (photo == '' and book.cover_photo):
                book.cover_photo = photo  # a new file is written to MEDIA_ROOT when the row is saved
                changes.append('photo')
            book.shelf = shelf

            outcome, match = 'saved', None
            if any(c in IDENTITY_FIELDS for c in changes):
                book.duplicate_key = duplicate_key(book.title, book.author)
                dup = find_duplicates(book.title, book.author, shelf.id, exclude_id=book.id, lock=True)
                if dup.same_shelf:
                    found = match_summary(dup.same_shelf)
                    raise DuplicateSameShelf(f'Already added on Shelf {found["shelf_id"]} with quantity {found["quantity"]}.', match=found)
                if dup.primary and dup.primary.id == book.id:  # only its own waiting entries match: there is no other copy
                    dup.primary = None
                if book.status == BookStatus.PENDING and (not dup.primary or dup.primary.status == BookStatus.OUT_OF_STOCK):
                    book.linked_item = dup.primary  # none, or the sold-out copy this one now replaces
                elif dup.primary and book.status == BookStatus.PENDING:
                    outcome, match = 'moved_to_waiting', match_summary(dup.primary)
                    book.status, book.linked_item = BookStatus.WAITING, dup.primary
                    book.match = match
                    book.waiting_ready_at = timezone.now() if dup.primary.status == BookStatus.OUT_OF_STOCK else None
                elif dup.primary and dup.primary.id != book.linked_item_id:  # a waiting entry now waits behind a different copy
                    book.linked_item, book.match = dup.primary, match_summary(dup.primary)
                    book.waiting_ready_at = timezone.now() if dup.primary.status == BookStatus.OUT_OF_STOCK else None
                elif not dup.primary and book.status == BookStatus.WAITING and not (book.match or {}).get('shopify'):  # a Shopify wait stays
                    outcome = 'moved_to_pending'
                    book.status, book.linked_item, book.match, book.waiting_ready_at = BookStatus.PENDING, None, None, None
            if changes:
                book.save()
                names = {'shelf_id': 'shelf', 'quantity': 'quantity', 'isbn': 'ISBN', 'photo': 'photo', 'subgenres': 'categories'}
                log_activity(action='Edited', kind=ActivityLog.Kind.EDIT, target=quoted(book), actor=admin, book=book, result=ActivityLog.Result.INFO,
                             detail='Updated ' + ', '.join(names.get(c, c) for c in changes))
                if outcome == 'moved_to_waiting':
                    log_activity(action='Waiting list created', kind=ActivityLog.Kind.WAITING, target=quoted(book), book=book, result=ActivityLog.Result.WARNING,
                                 actor_type=ActivityLog.ActorType.SYSTEM, detail=f'{match["shelf_id"]} active · waiting on {book.shelf.code}')
                if any(c in IDENTITY_FIELDS for c in changes):
                    _recheck_waiters(book, f'{quoted(book)} was edited')
    except DuplicateCheckBusy:
        raise ReviewBusy from None
    return outcome, match, changes, book


def _mark_flag_reviewed(book, admin, note):
    book.flag_reviewed_at, book.flag_reviewed_by, book.flag_note = timezone.now(), admin, note[:255]
    log_activity(action='Flag reviewed', kind=ActivityLog.Kind.FLAG, target=quoted(book), detail=note, actor=admin, book=book)


def review_flag(book_id, admin, note=''):
    """An admin marks a held book's content flag as reviewed (it can then be approved without the hold)."""
    with transaction.atomic():
        book = _locked(book_id)
        if not needs_review(book.status, book.flag_reviewed_at, match_flags(book.title, book.subjects, load_categories())):
            raise InvalidState('This book has no content flag waiting for review.')
        _mark_flag_reviewed(book, admin, note.strip() or 'Reviewed — no action needed')
        book.save()
    return book


def _push_to_shopify(book_id):
    """Put a just-approved book on Shopify straight away. Runs once the approval is saved, so a Shopify problem
    never undoes it: the book shows the failure, and the scheduled sync tries again."""
    from integrations.shopify import is_configured, publish_book  # here, not at the top: integrations.shopify imports book_admin.services

    if not is_configured():
        return
    try:
        publish_book(book_id)
    except Exception:
        logger.exception('Could not push book %s to Shopify on approval', book_id)


def approve_book(book_id, admin, push=True):
    """Pending -> live: stock starts at the counted quantity. `push=False` leaves Shopify to the scheduled sync."""
    with transaction.atomic():
        book = _locked(book_id)
        if book.status != BookStatus.PENDING:
            raise InvalidState('Only pending books can be approved.')
        if book.price is None:
            raise InvalidState(NO_PRICE)
        if book.cover_hold:
            raise InvalidState('This book is still on the Covers page. Send it on from there first.')
        replaced = _locked(book.linked_item_id) if book.linked_item_id else None  # a restock: the sold-out copy it replaces
        if replaced is not None and replaced.status == BookStatus.LIVE:
            raise NotReady(f'Current stock on {replaced.shelf.code} has not sold out yet.')
        if needs_review(book.status, book.flag_reviewed_at, match_flags(book.title, book.subjects, load_categories())):
            _mark_flag_reviewed(book, admin, 'Reviewed on approval')  # approving a held book counts as reviewing it
        now = timezone.now()
        book.status = BookStatus.LIVE
        book.stock = book.quantity
        book.approved_by, book.approved_at = admin, now
        if replaced is not None and replaced.status == BookStatus.OUT_OF_STOCK:
            _replace_sold_out(book, replaced, admin, now)
        book.save()
        log_activity(action='Approved', kind=ActivityLog.Kind.APPROVAL, target=quoted(book), detail=f'Shelf {book.shelf.code} · qty {book.quantity}', actor=admin, book=book)
        if book.submitted_by_id:
            notify(type=Notification.Type.APPROVED, title='Approved', body=f'{quoted(book)} is now live (shelf {book.shelf.code}).', recipient=book.submitted_by, book=book)
        if push:
            transaction.on_commit(lambda: _push_to_shopify(book.pk))
    return book


def reject_book(book_id, admin, reason, note=''):
    """Pending / waiting -> rejected by an admin. Entries waiting behind it are checked again (see _recheck_waiters)."""
    current = Book.objects.filter(pk=book_id).only('duplicate_key').first()
    if current is None:
        raise BookNotFound
    try:
        with duplicate_key_lock(current.duplicate_key), transaction.atomic():
            return _reject(book_id, admin, reason, note)
    except DuplicateCheckBusy:
        raise ReviewBusy from None


def _reject(book_id, admin, reason, note):
    book = _locked(book_id)
    if book.status not in (BookStatus.PENDING, BookStatus.WAITING):
        raise InvalidState('This entry can no longer be rejected.')
    book.status = BookStatus.REJECTED
    book.auto_rejected = False
    book.rejected_by, book.rejected_at = admin, timezone.now()
    book.reject_reason, book.reject_note = reason, note
    book.save()
    log_activity(action='Rejected', kind=ActivityLog.Kind.REJECTION, target=quoted(book), detail=reason, actor=admin, book=book, result=ActivityLog.Result.ERROR)
    if book.submitted_by_id:
        notify(type=Notification.Type.REJECTED, title='Rejected', body=f'{quoted(book)} was rejected: {reason.lower()}.', recipient=book.submitted_by, book=book, push=False)
    _recheck_waiters(book, f'Shelf {book.shelf.code} rejected')
    sold_out = Book.objects.select_for_update().filter(pk=book.linked_item_id, status=BookStatus.OUT_OF_STOCK).first() if book.linked_item_id else None
    if sold_out is not None:
        promote_waiting(sold_out)  # the next entry waiting for that sold-out copy takes its place
    return book


def block_book(book_id, admin, reason=''):
    """"Block" on the review page: the pending / waiting entry is rejected (reason "Blocked book", `reason` as the note)
    and its ISBN goes on the Blocked books list, in one transaction. From then on staff scanning that ISBN are refused,
    and a submission of it is saved as auto-rejected. The list entry copies the book's details. -> (book, blocked)"""
    current = Book.objects.filter(pk=book_id).only('duplicate_key', 'isbn').first()
    if current is None:
        raise BookNotFound
    if not to_isbn13(current.isbn):
        raise InvalidState('This book has no valid ISBN, so it cannot be blocked. Reject it instead.')
    try:
        with duplicate_key_lock(current.duplicate_key), transaction.atomic():
            book = _reject(book_id, admin, BLOCKED_REASON, reason)
            isbn = to_isbn13(book.isbn)
            blocked = BlockedBook.objects.filter(isbn=isbn).first()
            if blocked is None:
                blocked = BlockedBook.objects.create(isbn=isbn, title=book.title[:255], author=book.author[:255], publisher=book.publisher[:255], year=book.year,
                                                     cover_url=book.cover_url, reason=reason, added_by=admin)
                log_activity(action='Blocked book', kind=ActivityLog.Kind.REJECTION, target=book.title or isbn, actor=admin, result=ActivityLog.Result.WARNING,
                             detail=f'ISBN {isbn} · rejected when scanned' + (f' · {reason}' if reason else ''))
            return book, blocked
    except DuplicateCheckBusy:
        raise ReviewBusy from None


def delete_submission(book_id, user):
    """A staff member takes back their own pending / waiting submission (a book scanned by mistake): the entry is
    removed, so it never reaches the admin's review, Waiting list or Covers page. Entries waiting behind it are checked
    again, as after a rejection. Reviewed entries (live, rejected...) cannot be deleted."""
    current = Book.objects.filter(pk=book_id, submitted_by=user).only('duplicate_key').first()
    if current is None:
        raise BookNotFound
    try:
        with duplicate_key_lock(current.duplicate_key), transaction.atomic():
            book = _locked(book_id)
            if book.submitted_by_id != user.id:
                raise BookNotFound
            if book.status not in (BookStatus.PENDING, BookStatus.WAITING):
                raise InvalidState('Only pending or waiting submissions can be deleted: an admin already reviewed this one.')
            book.status = BookStatus.CLOSED  # out of the duplicate check while the entries behind it are checked again
            book.save(update_fields=['status'])
            _recheck_waiters(book, f'Shelf {book.shelf.code} submission deleted')
            sold_out = Book.objects.select_for_update().filter(pk=book.linked_item_id, status=BookStatus.OUT_OF_STOCK).first() if book.linked_item_id else None
            if sold_out is not None:
                promote_waiting(sold_out)  # it was the restock of a sold-out copy: the next entry waiting takes its place
            log_activity(action='Submission deleted', kind=ActivityLog.Kind.SUBMISSION, target=quoted(book), actor=user, result=ActivityLog.Result.INFO,
                         detail=f'Scanned by mistake · shelf {book.shelf.code} · qty {book.quantity} · ISBN {book.isbn}')
            Notification.objects.filter(book=book).delete()  # admin alerts about this entry would point at nothing
            photo = book.cover_photo.name
            book.delete()
            if photo:
                transaction.on_commit(lambda: _delete_photo(photo))
    except DuplicateCheckBusy:
        raise ReviewBusy from None


def _delete_photo(name):
    """The staff photo of a deleted submission, unless another entry uses the same file."""
    if Book.objects.filter(cover_photo=name).exists():
        return
    try:
        Book._meta.get_field('cover_photo').storage.delete(name)
    except OSError:
        logger.warning('Could not delete the photo %s of a deleted submission', name)


def _replace_sold_out(entry, sold_out, admin, now):
    """`entry` is going live in place of `sold_out`: that one closes, `entry` takes over its Shopify product (a deleted
    one is replaced on the next push) and the entries waiting behind it now wait behind `entry`. The caller saves `entry`."""
    restock = sold_out.shelf_id == entry.shelf_id  # new copies counted on the same shelf
    sold_out.status, sold_out.closed_at = BookStatus.CLOSED, now
    sold_out.closed_reason = f'Sold out — restocked on {entry.shelf.code}' if restock else f'Sold out — active shelf switched to {entry.shelf.code}'
    sold_out.save()
    entry.product_id, entry.previous_shelf = sold_out.product_id, sold_out.shelf
    entry.sync_status, entry.last_sync_at = sold_out.sync_status, sold_out.last_sync_at
    Book.objects.filter(status=BookStatus.WAITING, linked_item=sold_out).exclude(pk=entry.pk).update(linked_item=entry, waiting_ready_at=None)
    if not restock:
        log_activity(action='Active shelf switched', kind=ActivityLog.Kind.SHELF, target=quoted(entry), detail=f'{sold_out.shelf.code} closed → {entry.shelf.code} active', actor=admin, book=entry)


def approve_waiting_entry(entry_id, admin):
    """The entry it waits behind sold out: that entry closes, this one goes live on the same product,
    and any other entries waiting behind the old one now wait behind this one."""
    with transaction.atomic():
        entry = _locked(entry_id)
        if entry.status != BookStatus.WAITING or entry.linked_item_id is None:
            raise InvalidState('This waiting-list entry is no longer open.')
        if entry.price is None:
            raise InvalidState(NO_PRICE)
        if entry.cover_hold:
            raise InvalidState('This book is still on the Covers page. Send it on from there first.')
        primary = _locked(entry.linked_item_id)
        if primary.status != BookStatus.OUT_OF_STOCK:
            left = primary.stock if primary.stock is not None else primary.quantity
            raise NotReady(f'Current stock on {primary.shelf.code} has not sold out yet ({left} left).')

        if needs_review(entry.status, entry.flag_reviewed_at, match_flags(entry.title, entry.subjects, load_categories())):
            _mark_flag_reviewed(entry, admin, 'Reviewed on approval')  # same as a normal approval

        now = timezone.now()
        entry.status, entry.stock = BookStatus.LIVE, entry.quantity
        entry.approved_by, entry.approved_at = admin, now
        entry.waiting_ready_at = entry.waiting_ready_at or now
        log_activity(action='Approved waiting entry', kind=ActivityLog.Kind.APPROVAL, target=quoted(entry), detail=f'Shelf {entry.shelf.code} · qty {entry.quantity}', actor=admin, book=entry)
        _replace_sold_out(entry, primary, admin, now)
        entry.save()
        notify(type=Notification.Type.WAITING_APPROVED, title='Back in stock', audience=Notification.Audience.ALL, book=entry, push=False,
               body=f'{entry.title} is live again on {entry.shelf.code} — {entry.quantity} units added.')
        if entry.submitted_by_id:
            notify(type=Notification.Type.APPROVED, title='Approved', body=f'{quoted(entry)} is now live (shelf {entry.shelf.code}).', recipient=entry.submitted_by, book=entry)
        transaction.on_commit(lambda: _push_to_shopify(entry.pk))
    return entry, primary
