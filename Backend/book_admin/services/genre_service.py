"""The admin Genres page: the store's genres and categories (read only) plus the ones admins add.

The store's own list (inventory.constants.GENRE_TREE, in the store's Shopify spelling) cannot be changed here. An added
genre or category shows in the staff and admin genre pickers at once; when a book with it is approved, it is sent to
Shopify as a product tag like the others, which creates the tag in the store. An added one can be renamed or deleted
only while no book uses it.
"""

from django.db import IntegrityError, transaction
from rest_framework.exceptions import NotFound, ValidationError

from book_admin.exceptions import InvalidState
from book_admin.models import ActivityLog
from book_admin.services.activity_service import log_activity
from integrations.shopify.genres import _spelling, _variants, forget_genres, genre_tree, store_tags
from inventory.constants import LANGUAGES
from inventory.models import Book, Genre

MAX_LENGTH = 40  # Book.genre


def _books(genre, sub=None):
    """How many books carry this genre (or this category of it)."""
    books = Book.objects.filter(genre__iexact=genre)
    return books.filter(subgenres__contains=[sub]).count() if sub else books.count()


def genre_page():
    """{'genres': [{key, name, id, added, in_store, books, subs: [{id, name, added, in_store, books}]}], 'languages': [{name, in_store}], 'source'}.

    `key` is the genre's default name: what a new category is added under. `books` is only counted for added ones.
    """
    store, source = store_tags()
    added = {(g.parent, g.name): g.pk for g in Genre.objects.all()}
    genres = []
    for key, subs in genre_tree().items():
        name = _spelling(key, store)
        genre_id = added.get(('', key))
        rows = []
        for sub in subs:
            sub_name = _spelling(sub, store)
            sub_id = added.get((key, sub))
            rows.append({'id': sub_id, 'name': sub_name, 'added': sub_id is not None, 'in_store': sub_name.lower() in store,
                         'books': _books(name, sub_name) if sub_id else None})
        genres.append({'key': key, 'id': genre_id, 'name': name, 'added': genre_id is not None, 'in_store': name.lower() in store,
                       'books': _books(name) if genre_id else None, 'subs': rows})
    languages = [{'name': _spelling(lang, store), 'in_store': _spelling(lang, store).lower() in store} for lang in LANGUAGES]
    return {'genres': genres, 'languages': languages, 'source': source}


def _clean(value):
    name = ' '.join(str(value or '').split())
    if not name:
        raise ValidationError({'name': ['Enter a name.']})
    if len(name) > MAX_LENGTH:
        raise ValidationError({'name': [f'Use at most {MAX_LENGTH} characters.']})
    if ',' in name:
        raise ValidationError({'name': ['Commas are not allowed: Shopify splits tags at a comma.']})
    return name


def _same(a, b):
    return bool(_variants(a) & _variants(b))


def _check_free(name, parent, tree, store, skip=None):
    """ValidationError when `name` is already a genre (or a category of `parent`), in any spelling."""
    if parent:
        taken = [s for s in tree[parent] if s != skip]
        where = f'a category of {_spelling(parent, store)}'
    else:
        taken = [g for g in tree if g != skip] + list(LANGUAGES)
        where = 'a genre or language'
    clash = next((t for t in taken if _same(name, t) or _same(name, _spelling(t, store))), None)
    if clash:
        raise ValidationError({'name': [f'“{_spelling(clash, store)}” is already {where}.']})


def add_genre(name, parent, user):
    """Add a genre (parent '') or a category under the genre whose key is `parent`. -> the new Genre."""
    name, parent = _clean(name), str(parent or '').strip()
    store, _ = store_tags()
    tree = genre_tree()
    if parent and parent not in tree:
        raise ValidationError({'parent': ['This genre could not be found. Reload the page.']})
    _check_free(name, parent, tree, store)
    try:
        genre = Genre.objects.create(name=name, parent=parent, created_by=user)
    except IntegrityError as error:  # added a moment ago by someone else
        raise ValidationError({'name': [f'“{name}” already exists.']}) from error
    forget_genres()
    if parent:
        log_activity(action='Added category', kind=ActivityLog.Kind.SETTINGS, target=f'{_spelling(parent, store)} › {name}', detail='Shown in the genre pickers', actor=user)
    else:
        log_activity(action='Added genre', kind=ActivityLog.Kind.SETTINGS, target=name, detail='Shown in the genre pickers', actor=user)
    return genre


def _added(pk):
    genre = Genre.objects.select_for_update().filter(pk=pk).first()
    if genre is None:
        raise NotFound('This genre or category could not be found. It may have been deleted.')
    return genre


def _in_use(genre, store):
    """Why it cannot be changed, or ''."""
    if genre.parent:
        count = _books(_spelling(genre.parent, store), _spelling(genre.name, store))
    else:
        count = _books(_spelling(genre.name, store))
    return f'{count} book{"s" if count != 1 else ""} use{"s" if count == 1 else ""} it, so it can’t be changed.' if count else ''


def rename_genre(pk, name, user):
    name = _clean(name)
    store, _ = store_tags()
    with transaction.atomic():
        genre = _added(pk)
        if name == genre.name:
            return genre
        reason = _in_use(genre, store)
        if reason:
            raise InvalidState(reason)
        tree = genre_tree()
        _check_free(name, genre.parent, tree, store, skip=genre.name)
        old = genre.name
        try:
            with transaction.atomic():
                genre.name = name
                genre.save(update_fields=['name'])
        except IntegrityError as error:
            raise ValidationError({'name': [f'“{name}” already exists.']}) from error
        if not genre.parent:
            Genre.objects.filter(parent=old).update(parent=name)  # its categories move with it
    forget_genres()
    log_activity(action='Renamed category' if genre.parent else 'Renamed genre', kind=ActivityLog.Kind.SETTINGS, target=name, detail=f'Was “{old}”', actor=user, result=ActivityLog.Result.INFO)
    return genre


def delete_genre(pk, user):
    store, _ = store_tags()
    with transaction.atomic():
        genre = _added(pk)
        reason = _in_use(genre, store)
        if reason:
            raise InvalidState(reason.replace('changed', 'deleted'))
        if not genre.parent and Genre.objects.filter(parent=genre.name).exists():
            raise InvalidState('Delete the categories added under it first.')
        genre.delete()
    forget_genres()
    target = f'{_spelling(genre.parent, store)} › {genre.name}' if genre.parent else genre.name
    log_activity(action='Deleted category' if genre.parent else 'Deleted genre', kind=ActivityLog.Kind.SETTINGS, target=target,
                 detail='Removed from the genre pickers', actor=user, result=ActivityLog.Result.WARNING)
