import re

from rest_framework import serializers

from book_admin.models import ActivityLog
from book_admin.services.flag_service import load_categories, match_flags, needs_review
from book_admin.services.rejection_reasons import REJECTION_REASONS
from book_admin.serializers.activity_serializers import ActivitySerializer
from book_admin.utils import display_name
from integrations.metadata.parsing import clean_description
from integrations.shopify.genres import canonical_genre, canonical_language, canonical_subgenres
from inventory.constants import ShelfStatus
from inventory.models import Book, Shelf
from inventory.services import (
    InvalidCoverPhoto, InvalidPrice, clean_cover_photo, clean_price, duplicate_key, find_duplicates, match_summary, normalize_author, normalize_title, to_isbn13,
)

MAX_QUANTITY = 500


class BookSerializer(serializers.ModelSerializer):
    """One book entry as the admin screens show it.

    Expects a queryset from book_admin.services.book_queryset (every related row joined: no N+1).
    """

    shelf_id = serializers.CharField(source='shelf.code', read_only=True)
    has_photo = serializers.SerializerMethodField()
    previous_shelf_id = serializers.CharField(source='previous_shelf.code', read_only=True, allow_null=True)
    ready = serializers.SerializerMethodField()
    linked = serializers.SerializerMethodField()
    in_store = serializers.SerializerMethodField()
    store_status = serializers.SerializerMethodField()
    submitted_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    rejected_by_name = serializers.SerializerMethodField()
    cover_photo_url = serializers.SerializerMethodField()
    flags = serializers.SerializerMethodField()
    flag_hold = serializers.SerializerMethodField()
    flag_reviewed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Book
        fields = [
            'id', 'isbn', 'title', 'author', 'publisher', 'year', 'pages', 'format', 'dimensions', 'price', 'source', 'subjects', 'genre', 'subgenres', 'language', 'description', 'cover_url', 'cover_photo_url', 'has_photo',
            'fetched', 'edited_fields', 'missing_fields', 'shelf_id', 'previous_shelf_id', 'quantity', 'stock', 'status', 'ready', 'linked', 'match',
            'cover_hold', 'cover_dropped_at', 'in_store', 'store_status', 'submitted_by', 'submitted_by_name', 'submitted_at', 'approved_by', 'approved_by_name', 'approved_at',
            'rejected_by', 'rejected_by_name', 'rejected_at', 'auto_rejected', 'reject_reason', 'reject_note',
            'waiting_ready_at', 'product_id', 'sync_status', 'last_sync_at', 'sync_error',
            'stock_out_at', 'closed_at', 'closed_reason', 'flags', 'flag_hold', 'flag_reviewed_at', 'flag_reviewed_by_name', 'flag_note',
        ]
        read_only_fields = fields

    def to_representation(self, book):
        data = super().to_representation(book)
        if data.get('description'):
            data['description'] = clean_description(data['description'])  # entries saved before descriptions were cleaned
        return data

    def get_has_photo(self, book):
        """A photo taken by staff (or set by an admin), not our copy of the provider cover."""
        return bool(book.cover_photo)

    def get_cover_photo_url(self, book):
        """The staff photo, else our copy of the provider cover."""
        cover = book.cover_photo or book.cached_cover
        if not cover:
            return ''
        request = self.context.get('request')
        return request.build_absolute_uri(cover.url) if request else cover.url

    def get_ready(self, book):
        """A waiting-list entry is ready once the entry it waits behind has sold out."""
        return book.status == 'waiting' and book.linked_item is not None and book.linked_item.status == 'out_of_stock'

    def get_in_store(self, book):
        """The Shopify store already has this book: it had it when staff submitted it, the entry has a product, or it
        replaces an entry whose product is still in the store (approving updates that product instead of creating one)."""
        linked = book.linked_item
        return bool(book.in_store or book.product_id or (book.match or {}).get('shopify')
                    or (linked is not None and linked.product_id and linked.sync_status != 'deleted'))

    def get_store_status(self, book):
        """'on': the Shopify store has this book (see get_in_store) · 'off': it had none when last asked · '': not known
        yet (older entries are asked in the background, see book_admin.services.store_check)."""
        if self.get_in_store(book):
            return 'on'
        return 'off' if book.store_checked_at else ''

    def get_linked(self, book):
        linked = book.linked_item
        if linked is None:
            match = book.match or {}
            if book.status != 'waiting' or not match.get('shopify'):
                return None
            return {  # waits on the store's own Shopify stock (see integrations.shopify.shopify_wait)
                'id': None, 'shelf_id': match.get('shelf_id'), 'status': 'live', 'sync_status': 'synced', 'stock': match.get('quantity'),
                'quantity': match.get('quantity'), 'product_id': match.get('product_id') or '', 'stock_out_at': None, 'shopify': True,
            }
        return {
            'id': linked.id, 'shelf_id': linked.shelf.code, 'status': linked.status, 'sync_status': linked.sync_status, 'stock': linked.stock,
            'quantity': linked.quantity, 'product_id': linked.product_id, 'stock_out_at': linked.stock_out_at,
        }

    def get_submitted_by_name(self, book):
        return display_name(book.submitted_by)

    def get_approved_by_name(self, book):
        return display_name(book.approved_by) if book.approved_at else None

    def get_rejected_by_name(self, book):
        if not book.rejected_at:
            return None
        return 'System' if book.auto_rejected else display_name(book.rejected_by)

    def _flags(self, book):
        """The categories are loaded once per request and shared by every book in it (context is shared by the list's children)."""
        if 'flag_categories' not in self.context:
            self.context['flag_categories'] = load_categories()
        return match_flags(book.title, book.subjects, self.context['flag_categories'])

    def get_flags(self, book):
        return self._flags(book)

    def get_flag_hold(self, book):
        return needs_review(book.status, book.flag_reviewed_at, self._flags(book))

    def get_flag_reviewed_by_name(self, book):
        return display_name(book.flag_reviewed_by) if book.flag_reviewed_at else None


class WaitingEntrySerializer(serializers.ModelSerializer):
    """A waiting-list entry listed under the book it waits behind."""

    shelf_id = serializers.CharField(source='shelf.code', read_only=True)
    submitted_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Book
        fields = ['id', 'shelf_id', 'quantity', 'submitted_by', 'submitted_by_name', 'submitted_at']
        read_only_fields = fields

    def get_submitted_by_name(self, book):
        return display_name(book.submitted_by)


class BookWithWaitingSerializer(BookSerializer):
    """BookSerializer plus the waiting entries behind it. Needs `open_waiting` (see book_admin.services.with_open_waiting)."""

    waiting_entries = serializers.SerializerMethodField()

    class Meta(BookSerializer.Meta):
        fields = [*BookSerializer.Meta.fields, 'waiting_entries']
        read_only_fields = fields

    def get_waiting_entries(self, book):
        return WaitingEntrySerializer(book.open_waiting, many=True).data


class BookDetailSerializer(BookWithWaitingSerializer):
    """The book page: everything above, the shelf history of its Shopify product, and the duplicate check."""

    shelf_history = serializers.SerializerMethodField()
    duplicate_check = serializers.SerializerMethodField()
    activity = serializers.SerializerMethodField()

    class Meta(BookWithWaitingSerializer.Meta):
        fields = [*BookWithWaitingSerializer.Meta.fields, 'shelf_history', 'duplicate_check', 'activity']
        read_only_fields = fields

    def get_shelf_history(self, book):
        if not book.product_id:
            return []
        rows = Book.objects.filter(product_id=book.product_id).select_related('shelf').order_by('approved_at', 'id')
        return [
            {'id': b.id, 'shelf_id': b.shelf.code, 'status': b.status, 'quantity': b.quantity, 'stock': b.stock, 'approved_at': b.approved_at, 'closed_at': b.closed_at}
            for b in rows
        ]

    def get_activity(self, book):
        rows = ActivityLog.objects.filter(book=book).select_related('actor').order_by('-created_at', '-id')[:12]
        return ActivitySerializer(rows, many=True).data

    def get_duplicate_check(self, book):
        dup = find_duplicates(book.title, book.author, book.shelf_id, exclude_id=book.id)
        return {
            'key': {'title': normalize_title(book.title), 'author': normalize_author(book.author)},
            'matches': [match_summary(m) for m in dup.matches],  # find_duplicates joins each match's shelf
        }


def _optional_number(value, pattern, message):
    """'' / None -> None; '2018' or 2018 -> 2018; anything else -> a validation error."""
    text = '' if value is None else str(value).strip()
    if text == '':
        return None
    if not re.fullmatch(pattern, text):
        raise serializers.ValidationError(message)
    return int(text)


class BookUpdateSerializer(serializers.Serializer):
    """PATCH /books/<id>/ body: any of the fields the review screen edits. Pass the book as context['book'].

    cover_photo: a new photo as a data URL ('data:image/jpeg;base64,...'), or '' to remove the photo.
    """

    isbn = serializers.CharField(max_length=17)
    cover_photo = serializers.CharField(allow_blank=True, trim_whitespace=True)
    title = serializers.CharField(max_length=255, error_messages={'blank': 'Title is required.'})
    author = serializers.CharField(max_length=255, error_messages={'blank': 'Author is required.'})
    publisher = serializers.CharField(max_length=255, allow_blank=True)
    year = serializers.CharField(allow_blank=True, allow_null=True)
    pages = serializers.CharField(allow_blank=True, allow_null=True)
    format = serializers.CharField(max_length=40, allow_blank=True)
    dimensions = serializers.CharField(max_length=60, allow_blank=True)
    price = serializers.CharField(max_length=12, error_messages={'blank': 'Enter the price in AED.', 'required': 'Enter the price in AED.', 'null': 'Enter the price in AED.'})  # AED; cannot be cleared
    description = serializers.CharField(max_length=5000, allow_blank=True)
    genre = serializers.CharField(max_length=40, allow_blank=True)
    language = serializers.CharField(max_length=20, allow_blank=True)
    subgenres = serializers.ListField(child=serializers.CharField(max_length=60), max_length=30)
    shelf_id = serializers.CharField(max_length=50)
    quantity = serializers.IntegerField(
        min_value=1, max_value=MAX_QUANTITY,
        error_messages={'min_value': 'Quantity must be at least 1.', 'max_value': f'Quantity can be at most {MAX_QUANTITY}.'},
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.required = False

    def validate_publisher(self, value):
        return value.strip()

    def validate_description(self, value):
        return clean_description(value)  # plain text: HTML would show as tags on Shopify

    def validate_isbn(self, value):
        isbn13 = to_isbn13(value)
        if not isbn13:
            raise serializers.ValidationError('Enter a valid ISBN-10 or ISBN-13.')
        return isbn13

    def validate_cover_photo(self, value):
        if not value:
            return ''  # remove the photo
        try:
            return clean_cover_photo(value)
        except InvalidCoverPhoto as error:
            raise serializers.ValidationError(str(error)) from None

    def validate_genre(self, value):
        if not value.strip():
            return ''
        genre = canonical_genre(value)  # the store's spelling, so the Shopify tag matches its collection
        if not genre:
            raise serializers.ValidationError('Choose a genre from the list.')
        return genre

    def validate_language(self, value):
        if not value.strip():
            return ''
        language = canonical_language(value)
        if not language:
            raise serializers.ValidationError('Choose a language from the list.')
        return language

    def validate_year(self, value):
        return _optional_number(value, r'\d{4}', 'Use a 4-digit year.')

    def validate_pages(self, value):
        return _optional_number(value, r'\d{1,6}', 'Numbers only.')

    def validate_price(self, value):
        try:
            return clean_price(value)
        except InvalidPrice as error:
            raise serializers.ValidationError(str(error)) from None

    def validate(self, attrs):
        book = self.context.get('book')
        if 'genre' in attrs or 'subgenres' in attrs:
            genre = attrs.get('genre', book.genre if book else '')
            if 'subgenres' not in attrs:  # a new genre without its categories: the old ones belonged to the old genre
                attrs['subgenres'] = [] if book is None or genre != book.genre else book.subgenres
            subgenres, unknown = canonical_subgenres(genre, attrs['subgenres']) if genre else ([], attrs['subgenres'])
            if unknown:
                raise serializers.ValidationError({'subgenres': ['Choose categories that belong to the genre.']})
            attrs['subgenres'] = subgenres
        return attrs

    def validate_shelf_id(self, value):
        code = value.strip().upper()
        book = self.context.get('book')
        if book is not None and book.shelf.code == code:
            return book.shelf  # keeping the current shelf is always fine, even if it was deactivated since
        shelf = Shelf.objects.filter(code=code, status=ShelfStatus.ACTIVE).first()
        if shelf is None:
            raise serializers.ValidationError('This shelf does not exist or is not active. Choose another shelf.')
        return shelf


class BookBlockSerializer(serializers.Serializer):
    """POST /books/<id>/block/ {reason?}. The reason is shown to staff when they scan the ISBN."""

    reason = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')

    def validate_reason(self, value):
        return value.strip()


class BookRejectSerializer(serializers.Serializer):
    """POST /books/<id>/reject/ {reason, note?}. "Other" needs a note: the staff member reads it."""

    reason = serializers.ChoiceField(choices=REJECTION_REASONS)
    note = serializers.CharField(required=False, allow_blank=True, default='')

    def validate(self, attrs):
        attrs['reason'], attrs['note'] = attrs['reason'].strip(), attrs['note'].strip()
        if attrs['reason'] == 'Other' and not attrs['note']:
            raise serializers.ValidationError({'note': ['Describe the reason.']})
        return attrs
