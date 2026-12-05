from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from book_admin.services.blocked_books import blocked_book, blocked_summary
from integrations.metadata import MetadataNotFound, MetadataUnavailable, cached_metadata, lookup_isbn, still_looking
from integrations.shopify.genres import start_store_check, store_guess
from inventory.services import to_isbn13
from staff_api.exceptions import BookBlocked, InvalidIsbn, IsbnNotFound, MetadataServiceUnavailable
from staff_api.permissions import IsStaffRole

INTERNAL = ('lookup_id', 'pending_until')


def _answer(record):
    """The record as sent to the staff page: `pending` is True while slow book sources are still being waited for."""
    out = {k: v for k, v in record.items() if k not in INTERNAL}
    out['pending'] = still_looking(record)
    return out


class IsbnLookupView(APIView):
    """GET /api/staff/isbn/<isbn>/[?refresh=1] -> book details for a scanned or typed ISBN (ISBN-10 is converted).
    `refresh=1` ("Refresh details"): skip the saved lookup and ask the book sources again.

    200 {isbn, title, author, publisher, year, pages, subjects, cover_url, source, fallback, missing, filled, genre, subgenres, language, genre_source, pending}
    genre / subgenres / language: from the store's own Shopify product when it has this ISBN (genre_source 'shopify'), else guessed
    from the book data and matched to the store's genres ('guess'); staff confirm them.
    `pending`: a book source was too slow for this answer and is still waited for; ask IsbnLateDetailsView for what it adds.
    409 {code: 'blocked', blocked: {isbn, title, author, reason}}: on the admin's Blocked books list, nothing is looked up
    400 {code: 'invalid_isbn'} · 404 {code: 'not_found'} · 503 {code: 'service_unavailable'} (retry may work)
    """

    permission_classes = [IsStaffRole]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'isbn_lookup'  # protects the external providers' quota; rate set in settings

    def get(self, request, isbn):
        isbn13 = to_isbn13(isbn)
        if not isbn13:
            raise InvalidIsbn
        blocked = blocked_book(isbn13)
        if blocked:
            raise BookBlocked(blocked_summary(blocked))
        store_check = start_store_check(isbn13)  # Shopify is asked while the book data is looked up
        try:
            record = lookup_isbn(isbn13, refresh=request.query_params.get('refresh') == '1')
            return Response(_answer(store_guess(record, isbn=isbn13, store_check=store_check)))
        except MetadataNotFound:
            raise IsbnNotFound from None
        except MetadataUnavailable:
            raise MetadataServiceUnavailable from None


class IsbnLateDetailsView(APIView):
    """GET /api/staff/isbn/<isbn>/late/ -> the saved lookup again, while the page waits for slow book sources
    (`pending` in the lookup answer). Same fields as IsbnLookupView, the genre guessed from the book data only (the
    store's product was checked by the lookup). No external call. 404 {code: 'not_found'} when nothing is saved."""

    permission_classes = [IsStaffRole]

    def get(self, request, isbn):
        isbn13 = to_isbn13(isbn)
        if not isbn13:
            raise InvalidIsbn
        record = cached_metadata(isbn13)
        if not record:
            raise IsbnNotFound
        return Response(_answer(store_guess(record)))
