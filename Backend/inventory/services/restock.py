"""When the copy in the store has no stock left, the entry waiting behind it moves to Pending by itself.

A pending entry with a `linked_item` is that restock: approving it takes over the sold-out entry's Shopify product
and closes it (see book_admin.services.review_service.approve_book). Only one per sold-out entry at a time, so two
approvals can never overwrite each other's stock; the other waiting entries wait behind it.
"""

from inventory.constants import BookStatus
from inventory.models import Book
from inventory.services.duplicate_check import match_summary


def promote_waiting(sold_out):
    """The oldest entry waiting behind `sold_out` moves to Pending, the others now wait behind that one. A deleted
    product means a new one will be made, so the entry goes through the Covers page first. -> the entry, or None when
    nothing waits or one is pending already. Call inside a transaction."""
    if Book.objects.filter(status=BookStatus.PENDING, linked_item=sold_out).exists():
        return None
    waiters = list(Book.objects.select_for_update(of=('self',)).select_related('shelf')
                   .filter(status=BookStatus.WAITING, linked_item=sold_out).order_by('submitted_at', 'id'))
    if not waiters:
        return None
    first, others = waiters[0], waiters[1:]
    first.status, first.match, first.waiting_ready_at = BookStatus.PENDING, None, None
    if sold_out.sync_status == 'deleted':
        first.cover_hold = True
    first.save()
    if others:
        Book.objects.filter(pk__in=[b.pk for b in others]).update(linked_item=first, match=match_summary(first), waiting_ready_at=None)
    return first
