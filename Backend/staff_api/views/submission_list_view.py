from django.db.models import Count
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from book_admin.services.blocked_books import blocked_book
from integrations.metadata import cached_metadata
from integrations.shopify import refresh_copies, store_listing
from inventory.constants import BookSource, BookStatus
from inventory.services import DuplicateCheckBusy, create_submission, normalize_author, normalize_title
from staff_api.exceptions import SubmissionBusy
from staff_api.permissions import IsStaffRole
from staff_api.serializers import SubmissionCreateSerializer, SubmissionSerializer
from staff_api.services import my_submissions

DEFAULT_LIMIT = 12
MAX_LIMIT = 500


class SubmissionListView(APIView):
    """The signed-in staff member's own submissions.

    GET  /api/staff/submissions/?status=all|pending|waiting|live|out_of_stock|rejected|closed&limit=12
         -> {results, count, counts: {all, pending, ...}}   newest first; "Show more" asks for a bigger limit
            (capped at MAX_LIMIT rows)
    POST /api/staff/submissions/ {isbn, title, author, publisher?, year?, pages?, source, subjects?, description?, fetched?, cover_photo?, shelf_id, quantity}
         (fetched may include the first ISBN; cover_photo is a data URL, re-encoded to JPEG)
         -> 201 {result: pending|waiting|rejected, match, ready, blocked, flags, flag_hold, item, key: {title, author}}
            An ISBN on the admin's Blocked books list is saved as auto-rejected; `blocked` is then {reason}, else null.
    """

    permission_classes = [IsStaffRole]

    def get(self, request):
        params = request.query_params
        wanted = params.get('status', 'all')
        if wanted != 'all' and wanted not in BookStatus.values:
            raise ValidationError({'status': f'Must be all or one of: {", ".join(BookStatus.values)}.'})
        try:
            limit = int(params.get('limit', DEFAULT_LIMIT))
        except ValueError:
            raise ValidationError({'limit': 'Must be a number.'}) from None
        if limit < 1:
            raise ValidationError({'limit': 'Must be at least 1.'})
        limit = min(limit, MAX_LIMIT)  # "Show more" can keep asking; at most MAX_LIMIT rows come back

        mine = my_submissions(request.user)
        # One GROUP BY query gives the tab counts and the total.
        counts = dict(mine.order_by().values_list('status').annotate(n=Count('id')))
        counts['all'] = sum(counts.values())

        rows = mine if wanted == 'all' else mine.filter(status=wanted)
        rows = rows.order_by('-submitted_at', '-id')[:limit]
        return Response({
            'results': SubmissionSerializer(rows, many=True, context={'request': request}).data,
            'count': counts.get(wanted, 0),
            'counts': counts,
        })

    def post(self, request):
        serializer = SubmissionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        cover_url = data['cover_url']  # source 'title': the cover of the book picked in the title search
        if data['source'] not in (BookSource.MANUAL, BookSource.TITLE):
            cover_url = (cached_metadata(data['isbn']) or {}).get('cover_url', '')  # from the lookup a moment ago

        blocked = blocked_book(data['isbn'])
        listing = None
        if not blocked:  # what the store has now decides where the entry goes (asked outside the submission's transaction)
            refresh_copies(data['title'], data['author'])
            listing = store_listing(data['isbn'], title=data['title'], author=data['author'])  # None: Shopify could not be reached
        shopify_listed, shopify_match = listing or (False, None)
        try:
            outcome = create_submission(
                user=request.user, shelf=data['shelf_id'], isbn=data['isbn'], title=data['title'], author=data['author'],
                publisher=data['publisher'], year=data['year'], pages=data['pages'], format=data['format'], dimensions=data['dimensions'], price=data['price'], source=data['source'],
                subjects=data['subjects'], fetched=data['fetched'], cover_url=cover_url, cover_photo=data['cover_photo'], description=data['description'],
                genre=data['genre'], subgenres=data['subgenres'], language=data['language'],
                quantity=data['quantity'], shopify_match=shopify_match, shopify_listed=shopify_listed, shopify_checked=listing is not None, blocked=blocked,
            )
        except DuplicateCheckBusy:
            raise SubmissionBusy from None
        item = SubmissionSerializer(outcome.book, context={'request': request}).data
        return Response({
            'result': outcome.result,
            'match': outcome.match,
            'ready': outcome.ready,
            'blocked': {'reason': blocked.reason} if blocked else None,
            'flags': item['flags'],
            'flag_hold': item['flag_hold'],
            'item': item,
            'key': {'title': normalize_title(outcome.book.title), 'author': normalize_author(outcome.book.author)},
        }, status=status.HTTP_201_CREATED)
