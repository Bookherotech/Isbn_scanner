import html
import re

MAX_SUBJECTS = 15


def year_from(text):
    """First 4-digit year in '2018-05-01', 'March 2018', ... -> 2018, else None."""
    found = re.search(r'\b(\d{4})\b', str(text or ''))
    return int(found.group(1)) if found else None


def positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def clean_subjects(names):
    seen, out = set(), []
    for name in names:
        name = str(name or '').strip()[:100]
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out[:MAX_SUBJECTS]


def _main_title(title):
    """'Dune: Deluxe Edition (Reissue)' -> 'dune'. A subtitle is split off only at punctuation, so 'Dune Messiah' stays its own title."""
    main = re.split(r':|\(|\s[-\u2013\u2014]\s', str(title or ''), maxsplit=1)[0]
    return re.sub(r'[^a-z0-9]', '', main.lower())


def same_title(a, b):
    """A search can return other books: true only for the same title, with or without a subtitle."""
    a, b = _main_title(a), _main_title(b)
    return bool(a) and a == b


def same_author(a, b):
    """True when the two author texts share a name of 3+ letters ('Kate Atkinson' / 'K. Atkinson')."""
    names = lambda text: {w for w in re.findall(r'[a-z]+', str(text or '').lower()) if len(w) >= 3}  # noqa: E731
    return bool(names(a) & names(b))


def https(url):
    url = str(url or '')
    return 'https://' + url[len('http://'):] if url.startswith('http://') else url


_UNIT_MM = {'mm': 1, 'millimeter': 1, 'millimeters': 1, 'millimetres': 1, 'cm': 10, 'centimeter': 10, 'centimeters': 10, 'centimetres': 10,
            'in': 25.4, 'inch': 25.4, 'inches': 25.4}


def book_format(value):
    """Open Library's physical_format ('paperback', 'Hardcover', 'Mass Market Paperback'...) -> a tidy label, '' when unknown."""
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    low = text.lower()
    if not low:
        return ''
    if 'hard' in low:
        return 'Hardcover'
    if 'board' in low:
        return 'Board Book'
    if 'paper' in low or 'soft' in low:
        return 'Paperback'
    return text[:40].title()


# Words in a title, subject or description that give away the binding (the providers often have no format field).
# Checked in this order; the first found wins. Little Golden Books are always hardcover.
_FORMAT_CLUES = (
    ('Board Book', r'\bboard ?books?\b'),
    ('Spiral-bound', r'\bspiral[- ]?bound\b|\bspiral binding\b'),
    ('Hardcover', r'\bhard ?cover\b|\bhardback\b|\blittle golden books?\b'),
    ('Mass Market Paperback', r'\bmass[- ]market\b'),
    ('Paperback', r'\bpaper ?back\b|\bsoft ?cover\b'),
)


def guess_format(*texts):
    """A format from clues in the text ('A Little Golden Book' -> 'Hardcover'), '' when nothing points to one."""
    text = ' | '.join(t if isinstance(t, str) else ' | '.join(map(str, t or [])) for t in texts)
    return next((name for name, pattern in _FORMAT_CLUES if re.search(pattern, text, re.IGNORECASE)), '')


def dimensions_mm(value):
    """'19.8 x 12.9 x 2.1 centimeters' -> '129 x 198 x 21' (mm; width x height x thickness), '' when it cannot be read."""
    text = str(value or '').lower()
    numbers = [float(n) for n in re.findall(r'\d+(?:\.\d+)?', text)]
    unit = next((mm for name, mm in sorted(_UNIT_MM.items(), key=lambda kv: -len(kv[0])) if re.search(rf'\b{name}\b', text)), None)
    if len(numbers) != 3 or unit is None:
        return ''
    thickness, width, height = sorted(round(n * unit) for n in numbers)
    return f'{width} x {height} x {thickness}'


# ---- Descriptions: the providers send HTML (ISBNdb's synopsis, Google's description), sometimes a whole page, sometimes
# escaped ("&lt;p&gt;"). Stored, shown and sent to Shopify as plain text: Shopify gets it escaped, so any tag left over
# would show on the product page.
DESCRIPTION_MAX_LENGTH = 5000
_HIDDEN = re.compile(r'<(script|style|head|title|noscript|template|iframe|svg|object)\b[^>]*>.*?</\1\s*>', re.IGNORECASE | re.DOTALL)
_COMMENT = re.compile(r'<!--.*?(?:-->|$)|<!\[CDATA\[.*?(?:\]\]>|$)', re.DOTALL)
_LINE_BREAK = re.compile(r'<br\b[^>]*>', re.IGNORECASE)
_BLOCK = re.compile(r'</?(?:p|div|h[1-6]|ul|ol|dl|dt|dd|blockquote|pre|table|tr|section|article|header|footer|aside|hr|body|html)\b[^>]*>', re.IGNORECASE)
_LIST_ITEM = re.compile(r'<li\b[^>]*>', re.IGNORECASE)
_CELL = re.compile(r'</t[dh]\s*>', re.IGNORECASE)
_TAG = re.compile(r'</?[a-zA-Z!?][^<>]*>')  # a tag starts right after "<": "ages 3 < 5" and "a < b" stay
_CUT_TAG = re.compile(r'</?[a-zA-Z!?][^<>]*$')  # a tag cut off at the end (a provider's length limit)
_ESCAPED_TAG = re.compile(r'&(?:amp;)*lt;/?[a-zA-Z!?]', re.IGNORECASE)


def _strip_tags(text):
    text = _HIDDEN.sub(' ', _COMMENT.sub(' ', text))
    text = _LINE_BREAK.sub('\n', text)
    text = _BLOCK.sub('\n\n', text)
    text = _LIST_ITEM.sub('\n• ', text)
    text = _CELL.sub(' ', text)
    return _CUT_TAG.sub('', _TAG.sub('', text))


def plain_text(text):
    """HTML (or HTML escaped once or twice) -> plain text: tags and hidden parts (scripts, styles, <head>) removed,
    paragraphs, line breaks and list items kept as new lines, entities decoded, spaces tidied."""
    text = str(text or '')
    for _ in range(3):  # "&lt;p&gt;Text&lt;/p&gt;" is escaped HTML: decoded, then its tags are removed too
        text = _strip_tags(text)
        if not _ESCAPED_TAG.search(text):
            break
        text = html.unescape(text)
    text = html.unescape(text)
    text = _CUT_TAG.sub('', _TAG.sub('', text))  # in case a tag only showed up after the last decoding
    text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\xa0', ' ').replace('​', '')
    lines = [re.sub(r'[ \t\f\v]+', ' ', line).strip() for line in text.split('\n')]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def clean_description(text):
    """Plain text (see plain_text): no Open Library link footnotes or "also contained in" lists, at most
    DESCRIPTION_MAX_LENGTH characters."""
    text = plain_text(text)
    text = re.split(r'\n\s*-{3,}\s*\n', text)[0]  # Open Library: a list of editions follows the line
    text = re.sub(r'\(?\[[^\]]*\]\[\d+\]\)?', '', text)  # "([source][1])"
    text = re.sub(r'^\s*\[\d+\]:.*$', '', text, flags=re.MULTILINE)  # "[1]: http://..."
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\s*\n\s*\n\s*', '\n\n', text).strip()
    if len(text) > DESCRIPTION_MAX_LENGTH:
        text = text[:DESCRIPTION_MAX_LENGTH].rsplit(' ', 1)[0]
    return text
