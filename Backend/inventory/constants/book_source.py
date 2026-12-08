from django.db import models


class BookSource(models.TextChoices):
    """Where the book details came from."""

    ISBNDB = 'isbndb', 'ISBNdb'
    GOOGLE = 'google', 'Google Books'
    OPEN_LIBRARY = 'openlibrary', 'Open Library'
    MANUAL = 'manual', 'Manual entry'
    TITLE = 'title', 'Title search'  # the ISBN found nothing: staff picked the book from a search by title (maybe another edition)
