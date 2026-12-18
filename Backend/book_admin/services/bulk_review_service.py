"""Approve all / Reject all on the Pending screen, and Approve all / Reject all on the Flags screen: the normal one-book review steps, once per book.

Each book has its own transaction, so one book changing meanwhile only skips that book. The Pending buttons never
include books held by a content flag. A bulk approval sends its books to Shopify in the background once the
response has gone, so the screen does not wait for Shopify; anything not sent there is left to the scheduled sync.
"""

import logging
import threading

from django.db import connections, transaction

from book_admin.exceptions import BookNotFound, InvalidState, ReviewBusy
from book_admin.services.book_queries import filter_books
from book_admin.services.flag_service import overview
from book_admin.services.review_service import approve_book, reject_book
from inventory.constants import BookStatus
from inventory.models import Book

logger = logging.getLogger(__name__)

BULK_LIMIT = 500  # books per request: keeps it well inside the server's request timeout
FILTERS = ('q', 'shelf', 'staff', 'source')  # the Pending screen's filters: "all" means all the books it lists


def _pending_books(filters):
    params = {k: filters.get(k, '') for k in FILTERS}
    return filter_books(Book.objects.all(), {**params, 'status': BookStatus.PENDING, 'hide_held': 'true', 'sort': 'oldest'})


def _review_all(filters, review_one, ids=None):
    pending = _pending_books(filters)
    if ids is not None:  # only the ticked books (still pending and not held); the filters no longer matter
        pending = _pending_books({}).filter(id__in=ids)
    return _review_ids(pending.values_list('id', flat=True)[:BULK_LIMIT], pending.count(), review_one)


def _review_ids(ids, total, review_one):
    done = skipped = 0
    for book_id in ids:
        try:
            review_one(book_id)
            done += 1
        except (BookNotFound, InvalidState, ReviewBusy):
            skipped += 1
    return {'done': done, 'skipped': skipped, 'remaining': max(total - done - skipped, 0)}


def _push_in_background(book_ids):
    """Put the approved books on Shopify one by one. Stops at the first failure (Shopify down or limiting us) rather
    than failing every book; the scheduled sync carries on from there, and also covers a restart cutting this short."""
    from integrations.shopify import is_configured, publish_book  # here, not at the top: integrations.shopify imports book_admin.services
    from integrations.shopify.sync import FAILED

    def work():
        try:
            for book_id in book_ids:
                if publish_book(book_id) is None and Book.objects.filter(pk=book_id, sync_status=FAILED).exists():
                    return
        except Exception:
            logger.exception('Approve all: could not push books to Shopify')
        finally:
            connections.close_all()

    if is_configured():
        threading.Thread(target=work, daemon=True, name='shopify-approve-all').start()


def _clean_ids(ids):
    if ids is None:
        return None
    return [i for i in ids if isinstance(i, int) and not isinstance(i, bool)] if isinstance(ids, list) else []


def approve_all(filters, admin):
    """-> {done, skipped, remaining}. With `ids` (the books ticked on the Pending screen) only those are approved."""
    ids = _clean_ids(filters.get('ids'))
    approved = []

    def approve(book_id):
        approve_book(book_id, admin, push=False)
        approved.append(book_id)

    result = _review_all(filters, approve, ids)
    if approved:
        transaction.on_commit(lambda: _push_in_background(approved))
    return result


def reject_all(filters, admin, reason, note=''):
    """-> {done, skipped, remaining}"""
    return _review_all(filters, lambda book_id: reject_book(book_id, admin, reason, note))


def approve_all_flagged(category, admin, ids=None):
    """Approve the Flags screen's "Needs review" books that can be approved now: pending, and not on the Covers page.
    All of them (one category's, with a category id), or only the `ids` ticked. Approving a held book counts as
    reviewing its flag. Waiting entries are left alone: they have nothing to approve yet. -> {done, skipped, remaining}"""
    ids = _clean_ids(ids)
    data = overview()
    held = [i for i in data['review'] if not category or any(f['id'] == int(category) for f in data['flags'][i])]
    if ids is not None:
        held = [i for i in held if i in set(ids)]
    ready = Book.objects.filter(id__in=held, status=BookStatus.PENDING, cover_hold=False).order_by('submitted_at', 'id')
    approved = []

    def approve(book_id):
        approve_book(book_id, admin, push=False)
        approved.append(book_id)

    result = _review_ids(ready.values_list('id', flat=True)[:BULK_LIMIT], ready.count(), approve)
    if approved:
        transaction.on_commit(lambda: _push_in_background(approved))
    return result


def reject_all_flagged(category, admin, reason, note=''):
    """Every book in the Flags screen's "Needs review" list (only one category's, with a category id). -> {done, skipped, remaining}"""
    data = overview()
    ids = [i for i in data['review'] if not category or any(f['id'] == int(category) for f in data['flags'][i])]
    return _review_ids(ids[:BULK_LIMIT], len(ids), lambda book_id: reject_book(book_id, admin, reason, note))
