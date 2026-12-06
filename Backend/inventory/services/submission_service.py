"""Creating a book submission (the shared book-creation logic; port of submitBook in the prototype's mockApi.js)."""

from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from inventory.constants import BookSource, BookStatus
from inventory.models import Book
from inventory.services.cover_cache import cache_cover_soon
from inventory.services.restock import promote_waiting
from inventory.services.duplicate_check import find_duplicates, match_summary
from inventory.services.locks import duplicate_key_lock
from inventory.services.normalize import duplicate_key

METADATA_FIELDS = ('title', 'author', 'publisher', 'year', 'pages')
SAME_SHELF_REASON = 'Duplicate — same shelf'
BLOCKED_REASON = 'Blocked book'  # the ISBN is on the admin's Blocked books list

PENDING = 'pending'
WAITING = 'waiting'
REJECTED = 'rejected'


@dataclass
class SubmissionResult:
    result: str  # 'pending' | 'waiting' | 'rejected'
    book: Book
    match: dict | None = None
    ready: bool = False  # waiting entry whose primary is already sold out: the admin can approve it right away


def _text(value):
    return '' if value is None else str(value)


def create_submission(*, user, shelf, isbn, title, author, publisher='', year=None, pages=None, format='', dimensions='', price=None,  # noqa: A002 - the book's format
                      source=BookSource.MANUAL, subjects=None, fetched=None, cover_url='', cover_photo=None, description='', genre='', subgenres=None, language='', quantity,
                      shopify_match=None, shopify_listed=False, shopify_checked=False, blocked=None):
    """Save one submission and apply the duplicate rule, all in one transaction.

    Arguments are already validated (see staff_api SubmissionCreateSerializer).
    `fetched` may carry 'isbn': the ISBN first scanned/typed, so a corrected ISBN counts as an edit.
    `cover_photo`: a cleaned image file (see cover_photo.clean_cover_photo) or None.
    `shopify_listed`, `shopify_match`: integrations.shopify.shopify_listing(isbn), asked before (never inside the
    transaction): whether the store has a product for this ISBN, and the match to wait behind when it has units.
    `shopify_checked`: the store answered that question (False when Shopify could not be reached: in_store stays unknown).
    `blocked`: the admin's BlockedBook for this ISBN, if any: the entry is saved as auto-rejected (its reason as the note).
    A book that is new to the store (or whose product was deleted) starts on the admin Covers page (cover_hold): it joins
    Pending / Waiting list once the admin sends it on. A book the store already has skips Covers:
      - with stock       -> Waiting list; it moves to Pending when that stock sells out
      - with no stock    -> straight to Pending (approving it replaces BookHero's sold-out entry, if there is one)
    Raises DuplicateCheckBusy if another submission of the same book holds the lock for too long.
    """
    values = {'title': title, 'author': author, 'publisher': publisher, 'year': year, 'pages': pages}
    edited_fields = [k for k in METADATA_FIELDS if _text(fetched.get(k)) != _text(values[k])] if fetched else []
    missing_fields = [k for k in METADATA_FIELDS if _text(fetched.get(k)) == ''] if fetched else []
    if fetched and fetched.get('isbn') and fetched['isbn'] != isbn:
        edited_fields.append('isbn')
    if fetched and cover_photo:
        edited_fields.append('photo')  # a found book whose cover staff replaced (manual entries never show "Edited")
    now = timezone.now()

    book = Book(
        isbn=isbn, title=title, author=author, publisher=publisher, year=year, pages=pages, format=format, dimensions=dimensions, price=price,
        source=source, subjects=subjects or [], cover_url=cover_url, fetched=fetched, description=description, genre=genre, subgenres=subgenres or [], language=language,
        edited_fields=edited_fields, missing_fields=missing_fields, duplicate_key=duplicate_key(title, author),
        shelf=shelf, quantity=quantity, submitted_by=user, submitted_at=now, cover_hold=True,  # rejected below: not held
    )
    if cover_photo:
        book.cover_photo = cover_photo  # written to MEDIA_ROOT when the row is saved

    # The per-book lock is held until after the commit, so the next submission of the same book sees this one.
    with duplicate_key_lock(book.duplicate_key), transaction.atomic():
        dup = find_duplicates(title, author, shelf.id, lock=True)  # also locks the matching rows against admin edits

        if blocked is not None:
            book.status = BookStatus.REJECTED
            book.auto_rejected = True
            book.rejected_at = now
            book.reject_reason = BLOCKED_REASON
            book.reject_note = blocked.reason
            book.cover_hold = False
            book.save()
            outcome = SubmissionResult(REJECTED, book)
        elif dup.same_shelf:
            match = match_summary(dup.same_shelf)
            book.status = BookStatus.REJECTED
            book.auto_rejected = True
            book.rejected_at = now
            book.reject_reason = SAME_SHELF_REASON
            book.cover_hold = False
            book.match = match
            book.save()
            outcome = SubmissionResult(REJECTED, book, match)
        else:
            primary = dup.primary
            if primary is not None and primary.status == BookStatus.OUT_OF_STOCK:
                primary = promote_waiting(primary) or primary  # someone already waiting for it goes first
            in_store = shopify_listed or bool(shopify_match) or any(
                b.status == BookStatus.LIVE or (b.status == BookStatus.OUT_OF_STOCK and b.sync_status != 'deleted') for b in dup.matches)
            book.cover_hold = not in_store
            book.in_store = in_store  # the admin sees "On Shopify" / "Not on Shopify" in Pending
            book.store_checked_at = now if (in_store or shopify_checked) else None
            if shopify_match and (primary is None or primary.status == BookStatus.OUT_OF_STOCK):
                book.status = BookStatus.WAITING
                book.match = shopify_match
                book.save()
                outcome = SubmissionResult(WAITING, book, shopify_match)
            elif primary is not None and primary.status == BookStatus.OUT_OF_STOCK:  # nothing to wait for: this one replaces it
                book.status = BookStatus.PENDING
                book.linked_item = primary
                book.save()
                outcome = SubmissionResult(PENDING, book, match_summary(primary))
            elif primary is not None:
                match = match_summary(primary)
                book.status = BookStatus.WAITING
                book.linked_item = primary
                book.match = match
                book.save()
                outcome = SubmissionResult(WAITING, book, match)
            else:
                book.status = BookStatus.PENDING
                book.save()
                outcome = SubmissionResult(PENDING, book)

        if not book.cover_photo:
            transaction.on_commit(lambda: cache_cover_soon(book.pk))

        # Hook: activity-log entries ("Submitted", "Auto-rejected", "Waiting list created") and admin
        # notifications go here once the team agrees on the activity_logs / notifications owner.

    return outcome
