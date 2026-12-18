"""Whether the Shopify store already has a pending book, for entries submitted before this was recorded (or when
Shopify could not be reached at the submit). Asked in the background when Pending or the review page shows them; the
next refresh of the page shows "On Shopify" / "Not on Shopify"."""

import logging
import threading

from django.core.cache import cache
from django.db import connection
from django.utils import timezone

from integrations.shopify import is_configured, store_listing
from inventory.constants import BookStatus
from inventory.models import Book

logger = logging.getLogger(__name__)
LOCK_SECONDS = 5 * 60  # one try per book every 5 minutes (Shopify down: asked again later)
TIMEOUT_SECONDS = 10


def store_known(book):
    """True when it is known whether the store has this book (see BookSerializer.get_store_status)."""
    return book.store_checked_at is not None or book.in_store or bool(book.product_id)


def check_store_soon(books):
    """Ask Shopify, in a thread of its own, about the pending books whose store status is not known yet."""
    if not is_configured():
        return
    todo = [(b.pk, b.isbn, b.title, b.author) for b in books if b.status == BookStatus.PENDING and not store_known(b) and cache.add(f'store-check:{b.pk}', 1, LOCK_SECONDS)]
    if not todo:
        return

    def work():
        try:
            for pk, isbn, title, author in todo:
                listing = store_listing(isbn, timeout=TIMEOUT_SECONDS, title=title, author=author)
                if listing is None:
                    continue  # unknown still: asked again after LOCK_SECONDS
                listed, match = listing
                Book.objects.filter(pk=pk, store_checked_at__isnull=True).update(in_store=bool(listed or match), store_checked_at=timezone.now())
        except Exception:
            logger.exception('Checking the Shopify store for pending books failed')
        finally:
            connection.close()  # this thread's own database connection

    threading.Thread(target=work, daemon=True, name='store-check').start()
