"""Typed title (+ author) -> candidate books, so staff can fill in a book that no ISBN lookup found.

Two kinds of search:
  - suggestions while staff type a title: Google Books only (free, many calls while typing);
  - "Search by title" (deep): ISBNdb too, when its key is set (paid, 1 request a second on the Basic plan), asked at
    the same time as Google. ISBNdb results come first: they usually carry the format, dimensions and a description.
"""

import hashlib
import logging
import re
from concurrent.futures import wait

from django.conf import settings
from django.core.cache import cache

from integrations.metadata import google_books, isbndb
from integrations.metadata.exceptions import MetadataUnavailable, ProviderError
from integrations.metadata.lookup import POOL
from integrations.metadata.parsing import same_title

logger = logging.getLogger(__name__)

CACHE_SECONDS = 24 * 60 * 60
PARTIAL_CACHE_SECONDS = 10 * 60  # one source failed: try it again soon
PER_SOURCE = 5
MAX_RESULTS = 8


def _query(title, author):
    return re.sub(r'\s+', ' ', f'{title} {author}').strip().lower()


def _same_book(a, b):
    """The same edition listed by both sources: same main title, author and year."""
    return same_title(a['title'], b['title']) and a['author'].lower() == b['author'].lower() and a.get('year') == b.get('year')


def _google(title, author):
    return google_books.search(_query(title, author), api_key=settings.GOOGLE_BOOKS_API_KEY, timeout=settings.METADATA_TIMEOUT_SECONDS, limit=PER_SOURCE)


def _isbndb(title, author):
    return isbndb.search(title, author, api_key=settings.ISBNDB_API_KEY, base_url=settings.ISBNDB_API_URL, timeout=settings.METADATA_TIMEOUT_SECONDS, limit=PER_SOURCE)


def search_books(title, author='', deep=False):
    """Up to 8 {title, author, publisher, year, pages, subjects, cover_url, description, language, source, edition_isbn,
    format?, dimensions?}; [] when nothing matches. `deep`: ISBNdb is asked too (see the module notes).

    Cached per query for 24 h (10 min when a source failed). Raises MetadataUnavailable when no source could be reached.
    """
    deep = deep and bool(settings.ISBNDB_API_KEY)
    query = _query(title, author)
    key = 'metadata:search:' + ('deep:' if deep else '') + hashlib.sha1(query.encode('utf-8')).hexdigest()  # no spaces: safe for every cache backend
    cached = cache.get(key)
    if cached is not None:
        return cached

    sources = [('ISBNdb', _isbndb)] if deep else []
    sources.append(('Google Books', _google))
    jobs = [(name, POOL.submit(search, title, author)) for name, search in sources]
    wait([job for _, job in jobs], timeout=settings.METADATA_TIMEOUT_SECONDS + 2)
    results, failed = [], 0
    for name, job in jobs:
        try:
            found = job.result(timeout=0) if job.done() else None
        except ProviderError as error:
            found = None
            logger.warning('%s title search failed for %r: %s', name, query, error)
        if found is None:
            failed += 1
            continue
        results += [r for r in found if not any(_same_book(r, kept) for kept in results)]
    if failed == len(jobs):
        raise MetadataUnavailable
    results = results[:MAX_RESULTS]
    cache.set(key, results, PARTIAL_CACHE_SECONDS if failed else CACHE_SECONDS)
    return results
