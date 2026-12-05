from django.conf import settings
from django.db import models
from django.utils import timezone


class Genre(models.Model):
    """A genre, category or language an admin added on the Genres page, on top of the store's own lists
    (inventory.constants.GENRE_TREE / LANGUAGES, which cannot be changed from the app).

    `parent` is '' for a main genre. For a category it is the main genre it belongs under: the default name of a store
    genre (e.g. 'Fiction') or the name of an added genre. Like the store's own genres, the name becomes a Shopify product
    tag when a book with it is approved; the tag is created in the store then.
    A language (`is_language`, no parent) is one more choice in the Genre list, like Arabic: a book with it gets no genre.
    """

    name = models.CharField(max_length=40)
    parent = models.CharField(max_length=40, blank=True)
    is_language = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'inventory_genres'
        ordering = ['created_at', 'id']
        constraints = [models.UniqueConstraint(fields=['parent', 'name'], name='genre_parent_name_unique')]

    def __str__(self):
        return f'{self.parent} / {self.name}' if self.parent else self.name
