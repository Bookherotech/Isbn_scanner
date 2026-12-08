from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from integrations.metadata import MetadataUnavailable, search_books
from integrations.shopify.genres import store_guess
from staff_api.exceptions import MetadataServiceUnavailable, TitleTooShort
from staff_api.permissions import IsStaffRole

MIN_TITLE = 3
MAX_TEXT = 200


class BookSearchView(APIView):
    """GET /api/staff/book-search/?title=&author=&deep=1 -> {results: [{title, author, publisher, year, pages, subjects, cover_url,
    description, language, format?, dimensions?, source, edition_isbn, genre, subgenres, ages}]}

    Suggestions while staff type a book in by hand (or fill fields the ISBN lookup did not have): Google Books.
    deep=1 ("Search by title" when the ISBN found nothing): ISBNdb too, when its key is set.
    `edition_isbn` is the found edition's ISBN, only a hint: the scanned ISBN is always the one kept.
    400 {code: 'title_too_short'} · 503 {code: 'service_unavailable'}
    """

    permission_classes = [IsStaffRole]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'book_search'  # rate set in settings; protects the Google Books daily quota

    def get(self, request):
        title = request.query_params.get('title', '').strip()[:MAX_TEXT]
        author = request.query_params.get('author', '').strip()[:MAX_TEXT]
        if len(title) < MIN_TITLE:
            raise TitleTooShort
        try:
            deep = request.query_params.get('deep') in ('1', 'true')
            results = [store_guess(r) for r in search_books(title, author, deep=deep)]  # a guessed genre each (no ISBN: never from a Shopify product)
            return Response({'results': results})
        except MetadataUnavailable:
            raise MetadataServiceUnavailable from None
