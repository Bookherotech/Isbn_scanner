"""The store's genres (with their sub-categories) for the dropdowns, and a scanned book's genre.

The genres and sub-categories are the ones in inventory.constants.GENRE_TREE (Shopify cannot tell a main genre tag
from a sub or discount tag), and the languages in LANGUAGES, plus the ones admins added on the Genres page
(inventory.models.Genre). Shopify gives the spelling: when the store already has a tag that matches a name
(ignoring case, "-" vs " ", a plural "s", "Age"/"Ages"; "Sci-Fi / Science Fiction" also matches "Sci-Fi" or
"Science Fiction"), the store's text is used, so what BookHero sends matches the collections. Every name is offered,
also one no product carries yet. Without Shopify (not configured, unreachable) the default spelling is used.

A scanned book that is already a product in the store takes its genre from that product's tags; any other book gets
a guess from the provider data (integrations.metadata.genre). Staff confirm either.
"""

import logging
from concurrent.futures import ThreadPoolExecutor

from django.core.cache import cache

from integrations.metadata.genre import add_guesses
from integrations.shopify.client import graphql, is_configured
from integrations.shopify.exceptions import ShopifyError
from integrations.shopify.products import isbn_query
from inventory.constants import GENRE_TREE, LANGUAGES
from inventory.models import Genre

logger = logging.getLogger(__name__)

TAGS_CACHE_KEY = 'shopify:store-tags'  # {lower tag: tag} of the store, and where it came from
TAGS_CACHE_SECONDS = 60 * 60  # a spelling changed in Shopify shows up within the hour
FAILED_CACHE_SECONDS = 5 * 60  # Shopify down: use the default spelling for a while instead of asking on every screen
LISTS_CACHE_KEY = 'shopify:genre-lists'  # the finished lists; dropped by forget_genres() when an admin adds or changes one
LISTS_CACHE_SECONDS = 5 * 60
MAX_TAG_PAGES = 20  # 250 tags per page
SCAN_TIMEOUT_SECONDS = 4  # staff are waiting on the scan: never hold it up long for the Shopify check

TAGS_QUERY = """
query StoreTags($after: String) {
  productTags(first: 250, after: $after) { nodes pageInfo { hasNextPage endCursor } }
}
"""

PRODUCT_TAGS_QUERY = """
query ProductTagsByIsbn($query: String!) {
  productVariants(first: 1, query: $query) { nodes { product { tags } } }
}
"""


def _store_tags():
    tags, after = [], None
    for _ in range(MAX_TAG_PAGES):
        page = graphql(TAGS_QUERY, {'after': after})['productTags']
        tags += page['nodes']
        if not page['pageInfo']['hasNextPage']:
            break
        after = page['pageInfo']['endCursor']
    return tags


def _variants(name):
    """Lower-case spellings that count as the same tag."""
    out = set()
    for part in {name, *[p for p in name.split(' / ') if p]}:
        base = part.strip().lower()
        for form in {base, base.replace('-', ' '), base.replace(' ', '-')}:
            out |= {form, form + 's', form[:-1] if form.endswith('s') else form}
            if form.startswith('age '):
                out.add('ages ' + form[4:])
            if form.startswith('ages '):
                out.add('age ' + form[5:])
    return out


def _spelling(name, store):
    """The store's tag for `name` (store = {lower tag: tag}), else `name` itself. The exact name wins over a variant."""
    if name.lower() in store:
        return store[name.lower()]
    return next((store[v] for v in sorted(_variants(name)) if v in store), name)


def genre_tree():
    """{default genre name: [default category names]}: GENRE_TREE, then the genres and categories admins added."""
    tree = {genre: list(subs) for genre, subs in GENRE_TREE.items()}
    added = list(Genre.objects.filter(is_language=False).values_list('parent', 'name'))
    for parent, name in added:
        if not parent:
            tree.setdefault(name, [])
    for parent, name in added:
        if parent and parent in tree and name not in tree[parent]:
            tree[parent].append(name)
    return tree


def language_list():
    """The default language names: LANGUAGES, then the languages admins added."""
    added = Genre.objects.filter(is_language=True).values_list('name', flat=True)
    return [*LANGUAGES, *(name for name in added if name not in LANGUAGES)]


def store_tags():
    """({lower tag: tag} of every product tag in the store, 'shopify' | 'default') (cached)."""
    cached = cache.get(TAGS_CACHE_KEY)
    if cached:
        return cached['tags'], cached['source']
    store, source, timeout = {}, 'default', TAGS_CACHE_SECONDS
    if is_configured():
        try:
            store = {t.strip().lower(): t.strip() for t in _store_tags() if t and t.strip()}
            source = 'shopify'
        except ShopifyError as error:
            logger.warning('Could not read the store tags for genres: %s', error)
            timeout = FAILED_CACHE_SECONDS
    cache.set(TAGS_CACHE_KEY, {'tags': store, 'source': source}, timeout)
    return store, source


def _lists():
    cached = cache.get(LISTS_CACHE_KEY)
    if cached:
        return cached
    store, source = store_tags()
    tree = genre_tree()
    languages = language_list()
    cached = {
        'lists': {
            'genres': [{'name': _spelling(g, store), 'subs': [_spelling(s, store) for s in subs]} for g, subs in tree.items()],
            'languages': [_spelling(lang, store) for lang in languages],
            'source': source,
        },
        'tree': tree,
        'languages': languages,
    }
    cache.set(LISTS_CACHE_KEY, cached, LISTS_CACHE_SECONDS)
    return cached


def store_genres():
    """{'genres': [{'name', 'subs': [...]}], 'languages': [...], 'source': 'shopify' | 'default'} (cached).

    Same order as genre_tree() / language_list(), so position i is always the i-th default name.
    """
    return _lists()['lists']


def forget_genres():
    """Drop the cached lists, so a genre or category an admin added or changed shows at once (the store tags stay cached)."""
    cache.delete(LISTS_CACHE_KEY)


def _find(value, names, defaults):
    """`value` as one of `names` (the store spelling); it may be written as the store name, the default name or a variant."""
    text = str(value or '').strip().lower()
    if not text:
        return ''
    for name, default in zip(names, defaults):
        if text == name.lower() or text == default.lower() or text in _variants(default):
            return name
    return ''


def _tree():
    """(genres in the store's spelling, languages, {default genre: [default categories]})."""
    cached = _lists()
    return cached['lists']['genres'], cached['lists']['languages'], cached['tree']


def canonical_genre(value):
    """A main genre in the store's spelling; '' when it is not one."""
    genres, _, tree = _tree()
    return _find(value, [g['name'] for g in genres], list(tree))


def canonical_subgenres(genre, values):
    """(the sub-categories of `genre` in the store's spelling, the values that are not sub-categories of it)."""
    genres, _, tree = _tree()
    for g, default in zip(genres, tree):
        if g['name'] == genre:
            subs, defaults = g['subs'], tree[default]
            break
    else:
        return [], list(values or [])
    found, unknown = [], []
    for value in values or []:
        sub = _find(value, subs, defaults)
        if sub and sub not in found:
            found.append(sub)
        elif not sub:
            unknown.append(value)
    return found, unknown


def canonical_language(value):
    _, languages, _ = _tree()
    return _find(value, languages, _lists()['languages'])


def shopify_genre_of(isbn13):
    """{'genre', 'subgenres', 'language'} from the tags of the store's product with this ISBN (barcode or SKU), or None when
    there is no such product (or Shopify cannot be asked right now)."""
    if not is_configured():
        return None
    try:
        nodes = graphql(PRODUCT_TAGS_QUERY, {'query': isbn_query(isbn13)}, timeout=SCAN_TIMEOUT_SECONDS)['productVariants']['nodes']
    except ShopifyError as error:
        logger.warning('Could not read the Shopify tags for %s: %s', isbn13, error)
        return None
    if not nodes:
        return None
    tags = nodes[0]['product']['tags']
    genre = next((g for g in (canonical_genre(t) for t in tags) if g), '')
    subgenres = canonical_subgenres(genre, tags)[0] if genre else []
    language = next((lang for lang in (canonical_language(t) for t in tags) if lang), '')
    return {'genre': genre, 'subgenres': subgenres, 'language': language}


def stale_tags(current_tags, book):
    """The tags on a product that BookHero manages (a genre or sub-category, a language) but that the book no longer has.

    Genre and sub-category tags are only judged when the book has a genre, language tags only when it has a language, so a
    book without one never strips the store's own tags. Every other tag of the product (discounts, 'BookHero', ...) is left alone."""
    genres, _, _ = _tree()
    wanted = {t.lower() for t in (book.genre, *(book.subgenres or []), book.language) if t}

    def managed(tag):
        """('genre' | 'language', the name in the store's spelling), or None when BookHero does not manage this tag."""
        name = canonical_genre(tag)
        if name:
            return 'genre', name
        for g in genres:
            found = canonical_subgenres(g['name'], [tag])[0]
            if found:
                return 'genre', found[0]
        name = canonical_language(tag)
        return ('language', name) if name else None

    stale = []
    for tag in current_tags:
        found = managed(tag)
        if not found:
            continue
        kind, name = found
        if (kind == 'genre' and not book.genre) or (kind == 'language' and not book.language):
            continue
        if tag.lower() not in wanted and name.lower() not in wanted:
            stale.append(tag)
    return stale


_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix='shopify-genre')


def _store_check(isbn13):
    store_genres()  # the store's tag list (refreshed hourly) is read here too, not after the book data
    return shopify_genre_of(isbn13)


def start_store_check(isbn13):
    """shopify_genre_of in the background, so a scan asks Shopify while the book data is being looked up. -> a future
    for store_guess(..., store_check=)."""
    return _POOL.submit(_store_check, isbn13)


def store_guess(record, isbn=None, store_check=None):
    """A copy of a lookup / search result with genre, subgenres, language, ages (Kids age groups) and genre_source:
    'shopify' = from the store's own product with this ISBN, 'guess' = from the book data, '' = nothing found.
    Guessed on every call (not cached with the record), always in the store's spelling.
    `store_check`: the start_store_check future for this ISBN, when already started."""
    record = dict(record)
    found = (store_check.result() if store_check else shopify_genre_of(isbn)) if isbn else None  # also has the tag list ready
    guessed = add_guesses(dict(record))
    kids = canonical_genre('Kids')
    record['ages'] = canonical_subgenres(kids, guessed['ages'])[0] if kids else []  # for when staff pick Kids by hand
    if found and (found['genre'] or found['language']):
        record.update(found, genre_source='shopify')
        if record['genre'] == kids and not record['subgenres']:
            record['subgenres'] = list(record['ages'])  # the store's product has no age yet: suggest one
        return _language_or_genre(record)
    record.update({k: guessed[k] for k in ('genre', 'subgenres', 'language')})
    record['genre'] = canonical_genre(record['genre'])
    record['subgenres'] = canonical_subgenres(record['genre'], record['subgenres'])[0] if record['genre'] else []
    record['language'] = canonical_language(record['language'])
    record['genre_source'] = 'guess' if record['genre'] or record['language'] else ''
    return _language_or_genre(record)


def _language_or_genre(record):
    """The languages are choices in the Genre list (one choice per book): a book with a language gets no genre."""
    if record['language']:
        record['genre'], record['subgenres'] = '', []
    return record
