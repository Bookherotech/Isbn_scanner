"""ISBNdb: https://isbndb.com/apidocs/v2 (paid; the key goes in the Authorization header).

GET {ISBNDB_API_URL}/book/<isbn> -> {"book": {...}}; a book ISBNdb does not have is a 404. The base URL depends on the
plan: https://api2.isbndb.com (Basic, 1 request a second), https://api.premium.isbndb.com, https://api.pro.isbndb.com.
"""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from integrations.metadata.exceptions import ProviderError
from integrations.metadata.http import USER_AGENT
from integrations.metadata.parsing import book_format, clean_description, clean_subjects, dimensions_mm, https, positive_int, year_from

SOURCE = 'isbndb'
_SUFFIXES = {'jr', 'jr.', 'sr', 'sr.', 'ii', 'iii', 'iv', 'phd', 'ph.d.', 'md', 'dr', 'dr.'}


def _get(url, api_key, timeout):
    """The parsed JSON, or None on a 404 (not in ISBNdb). Any other failure raises ProviderError."""
    request = Request(url, headers={'Accept': 'application/json', 'Authorization': api_key, 'User-Agent': USER_AGENT})
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - the fixed https ISBNdb URL only
            return json.loads(response.read().decode('utf-8'))
    except HTTPError as error:
        if error.code == 404:
            return None
        if error.code in (401, 403):
            raise ProviderError(f'ISBNdb refused the key (HTTP {error.code})') from error
        if error.code == 429:
            raise ProviderError('ISBNdb request limit reached (HTTP 429)') from error
        raise ProviderError(str(error)) from error
    except (URLError, TimeoutError, OSError, ValueError) as error:  # ValueError covers bad JSON
        raise ProviderError(str(error)) from error


def _author(name):
    """ISBNdb often writes 'Coelho, Paulo': turned into 'Paulo Coelho', like the other providers. 'King, Jr., Martin' and
    names with more commas are left as they are."""
    name = re.sub(r'\s+', ' ', str(name or '')).strip()
    parts = [p.strip() for p in name.split(',')]
    if len(parts) == 2 and all(parts) and parts[1].lower() not in _SUFFIXES:
        return f'{parts[1]} {parts[0]}'
    return name


def _dimensions(book):
    """'129 x 198 x 21' (mm) from dimensions_structured (length / width / height, each {unit, value}), '' when unknown."""
    sides = [(book.get('dimensions_structured') or {}).get(k) or {} for k in ('length', 'width', 'height')]
    values = [s.get('value') for s in sides]
    units = {str(s.get('unit') or '').strip().lower() for s in sides}
    if len(units) != 1 or not all(isinstance(v, (int, float)) and v > 0 for v in values):
        return ''
    return dimensions_mm(f'{values[0]} x {values[1]} x {values[2]} {units.pop()}')


def fetch(isbn13, *, api_key, base_url='https://api2.isbndb.com', timeout=5):
    """The record for an ISBN-13, or None when ISBNdb has none. Raises ProviderError on failure."""
    data = _get(f'{base_url.rstrip("/")}/book/{isbn13}', api_key, timeout)
    book = (data or {}).get('book') if isinstance(data, dict) else None
    if not isinstance(book, dict):
        return None
    title = re.sub(r'\s+', ' ', str(book.get('title') or book.get('title_long') or '')).strip()
    if not title:
        return None
    return {
        'isbn': isbn13,
        'title': title,
        'author': ', '.join(a for a in (_author(n) for n in book.get('authors') or []) if a),
        'publisher': str(book.get('publisher') or '').strip(),
        'year': year_from(book.get('date_published')),
        'pages': positive_int(book.get('pages')),
        'subjects': clean_subjects(book.get('subjects') or []),
        'cover_url': https(book.get('image')),
        'description': clean_description(book.get('synopsis') or book.get('overview')),  # ISBNdb sends HTML, often escaped
        'language': re.split(r'[_-]', str(book.get('language') or '').strip())[0],  # an ISO code ('en', 'ar'); 'en_US' -> 'en'
        'format': book_format(book.get('binding')),
        'dimensions': _dimensions(book),
        'source': SOURCE,
    }
