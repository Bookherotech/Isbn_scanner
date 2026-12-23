"""Keeping BookHero and Shopify in step. `run_sync` is the scheduled job; each step is also safe to call on its own.

1. Publish: live books that are not on Shopify yet (or whose stock was never pushed) get a product and their
   counted quantity. A book whose ISBN is already a barcode or SKU of a store product with the status new products get
   (SHOPIFY_PRODUCT_STATUS) is linked to that product, not duplicated; with DRAFT an ACTIVE product is never touched
   (a new draft is made). See products.product_for_book.
   A waiting-list entry approved onto an existing product pushes its new quantity.
2. Stock check: Shopify's 'available' count is read back. 0 -> out of stock (the oldest waiting-list entry moves to
   Pending, everyone is notified); back above 0 (restocked in Shopify) -> live again, and a restock still pending goes
   back to waiting. A product deleted in Shopify -> out of stock with sync status 'deleted' (shown as "Deleted on
   Shopify"); it is not checked again, and the entry moved to Pending goes through the Covers page, as a new product
   is made for it. A product not stocked at our location is left as it is,
   admins are told once, and it is checked again on every run.
   Waiting-list entries waiting on the store's own stock (the ISBN had units on Shopify when it was scanned, see
   inventory.services.submission_service) move to Pending for approval once every copy is at 0 (release_shopify_waits).
3. Reminders: books still out of stock after AppSettings.reminder_after_hours get one more notification.
4. Images: a staff photo or our copy of the cover replaces the product's images (also on the store's own products
   linked by ISBN). A photo (staff, or dropped on the admin Covers page) always does; without one, a product that already
   has an image keeps it, and our cover copy only goes on a product with none.
   A product linked on approval also gets the book's description (when the book has one).
5. Price: the book's AED price (typed by staff / an admin) is the variant price of a new product, and replaces the
   price of a product it is linked or pushed to; a book without a price leaves the product's price alone.
6. Sales channels: once a book is on Shopify, its product is switched on for the channels in
   SHOPIFY_SALES_CHANNELS (empty = none). Once per product: a channel an admin switches off later stays off.

Shopify is never called inside a database transaction, so a slow API never holds row locks.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from book_admin.models import ActivityLog, AppSettings, Notification
from book_admin.services.activity_service import log_activity, notify, quoted
from inventory.constants import BookStatus
from inventory.models import Book
from inventory.services import duplicate_key, match_summary, promote_waiting
from integrations.shopify.category import set_book_category
from integrations.shopify.client import is_configured
from integrations.shopify.exceptions import ProductGone, ShopifyError, ShopifyNotConfigured
from integrations.shopify.products import (
    BOOKHERO_TAG, SCAN_TIMEOUT_SECONDS, add_tags, attach_image, available_stock, book_copies, book_tags, create_product, detach_images, ensure_shelf_definition, inventory_item_of, numeric_id,
    product_for_book, product_gid, product_media, product_tags, publish_to_channels, remove_tags, sales_channels, set_available, set_description, set_shelf_location, shop_info,
)

logger = logging.getLogger(__name__)

PUBLISH_BATCH = 25  # books put on Shopify per run; the rest follow on the next runs
IMAGE_BATCH = 10  # images uploaded per run
CHANNEL_BATCH = 25  # products switched on for the sales channels per run
STOCK_STATUSES = (BookStatus.LIVE, BookStatus.OUT_OF_STOCK)
SYNCED, SYNCING, FAILED, DELETED = 'synced', 'syncing', 'failed', 'deleted'
NOT_STOCKED = 'The product exists on Shopify but is not stocked at our location, so its stock could not be read.'
CLAIM_SECONDS = 120  # a book left 'syncing' longer than this was abandoned (a crash), so it may be pushed again
RUN_MARGIN = timedelta(seconds=15)  # cron starts on the minute but a run reads the clock seconds later: without this, a run can land just inside the interval and be skipped
K, R, A = ActivityLog.Kind, ActivityLog.Result, ActivityLog.ActorType

# Live books whose stock Shopify does not have yet: never published, failed, or approved after the last push
# (a waiting-list entry copies the old entry's product and sync time when it is approved).
NEEDS_PUSH = Q(product_id='') | Q(sync_status__in=(SYNCING, FAILED)) | Q(last_sync_at__isnull=True) | Q(last_sync_at__lt=F('approved_at'))


def check_connection():
    """Ask Shopify who we are; saves the result on AppSettings. -> {'shop', 'domain', 'location'}. Raises ShopifyError."""
    try:
        info = shop_info()
    except ShopifyError:
        AppSettings.objects.filter(pk=1).update(shopify_connected=False)
        raise
    app = AppSettings.load()
    app.shopify_connected = True
    app.store_domain = app.store_domain or info['domain']
    app.store_location = app.store_location or info['location']
    app.save(update_fields=['shopify_connected', 'store_domain', 'store_location', 'updated_at'])
    return info


def _sync_failed(book, error):
    """Mark the book failed. The log line and the admin notification are sent only the first time it fails."""
    first_time = book.sync_status != FAILED
    Book.objects.filter(pk=book.pk).update(sync_status=FAILED, sync_error=str(error)[:2000], last_sync_at=timezone.now())
    logger.warning('Shopify sync failed for book %s: %s', book.pk, error)
    if first_time:
        log_activity(action='Sync failed', kind=K.SHOPIFY, target=quoted(book), detail=str(error), actor_type=A.SHOPIFY, result=R.ERROR, book=book)
        notify(type=Notification.Type.SYNC_FAILED, title='Shopify sync failed', audience=Notification.Audience.ADMIN, book=book,
               body=f'{quoted(book)} could not be updated on Shopify: {error}')


def _claim(book):
    """Mark the book 'syncing' unless someone else is pushing it or changed it since we read it. -> True if it is ours.

    Approving a book and the scheduled sync can reach the same book together; without this both would create a product.
    """
    now = timezone.now()
    if book.sync_status == SYNCING and book.updated_at > now - timedelta(seconds=CLAIM_SECONDS):
        return False
    same = Book.objects.filter(pk=book.pk, sync_status=book.sync_status, product_id=book.product_id, last_sync_at=book.last_sync_at)
    return same.update(sync_status=SYNCING, updated_at=now) == 1


def update_tags(product, book):
    """Replace the tags of an existing product with the book's current ones (genre, sub-categories, language): the book's
    tags are added and every other old tag is taken off. The 'BookHero' marker stays. A book with no such tags leaves the
    product's tags as they are."""
    tags = book_tags(book)
    if not tags:
        return
    add_tags(product, tags)
    try:
        current = product_tags(product)
    except ShopifyError as error:  # the new tags are on; only the old ones could not be checked, the next push tries again
        logger.warning('Could not read the tags of product %s: %s', product, error)
        return
    keep = {t.lower() for t in (*tags, BOOKHERO_TAG)}
    remove_tags(product, [t for t in current if t.lower() not in keep])


def publish_book(book_id):
    """Put one live book's stock on Shopify (create or link its product first). -> the book, or None if skipped / failed."""
    book = Book.objects.select_related('shelf').filter(pk=book_id, status=BookStatus.LIVE).first()
    if book is None or not _claim(book):
        return None
    quantity = book.stock if book.stock is not None else book.quantity
    try:
        if book.product_id and book.sync_status != DELETED:  # a deleted product cannot be reused: make or find a new one
            set_available(inventory_item_of(book.product_id), quantity)
            update_tags(book.product_id, book)  # e.g. a waiting-list entry: its genre goes on the shared product too, replacing the old ones
            set_shelf_location(book.product_id, book.shelf.code, book.isbn, price=book.price)  # a waiting-list entry may be on another shelf; its price, when set, replaces the product's
            set_book_category(product_gid(book.product_id), book)
            set_description(book.product_id, book)
            product_id, action, detail = book.product_id, 'Stock pushed', f'Shelf {book.shelf.code} · {quantity} available'
        else:
            notes = []
            existing = product_for_book(book, notes)
            if existing:
                gid, item = existing
                set_available(item, quantity)
                update_tags(gid, book)  # the store's own product joins the genre collections too, with the old genre tags replaced
                set_shelf_location(gid, book.shelf.code, book.isbn, price=book.price)  # the book's price, when set, replaces the product's
                set_book_category(gid, book)  # fills only what the store's own product does not have
                set_description(gid, book)  # the book's description replaces the product's (kept when the book has none)
                action = 'Linked to product'
            else:
                ensure_shelf_definition()  # so the new product shows "Shelf location" as a named field
                gid, item = create_product(book, quantity)
                set_book_category(gid, book)  # Print Books category + Genre, Book cover type, Language, Target audience
                action = 'Product created'
            product_id, detail = numeric_id(gid), f'Product {numeric_id(gid)} · {quantity} available'
            if notes:  # why the product was, or was not, the one the ISBN or the title pointed to
                detail += f' · {notes[0]}'
    except ShopifyNotConfigured:
        raise
    except ProductGone as error:
        if book.last_sync_at and book.approved_at and book.last_sync_at >= book.approved_at:  # it was on Shopify and got deleted there
            _mark_deleted(book.pk, timezone.now(), force=True)
        else:  # a waiting-list entry approved onto a product deleted meanwhile: give it a new one
            Book.objects.filter(pk=book.pk).update(sync_status=DELETED)
            return publish_book(book.pk)
        return None
    except ShopifyError as error:
        _sync_failed(book, error)
        return None

    now = timezone.now()
    with transaction.atomic():
        Book.objects.filter(pk=book.pk).update(product_id=product_id, sync_status=SYNCED, sync_error='', last_sync_at=now)
        log_activity(action=action, kind=K.SHOPIFY, target=quoted(book), detail=detail, actor_type=A.SHOPIFY, book=book)
    book.product_id, book.sync_status, book.sync_error, book.last_sync_at = product_id, SYNCED, '', now
    push_image(book)
    publish_channels(book)  # after the image, so the product never shows without it
    return book


def push_image(book):
    """Send the book's photo or cover copy to its Shopify product, once per file, in place of the product's images
    (they are taken off the product, not deleted: they stay in Shopify's Files). -> True if an image was uploaded.

    A photo (taken by staff, or dropped on the admin Covers page) always replaces them. Without one, a product that is
    already in the store with an image keeps it: our copy of the provider cover only goes on a product with no image.

    A problem here never fails the book: stock and product stay synced, and the next run tries again.
    """
    image = book.cover_photo or book.cached_cover
    if not image or not book.product_id or book.shopify_image == image.name:
        return False
    try:
        media = product_media(book.product_id)
        if media is None:
            return False  # gone from Shopify: the stock check marks the book deleted
        old = media['images']
        if old and not book.cover_photo:
            Book.objects.filter(pk=book.pk).update(shopify_image=image.name)  # the store's image stays: do not ask again
            return False
        with image.open('rb') as file:
            raw = file.read()
        attach_image(book.product_id, raw, image.name.rsplit('/', 1)[-1], book.title)
        detach_images(book.product_id, [i['id'] for i in old])  # after the new one is on, so the product is never without one
    except (ShopifyError, OSError) as error:
        logger.warning('Could not send the image of book %s to Shopify: %s', book.pk, error)
        if not ActivityLog.objects.filter(book=book, action='Image not sent').exists():
            log_activity(action='Image not sent', kind=K.SHOPIFY, target=quoted(book), detail=str(error), actor_type=A.SHOPIFY, result=R.WARNING, book=book)
        return False
    Book.objects.filter(pk=book.pk).update(shopify_image=image.name)
    log_activity(action='Image sent', kind=K.SHOPIFY, target=quoted(book), detail=f'Product {book.product_id}', actor_type=A.SHOPIFY, book=book)
    return True


def push_images(limit=IMAGE_BATCH):
    """push_image for books whose photo or cover copy has not been handled yet, newest first. -> how many were uploaded."""
    photo_waiting = ~Q(cover_photo='') & ~Q(shopify_image=F('cover_photo'))
    copy_waiting = Q(cover_photo='') & ~Q(cached_cover='') & ~Q(shopify_image=F('cached_cover'))
    books = Book.objects.filter(photo_waiting | copy_waiting, status__in=STOCK_STATUSES).exclude(product_id='').exclude(NEEDS_PUSH).exclude(sync_status=DELETED)
    return sum(1 for book in books.order_by('-id')[:limit] if push_image(book))


def publish_channels(book):
    """Switch the book's product on for the sales channels in SHOPIFY_SALES_CHANNELS. -> True if it was done now.

    A problem here never fails the book: stock and product stay synced, and the next run tries again.
    """
    if not settings.SHOPIFY_SALES_CHANNELS or not book.product_id or book.shopify_channels == book.product_id:
        return False
    try:
        channels, missing, available = sales_channels()
        if not channels:
            raise ShopifyError(f'None of the channels in SHOPIFY_SALES_CHANNELS are in the store. It has: {", ".join(available) or "none"}.')
        publish_to_channels(book.product_id, channels.values())
    except ShopifyError as error:
        logger.warning('Could not switch on the sales channels of book %s: %s', book.pk, error)
        if not ActivityLog.objects.filter(book=book, action='Sales channels not set').exists():
            log_activity(action='Sales channels not set', kind=K.SHOPIFY, target=quoted(book), detail=str(error), actor_type=A.SHOPIFY, result=R.WARNING, book=book)
        return False
    Book.objects.filter(pk=book.pk).update(shopify_channels=book.product_id)
    book.shopify_channels = book.product_id
    detail = f'Product {book.product_id} · {", ".join(channels)}' + (f' · not in the store: {", ".join(missing)}' if missing else '')
    log_activity(action='Sales channels on', kind=K.SHOPIFY, target=quoted(book), detail=detail, actor_type=A.SHOPIFY, result=R.WARNING if missing else R.SUCCESS, book=book)
    return True


def publish_pending_channels(limit=CHANNEL_BATCH):
    """publish_channels for books on Shopify whose product has not been switched on yet (approved before the channels
    were set up, or a try that failed), newest first. -> how many were done."""
    if not settings.SHOPIFY_SALES_CHANNELS:
        return 0
    books = Book.objects.filter(status__in=STOCK_STATUSES).exclude(product_id='').exclude(NEEDS_PUSH).exclude(sync_status=DELETED).exclude(shopify_channels=F('product_id'))
    return sum(1 for book in books.order_by('-id')[:limit] if publish_channels(book))


def publish_pending(limit=PUBLISH_BATCH):
    """publish_book for live books Shopify does not have yet. -> how many were published.

    Never-tried books go first, then the longest-waiting retries, so a few books that keep failing cannot block new ones.
    """
    order = (F('last_sync_at').asc(nulls_first=True), 'approved_at', 'id')
    ids = list(Book.objects.filter(NEEDS_PUSH, status=BookStatus.LIVE).order_by(*order).values_list('id', flat=True)[:limit])
    return sum(1 for book_id in ids if publish_book(book_id))


def _tell_moved(entry, why):
    """Log and tell admins that a waiting-list entry is now up for approval."""
    where = 'Covers, then Pending' if entry.cover_hold else 'Pending'
    log_activity(action='Moved to pending', kind=K.WAITING, target=quoted(entry), book=entry, result=R.INFO, actor_type=A.SHOPIFY,
                 detail=f'{why} · shelf {entry.shelf.code} now in {where}')
    notify(type=Notification.Type.NEW_SUBMISSION, title='Ready for approval', audience=Notification.Audience.ADMIN, book=entry,
           body=f'{why}: {quoted(entry)} on {entry.shelf.code} moved to {where}.')


def _back_to_waiting(book):
    """`book` has stock again: a restock of it that is still pending goes back to waiting behind it."""
    for entry in Book.objects.select_for_update(of=('self',)).select_related('shelf').filter(status=BookStatus.PENDING, linked_item=book):
        entry.status, entry.match = BookStatus.WAITING, match_summary(book)
        entry.save(update_fields=['status', 'match', 'updated_at'])
        Book.objects.filter(status=BookStatus.WAITING, linked_item=entry).update(linked_item=book, match=match_summary(book))
        log_activity(action='Waiting list updated', kind=K.WAITING, target=quoted(entry), book=entry, result=R.INFO, actor_type=A.SHOPIFY,
                     detail=f'Restocked on Shopify · waits behind {book.shelf.code} again')
    Book.objects.filter(status=BookStatus.WAITING, linked_item=book).update(waiting_ready_at=None)


def refresh_copies(title, author):
    """Before a new scan of this book is judged, read Shopify's stock of BookHero's copies now, in case no webhook or
    run has told us yet that one sold out or was deleted. Does nothing when Shopify is not set up or not reachable."""
    if not is_configured():
        return
    books = list(Book.objects.filter(duplicate_key=duplicate_key(title, author), status__in=STOCK_STATUSES).exclude(product_id='').exclude(NEEDS_PUSH).exclude(sync_status=DELETED))
    if not books:
        return
    try:
        stock = available_stock((b.product_id for b in books), timeout=SCAN_TIMEOUT_SECONDS)
    except ShopifyError as error:
        logger.warning('Could not check the Shopify stock before a scan: %s', error)
        return
    now = timezone.now()
    for book in books:
        if book.product_id not in stock:
            _mark_deleted(book.pk, now)
        elif stock[book.product_id] is not None:
            _apply_stock(book.pk, stock[book.product_id], now)


def _apply_stock(book_id, available, now):
    """Save Shopify's count on one book and handle sold out / restocked. -> 'sold_out' | 'restocked' | None."""
    with transaction.atomic():
        book = Book.objects.select_for_update().select_related('shelf').filter(pk=book_id, status__in=STOCK_STATUSES).first()
        if book is None or Book.objects.filter(NEEDS_PUSH, pk=book_id).exists():  # changed by an admin since we read it
            return None
        change = None
        book.stock, book.sync_status, book.sync_error, book.last_sync_at = available, SYNCED, '', now
        if book.status == BookStatus.LIVE and available == 0:
            change = 'sold_out'
            book.status, book.stock_out_at = BookStatus.OUT_OF_STOCK, now
            moved = promote_waiting(book)
            log_activity(action='Sold out', kind=K.STOCK, target=quoted(book), detail=f'Shelf {book.shelf.code} · 0 left on Shopify', actor_type=A.SHOPIFY, result=R.WARNING, book=book)
            notify(type=Notification.Type.STOCK_OUT, title='Out of stock', audience=Notification.Audience.ALL, book=book,
                   body=f'{book.title} sold out on {book.shelf.code}.' + (' The waiting-list entry moved to Pending.' if moved else ''))
            if moved:
                _tell_moved(moved, f'Sold out on {book.shelf.code}')
        elif book.status == BookStatus.OUT_OF_STOCK and available > 0:
            change = 'restocked'
            book.status, book.stock_out_at = BookStatus.LIVE, None
            _back_to_waiting(book)
            log_activity(action='Restocked', kind=K.STOCK, target=quoted(book), detail=f'Shelf {book.shelf.code} · {available} available on Shopify', actor_type=A.SHOPIFY, book=book)
        book.save(update_fields=['stock', 'status', 'stock_out_at', 'sync_status', 'sync_error', 'last_sync_at', 'updated_at'])
    return change


def _mark_deleted(book_id, now, force=False):
    """The book's product is gone from Shopify: out of stock, sync status 'deleted'. -> True if the book was changed.

    `force` skips the "changed by an admin since we read it" check (publish_book already knows the product is gone).
    """
    with transaction.atomic():
        book = Book.objects.select_for_update().select_related('shelf').filter(pk=book_id, status__in=STOCK_STATUSES).first()
        if book is None or book.sync_status == DELETED or (not force and Book.objects.filter(NEEDS_PUSH, pk=book_id).exists()):
            return False
        was_live = book.status == BookStatus.LIVE
        book.status, book.stock, book.stock_out_at = BookStatus.OUT_OF_STOCK, 0, book.stock_out_at or now
        book.sync_status, book.sync_error, book.last_sync_at = DELETED, 'The product was deleted on Shopify.', now
        book.save(update_fields=['status', 'stock', 'stock_out_at', 'sync_status', 'sync_error', 'last_sync_at', 'updated_at'])
        Book.objects.filter(status=BookStatus.PENDING, linked_item=book).update(cover_hold=True)  # a new product now: Covers first
        moved = promote_waiting(book)
        log_activity(action='Deleted on Shopify', kind=K.SHOPIFY, target=quoted(book), detail=f'Product {book.product_id} · shelf {book.shelf.code}', actor_type=A.SHOPIFY, result=R.WARNING, book=book)
        notify(type=Notification.Type.SYNC_FAILED, title='Deleted on Shopify', audience=Notification.Audience.ADMIN, book=book,
               body=f'{quoted(book)} was deleted on Shopify, so it is now out of stock.' + (' The waiting-list entry is on the Covers page, then Pending.' if moved else ''))
        if moved:
            _tell_moved(moved, f'Deleted on Shopify (shelf {book.shelf.code})')
    return True


def _note_not_stocked(book):
    """The product exists but has no stock level at our location: keep the book as it is and tell admins once.
    The note clears by itself once a later check can read the stock."""
    if book.sync_error == NOT_STOCKED:
        return
    Book.objects.filter(pk=book.pk).update(sync_error=NOT_STOCKED)
    log_activity(action='Not stocked at location', kind=K.SHOPIFY, target=quoted(book), detail=f'Product {book.product_id}', actor_type=A.SHOPIFY, result=R.WARNING, book=book)
    notify(type=Notification.Type.SYNC_FAILED, title='Shopify stock not readable', audience=Notification.Audience.ADMIN, book=book,
           body=f'{quoted(book)} is on Shopify but not stocked at our location, so its stock could not be checked.')


def check_stock():
    """Read Shopify's stock for every live / out-of-stock book. -> {'checked', 'sold_out', 'restocked', 'deleted', 'not_stocked'}."""
    books = list(Book.objects.filter(status__in=STOCK_STATUSES).exclude(NEEDS_PUSH).exclude(sync_status=DELETED).select_related('shelf'))
    stock = available_stock(b.product_id for b in books)
    now = timezone.now()
    counts = {'checked': len(books), 'sold_out': 0, 'restocked': 0, 'deleted': 0, 'not_stocked': 0}
    for book in books:
        if book.product_id not in stock:
            counts['deleted'] += _mark_deleted(book.pk, now)
            continue
        if stock[book.product_id] is None:
            counts['not_stocked'] += 1
            _note_not_stocked(book)
            continue
        change = _apply_stock(book.pk, stock[book.product_id], now)
        if change:
            counts[change] += 1
    return counts


SHOPIFY_WAIT_BATCH = 50  # waiting-on-Shopify entries checked per run
WAIT_CURSOR = 'shopify:wait-cursor'  # the last entry checked, so each run carries on after it


def _store_waits():
    """Waiting-list entries that wait on the store's own Shopify stock (no BookHero entry to wait behind)."""
    return Book.objects.filter(status=BookStatus.WAITING, linked_item__isnull=True, match__shopify=True)


def _release_wait(book_id):
    """Once every Shopify copy of the entry's book is at 0, it moves to Pending for approval and admins are told. Until
    then the units left are kept up to date on the entry. -> True if it moved."""
    entry = _store_waits().filter(pk=book_id).first()
    if entry is None:
        return False
    copies = book_copies(entry.isbn, entry.title, entry.author)
    left = sum(c['available'] for c in copies)
    with transaction.atomic():
        book = Book.objects.select_for_update().select_related('shelf').filter(pk=book_id, status=BookStatus.WAITING, linked_item__isnull=True).first()
        if book is None or not (book.match or {}).get('shopify'):
            return False
        if left > 0:
            if book.match.get('quantity') != left:
                book.match = {**book.match, 'quantity': left}
                book.save(update_fields=['match', 'updated_at'])
            return False
        book.status, book.match, book.waiting_ready_at = BookStatus.PENDING, None, None
        book.cover_hold = book.cover_hold or not copies  # the product was deleted: a new one is made, Covers first
        book.save(update_fields=['status', 'match', 'waiting_ready_at', 'cover_hold', 'updated_at'])
        _tell_moved(book, 'Sold out on Shopify' if copies else 'Deleted on Shopify')
    return True


def release_shopify_waits(limit=SHOPIFY_WAIT_BATCH):
    """Check the next `limit` entries waiting on Shopify stock, going round them all over successive runs (not only the
    oldest ones, which may keep their stock for months). -> how many moved."""
    ids = _store_waits().order_by('id').values_list('id', flat=True)
    last = cache.get(WAIT_CURSOR, 0)
    batch = list(ids.filter(id__gt=last)[:limit])
    if len(batch) < limit:  # the end of the list: on from the start again
        batch += list(ids.filter(id__lte=last)[:limit - len(batch)])
    moved = 0
    for book_id in batch:
        cache.set(WAIT_CURSOR, book_id, None)  # before the check: one that fails must not be first again on every run
        moved += _release_wait(book_id)
    return moved


def release_waits_for_product(product_id):
    """The entries waiting on this product, checked now (Shopify just told us it sold out or was deleted). -> how many moved."""
    ids = list(_store_waits().filter(match__product_id=str(product_id)).values_list('id', flat=True))
    return sum(_release_wait(book_id) for book_id in ids)


def send_reminders():
    """One more notification for each book still out of stock after reminder_after_hours. -> how many were sent."""
    cutoff = timezone.now() - timedelta(hours=AppSettings.load().reminder_after_hours)
    sent = 0
    for book in Book.objects.filter(status=BookStatus.OUT_OF_STOCK, stock_out_at__lte=cutoff).select_related('shelf'):
        if Notification.objects.filter(type=Notification.Type.STOCK_OUT_REMINDER, book=book, created_at__gte=book.stock_out_at).exists():
            continue
        restock = Book.objects.filter(status=BookStatus.PENDING, linked_item=book).exists()
        missing = ' Its Shopify product was deleted.' if book.sync_status == DELETED else ''
        notify(type=Notification.Type.STOCK_OUT_REMINDER, title='Still out of stock', audience=Notification.Audience.ADMIN, book=book,
               body=f'{book.title} ({book.shelf.code}) is still out of stock.{missing}' + (' Approve its new copies in Pending.' if restock else ' Restock it in Shopify.' if not missing else ''))
        sent += 1
    return sent


def run_sync(force=False):
    """The scheduled job: publish, check stock, send reminders. Waits AppSettings.stock_poll_minutes between runs
    unless `force`. -> a summary dict (or {'skipped': reason})."""
    if not is_configured():
        return {'skipped': 'Shopify is not set up in .env'}
    app = AppSettings.load()
    now = timezone.now()
    if not force and app.last_stock_check_at and now - app.last_stock_check_at < timedelta(minutes=app.stock_poll_minutes) - RUN_MARGIN:
        return {'skipped': 'checked less than stock_poll_minutes ago'}
    was_connected = app.shopify_connected
    try:
        check_connection()
        published = publish_pending()
        stock = check_stock()
        released = release_shopify_waits()
    except ShopifyError as error:
        logger.error('Shopify sync failed: %s', error)
        if was_connected:
            log_activity(action='Connection lost', kind=K.SHOPIFY, target='Shopify', detail=str(error), actor_type=A.SHOPIFY, result=R.ERROR)
        AppSettings.objects.filter(pk=1).update(shopify_connected=False)
        return {'error': str(error)}
    reminders = send_reminders()
    images = push_images()
    channels = publish_pending_channels()
    AppSettings.objects.filter(pk=1).update(last_stock_check_at=now)
    if not was_connected:
        log_activity(action='Connected', kind=K.SHOPIFY, target='Shopify', detail=f'Store {AppSettings.load().store_domain}', actor_type=A.SHOPIFY)
    return {'published': published, **stock, 'to_pending': released, 'reminders': reminders, 'images': images, 'channels': channels}
