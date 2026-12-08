import re

from rest_framework import serializers

from integrations.metadata.covers import allowed_cover_url
from integrations.metadata.parsing import clean_description
from integrations.shopify.genres import canonical_genre, canonical_language, canonical_subgenres
from inventory.constants import BookSource, ShelfStatus
from inventory.models import Shelf
from inventory.services import InvalidCoverPhoto, InvalidPrice, clean_cover_photo, clean_price, to_isbn13

METADATA_FIELDS = ('title', 'author', 'publisher', 'year', 'pages')
MAX_QUANTITY = 500


def _optional_number(value, pattern, message):
    """'' / None -> None; '2018' or 2018 -> 2018; anything else -> a validation error."""
    text = '' if value is None else str(value).strip()
    if text == '':
        return None
    if not re.fullmatch(pattern, text):
        raise serializers.ValidationError(message)
    return int(text)


class SubmissionCreateSerializer(serializers.Serializer):
    """POST /api/staff/submissions/ body. Same rules as the staff screens, checked again on the server."""

    isbn = serializers.CharField(max_length=17)
    title = serializers.CharField(max_length=255, error_messages={'blank': 'Title is required.', 'required': 'Title is required.'})
    author = serializers.CharField(max_length=255, error_messages={'blank': 'Author is required.', 'required': 'Author is required.'})
    publisher = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    year = serializers.CharField(required=False, allow_blank=True, allow_null=True, default=None)
    pages = serializers.CharField(required=False, allow_blank=True, allow_null=True, default=None)
    format = serializers.CharField(max_length=40, required=False, allow_blank=True, default='')
    dimensions = serializers.CharField(max_length=60, required=False, allow_blank=True, default='')
    price = serializers.CharField(max_length=12, error_messages={'blank': 'Enter the price in AED.', 'required': 'Enter the price in AED.', 'null': 'Enter the price in AED.'})  # AED, required
    source = serializers.ChoiceField(choices=BookSource.choices, default=BookSource.MANUAL)
    subjects = serializers.ListField(child=serializers.CharField(max_length=100), required=False, default=list, max_length=50)
    description = serializers.CharField(max_length=5000, required=False, allow_blank=True, default='')
    genre = serializers.CharField(max_length=40, required=False, allow_blank=True, default='')
    language = serializers.CharField(max_length=20, required=False, allow_blank=True, default='')
    subgenres = serializers.ListField(child=serializers.CharField(max_length=60), required=False, default=list, max_length=30)
    fetched = serializers.DictField(required=False, allow_null=True, default=None)
    # A cover photo taken by staff, as a data URL ('data:image/jpeg;base64,...'); re-encoded on the server.
    cover_photo = serializers.CharField(required=False, allow_blank=True, default='', trim_whitespace=True)
    cover_url = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')  # source 'title': the picked search result's cover
    shelf_id = serializers.CharField(max_length=50, error_messages={'blank': 'Choose the shelf this book is on.', 'required': 'Choose the shelf this book is on.'})
    quantity = serializers.IntegerField(
        min_value=1, max_value=MAX_QUANTITY,
        error_messages={'min_value': 'Quantity must be at least 1.', 'max_value': f'Quantity can be at most {MAX_QUANTITY}.'},
    )

    def validate_description(self, value):
        return clean_description(value)  # plain text: pasted or fetched HTML would show as tags on Shopify

    def validate_isbn(self, value):
        isbn13 = to_isbn13(value)
        if not isbn13:
            raise serializers.ValidationError('Enter a valid ISBN-10 or ISBN-13.')
        return isbn13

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

    def validate_shelf_id(self, value):
        shelf = Shelf.objects.filter(code=value.strip().upper(), status=ShelfStatus.ACTIVE).first()
        if shelf is None:
            raise serializers.ValidationError('This shelf does not exist or is not active. Choose another shelf.')
        return shelf

    def validate_cover_photo(self, value):
        if not value:
            return None
        try:
            return clean_cover_photo(value)
        except InvalidCoverPhoto as error:
            raise serializers.ValidationError(str(error)) from None

    def validate_fetched(self, value):
        """Keep only the five metadata fields and the first ISBN, as plain short values (used to mark edited fields)."""
        if not value:
            return None
        clean = {'isbn': to_isbn13(value.get('isbn')) or ''}
        for key in METADATA_FIELDS:
            item = value.get(key)
            if isinstance(item, bool) or item is None:
                clean[key] = ''
            elif isinstance(item, int):
                clean[key] = item
            else:
                clean[key] = str(item).strip()[:255]
        return clean

    def validate(self, attrs):
        if attrs['source'] != BookSource.TITLE or not allowed_cover_url(attrs['cover_url']):
            attrs['cover_url'] = ''  # an ISBN lookup's cover is taken from the saved lookup; any other host is never downloaded
        if attrs['source'] == BookSource.MANUAL:
            attrs['fetched'] = None  # typed by hand: nothing was fetched
            attrs['subjects'] = []
        attrs['publisher'] = attrs['publisher'].strip()
        subgenres, unknown = canonical_subgenres(attrs['genre'], attrs['subgenres']) if attrs['genre'] else ([], attrs['subgenres'])
        if unknown:
            raise serializers.ValidationError({'subgenres': ['Choose categories that belong to the genre.']})
        attrs['subgenres'] = subgenres  # the store's spelling
        return attrs
