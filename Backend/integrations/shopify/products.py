"""The Shopify calls BookHero needs: find / create a book's product, set its stock, read stock back.

A book is a single-variant product whose barcode is the ISBN-13 and whose SKU is "<shelf>-<ISBN-13>" (e.g.
A-01-9780141339207), stocked at SHOPIFY_LOCATION_ID. Older products (and the store's own) may have the bare ISBN as SKU,
so a book's product is found by barcode or SKU.
Its shelf is kept in the product's "Shelf location" field (metafield custom.shelf_location).
IDs are kept as plain numbers in the database (Book.product_id) and turned into GIDs here.
"""

import html
import logging
import re
import uuid

from django.conf import settings
from django.core.cache import cache
from django.utils.text import slugify

from integrations.metadata.parsing import clean_description
from integrations.shopify.client import graphql, is_configured, location_gid, put_file, raise_user_errors
from integrations.shopify.exceptions import ProductGone, ShopifyError
from inventory.constants import BookStatus
from inventory.models import Book
from inventory.services.normalize import normalize_author, normalize_title

STOCK_BATCH = 50  # products per stock query (keeps the query cost well under Shopify's limit)
logger = logging.getLogger(__name__)

BOOKHERO_TAG = 'BookHero'  # marks products we created: images are only ever added to these, never to the store's own products
DEFAULT_OPTION = {'name': 'Title', 'values': [{'name': 'Default Title'}]}  # how Shopify names a product with no options
DEFAULT_VALUE = [{'optionName': 'Title', 'name': 'Default Title'}]


def _description_html(book):
    """The description, then the details the store lists under it (Dimensions, Author, ISBN, Format, Pages; empty ones
    left out), as safe HTML: the text comes from outside sources and from staff. The details are one paragraph, a line
    each (<br>), so Shopify shows no blank gap between them."""
    lines = [line.strip() for line in clean_description(book.description).splitlines() if line.strip()]  # no tags: they would show as text
    paragraphs = [html.escape(line) for line in lines]
    details = [('Dimensions', book.dimensions), ('Author', book.author), ('ISBN', book.isbn), ('Format', book.format), ('Pages', book.pages)]
    details = [html.escape(f'{label}: {value}') for label, value in details if value]
    if details:
        paragraphs.append('<br>'.join(details))
    return ''.join(f'<p>{p}</p>' for p in paragraphs)


SEO_SUFFIX = 'BookHero Dubai'
_SMALL_WORDS = {'a', 'an', 'and', 'as', 'at', 'but', 'by', 'for', 'in', 'nor', 'of', 'on', 'or', 'the', 'to', 'with'}


def _title_case(text):
    """'the return of the king' -> 'The Return of the King'. A word that already has a capital ('iPhone', 'McCarthy')
    is kept as written; small words stay lower case except first."""
    words = str(text or '').split()
    return ' '.join(
        w if any(c.isupper() for c in w) or (i and w in _SMALL_WORDS) else w[:1].upper() + w[1:]
        for i, w in enumerate(words)
    )


def seo_title(book):
    """The search engine page title: 'The Return by Victoria Hislop | BookHero Dubai'."""
    name = _title_case(book.title)
    if book.author:
        name = f'{name} by {_title_case(book.author)}'
    return f'{name} | {SEO_SUFFIX}'[:255]


def book_handle(book):
    """The product URL handle: 'the-return-victoria-hislop' (title, then author). '' when neither has latin letters
    or digits (e.g. an Arabic title): Shopify then makes one from the product title."""
    return slugify(f'{book.title} {book.author}')[:200].strip('-')


def book_tags(book):
    """The genre, sub-category and language tags of a book (the store's collections pick products up by these)."""
    return [tag for tag in (book.genre, *(book.subgenres or []), book.language) if tag]


def product_gid(product_id):
    return f'gid://shopify/Product/{product_id}'


def numeric_id(gid):
    """'gid://shopify/Product/123' -> '123'."""
    return str(gid).rsplit('/', 1)[-1]


SHOP_QUERY = """
query Shop($location: ID!) {
  shop { name myshopifyDomain }
  location(id: $location) { name isActive }
}
"""


def shop_info():
    """{'shop': name, 'domain': ..., 'location': name}. Proves the credentials, scopes and location ID all work."""
    data = graphql(SHOP_QUERY, {'location': location_gid()})
    location = data.get('location')
    if not location:
        raise ShopifyError('SHOPIFY_LOCATION_ID does not match a location in this store.')
    return {'shop': data['shop']['name'], 'domain': data['shop']['myshopifyDomain'], 'location': location['name']}


def book_sku(shelf_code, isbn):
    """The SKU BookHero gives a book's product: its shelf, then its ISBN."""
    return f'{shelf_code}-{isbn}'


def isbn_query(isbn):
    """Product variant search for a book: the barcode is the ISBN; the SKU is the bare ISBN on older / the store's own products."""
    return f'barcode:{isbn} OR sku:{isbn}'


COPIES_QUERY = """
query IsbnCopies($query: String!, $location: ID!) {
  productVariants(first: 20, query: $query) {
    nodes {
      sku
      product { id title status vendor description(truncateAt: 2000) }
      inventoryItem { id inventoryLevel(locationId: $location) { quantities(names: ["available"]) { quantity } } }
    }
  }
}
"""


def isbn_copies(isbn, timeout=None):
    """Every product in the store whose barcode (or SKU) is this ISBN, oldest first: [{'gid', 'id', 'item', 'title',
    'status' ('ACTIVE' | 'DRAFT' | 'ARCHIVED'), 'available' (units at our location; 0 when not stocked there),
    'shelf' (from a '<shelf>-<ISBN>' SKU, else '')}]."""
    nodes = graphql(COPIES_QUERY, {'query': isbn_query(isbn), 'location': location_gid()}, timeout=timeout)['productVariants']['nodes']
    copies = {}
    for node in nodes:
        product = node.get('product') or {}
        if not product.get('id') or product['id'] in copies:
            continue
        level = (node.get('inventoryItem') or {}).get('inventoryLevel')
        quantities = (level or {}).get('quantities') or []
        sku = str(node.get('sku') or '')
        copies[product['id']] = {
            'gid': product['id'], 'id': numeric_id(product['id']), 'item': (node.get('inventoryItem') or {}).get('id'),
            'title': product.get('title') or '', 'status': str(product.get('status') or '').upper(),
            'vendor': product.get('vendor') or '', 'description': product.get('description') or '',
            'available': max(int(quantities[0]['quantity']), 0) if quantities else 0,
            'shelf': sku[:-len(isbn) - 1] if sku.endswith(f'-{isbn}') else '',
        }
    return sorted(copies.values(), key=lambda c: int(c['id']) if c['id'].isdigit() else 0)


def _padded(text):
    return f' {text} '


def _same_title(book_title, product_title):
    """The product's title is the book's: the same words, or one holds the other ('Title' / 'Title: A Subtitle' / 'Title by Author').
    A title with a subtitle also counts by its main part (before the colon)."""
    def forms(title):
        whole = normalize_title(title)
        main = normalize_title(str(title).partition(':')[0])
        return {f for f in (whole, main) if f}

    book, product = forms(book_title), forms(product_title)
    return any(a == b or _padded(a) in _padded(b) or _padded(b) in _padded(a) for a in book for b in product)


def _same_author(book_author, copy):
    """Every name of the book's author is in the product's title, vendor or description (any order: 'Haemin Sunim' / 'Sunim, Haemin').
    A book with no author is not checked."""
    wanted = normalize_author(book_author).split()
    if not wanted:
        return True
    found = set(normalize_author(f'{copy["title"]} {copy["vendor"]} {copy["description"]}').split())
    return all(name in found for name in wanted)


def _matches(title, author, copy):
    return _same_title(title, copy['title']) and _same_author(author, copy)


def is_same_book(book, copy):
    """True when a store product is really this book: its title and author match."""
    return _matches(book.title, book.author, copy)


TITLE_COPIES_QUERY = """
query TitleCopies($query: String!, $location: ID!) {
  products(first: 10, query: $query) {
    nodes {
      id title status vendor description(truncateAt: 2000)
      variants(first: 1) { nodes { sku inventoryItem { id inventoryLevel(locationId: $location) { quantities(names: ["available"]) { quantity } } } } }
    }
  }
}
"""


def title_copies(title, timeout=None):
    """Active and draft products whose title holds the book's main title (the part before a colon), whatever their
    barcode: [{'gid', 'id', 'item', 'title', 'status', 'vendor', 'description', 'available', 'shelf'}], oldest first,
    like isbn_copies. Only a search: use is_same_book to tell which of them are the book."""
    main = str(title or '').partition(':')[0].replace('\\', ' ').replace('"', ' ').strip()[:100]
    if len(main) < 2:
        return []
    nodes = graphql(TITLE_COPIES_QUERY, {'query': f'title:"{main}"', 'location': location_gid()}, timeout=timeout)['products']['nodes']
    copies = []
    for product in nodes:
        status = str(product.get('status') or '').upper()
        if not product.get('id') or status not in ('ACTIVE', 'DRAFT'):
            continue
        variant = ((product.get('variants') or {}).get('nodes') or [None])[0] or {}
        item = variant.get('inventoryItem') or {}
        quantities = ((item.get('inventoryLevel') or {}).get('quantities')) or []
        shelf = re.match(r'^(.+)-\d{13}$', str(variant.get('sku') or ''))
        copies.append({
            'gid': product['id'], 'id': numeric_id(product['id']), 'item': item.get('id'), 'title': product.get('title') or '', 'status': status,
            'vendor': product.get('vendor') or '', 'description': product.get('description') or '',
            'available': max(int(quantities[0]['quantity']), 0) if quantities else 0, 'shelf': shelf.group(1) if shelf else '',
        })
    return sorted(copies, key=lambda c: int(c['id']) if c['id'].isdigit() else 0)


def book_copies(isbn, title='', author='', timeout=None):
    """Every product in the store that is this book: the ones with this ISBN, and (when `title` is given) the ones with
    another ISBN but this title and author (another edition's product). Same shape as isbn_copies."""
    copies = list(isbn_copies(isbn, timeout=timeout))
    if title:
        known = {c['id'] for c in copies}
        copies += [c for c in title_copies(title, timeout=timeout) if c['id'] not in known and _matches(title, author, c)]
        copies.sort(key=lambda c: int(c['id']) if c['id'].isdigit() else 0)
    return copies


def _in_use(copy):
    """A live or sold-out BookHero book is already on this product."""
    return Book.objects.filter(product_id=copy['id'], status__in=(BookStatus.LIVE, BookStatus.OUT_OF_STOCK)).exists()


def product_for_book(book, notes=None):
    """(product GID, inventory item GID) of the store's product a newly approved book should go on, or None (create one).

    1. The product with the book's ISBN (barcode or SKU), when its title and author match the book's (is_same_book) and it has
       the status new products get (SHOPIFY_PRODUCT_STATUS). One with another title or author, usually a wrong barcode or SKU
       in the store, is never used.
    2. Else the store's one active or draft product with the book's title and author but another ISBN (another edition):
       it is updated for this book, its barcode and SKU become this ISBN. Not used when several products fit, or when a
       BookHero book is already on it.
    `notes` (a list, when given) gets a line for what the activity log should say about the choice.
    """
    wanted = str(settings.SHOPIFY_PRODUCT_STATUS).upper()
    for copy in isbn_copies(book.isbn):
        if copy['status'] != wanted or not copy['item']:
            continue
        if is_same_book(book, copy):
            return copy['gid'], copy['item']
        logger.warning('Product %s (%s) has the barcode or SKU of %s but is not the same book: not linked.', copy['id'], copy['title'], book.isbn)
        if notes is not None:
            notes.append(f'not linked to "{copy["title"] or copy["id"]}": same barcode or SKU, other title or author')
    fits = [c for c in title_copies(book.title) if c['item'] and _matches(book.title, book.author, c) and not _in_use(c)]
    if len(fits) == 1:
        if notes is not None:
            notes.append('linked by title and author: the product had another ISBN')
        return fits[0]['gid'], fits[0]['item']
    if fits:
        logger.warning('%d products have the title and author of %s: not linked, a new one is made.', len(fits), book.isbn)
        if notes is not None:
            notes.append(f'not linked: {len(fits)} products have this title and author')
    return None


SCAN_TIMEOUT_SECONDS = 5  # staff are waiting on the submit


def shopify_listing(isbn, title='', author=''):
    """What the store already has of this ISBN, asked when staff submit -> (listed, match).

    listed: there is an active or draft product (or any with units). match: what a new scan waits behind when there are
    units, else None; stored on the entry as its `match`, 'shopify': True marks it (see sync.release_shopify_waits).
    (False, None) when Shopify is not set up or not reachable: the scan is treated as a new book."""
    return store_listing(isbn, title=title, author=author) or (False, None)


def store_listing(isbn, timeout=SCAN_TIMEOUT_SECONDS, title='', author=''):
    """(listed, match) as in shopify_listing, or None when Shopify is not set up or could not be reached (unknown).
    With `title` and `author`, another edition's product (same title and author, other ISBN) counts as this book's too."""
    if not is_configured():
        return None
    try:
        copies = book_copies(isbn, title, author, timeout=timeout)
    except ShopifyError as error:
        logger.warning('Could not check the Shopify stock of %s: %s', isbn, error)
        return None
    stocked = [c for c in copies if c['available'] > 0]
    listed = bool(stocked) or any(c['status'] in ('ACTIVE', 'DRAFT') for c in copies)
    if not stocked:
        return listed, None
    first = stocked[0]
    return listed, {
        'item_id': None, 'title': first['title'], 'author': '', 'isbn': isbn, 'shelf_id': first['shelf'] or 'Shopify',
        'quantity': sum(c['available'] for c in stocked), 'status': 'live', 'sync_status': 'synced',
        'shopify': True, 'product_id': first['id'], 'copies': len(copies),
    }


ITEM_QUERY = """
query InventoryItem($id: ID!) {
  product(id: $id) { variants(first: 1) { nodes { inventoryItem { id } } } }
}
"""


def inventory_item_of(product_id):
    """The inventory item GID of a product's (only) variant."""
    product = graphql(ITEM_QUERY, {'id': product_gid(product_id)})['product']
    nodes = (product or {}).get('variants', {}).get('nodes') or []
    if not nodes:
        raise ProductGone('The Shopify product for this book no longer exists.')
    return nodes[0]['inventoryItem']['id']


CREATE_MUTATION = """
mutation CreateBook($input: ProductSetInput!) {
  productSet(synchronous: true, input: $input) {
    product { id variants(first: 1) { nodes { inventoryItem { id } } } }
    userErrors { field message code }
  }
}
"""


def create_product(book, quantity):
    """A new product for the book, with `quantity` available at our location -> (product GID, inventory item GID).

    It is created with SHOPIFY_PRODUCT_STATUS (DRAFT by default), so an admin checks it and publishes it in Shopify.
    Its price is the book's AED price when staff / an admin typed one (else Shopify's 0, set there by hand).
    Its page title is seo_title and its URL handle book_handle; when another
    product already has that handle, the ISBN is added to it ('the-return-victoria-hislop-9781...'), and when that
    is taken too, Shopify picks one.
    """
    product = {
        'title': book.title,
        'seo': {'title': seo_title(book)},
        'vendor': book.publisher or book.author,
        'productType': 'Book',
        'status': settings.SHOPIFY_PRODUCT_STATUS,
        'tags': [BOOKHERO_TAG, *book_tags(book)],
        'descriptionHtml': _description_html(book),
        'productOptions': [DEFAULT_OPTION],
        'variants': [{
            'optionValues': DEFAULT_VALUE,
            'barcode': book.isbn,
            'inventoryItem': {'sku': book_sku(book.shelf.code, book.isbn), 'tracked': True},
            'inventoryQuantities': [{'locationId': location_gid(), 'name': 'available', 'quantity': quantity}],
        }],
        'metafields': [{**SHELF_FIELD, 'value': book.shelf.code}],
    }
    if book.price is not None:
        product['variants'][0]['price'] = str(book.price)
    if book.cover_url.startswith('https://') and not (book.cover_photo or book.cached_cover):  # a file of ours is uploaded after this, see attach_image
        product['files'] = [{'originalSource': book.cover_url, 'alt': book.title[:255], 'contentType': 'IMAGE'}]
    handle = book_handle(book)
    for candidate in ([handle, f'{handle}-{book.isbn}', None] if handle else [None]):
        if candidate:
            product['handle'] = candidate
        else:
            product.pop('handle', None)
        result = graphql(CREATE_MUTATION, {'input': product})['productSet']
        taken = any(e.get('code') == 'HANDLE_NOT_UNIQUE' for e in result.get('userErrors') or [])
        if not (taken and candidate):
            break
    raise_user_errors(result)
    created = result['product']
    return created['id'], created['variants']['nodes'][0]['inventoryItem']['id']


CHANNELS_QUERY = """
query SalesChannels { publications(first: 100) { nodes { id name } } }
"""

CHANNELS_MUTATION = """
mutation PublishBook($id: ID!, $input: [PublicationInput!]!) {
  publishablePublish(id: $id, input: $input) { userErrors { field message } }
}
"""

CHANNELS_CACHE_KEY = 'shopify:publications'
CHANNELS_CACHE_SECONDS = 5 * 60


def sales_channels():
    """The sales channels named in SHOPIFY_SALES_CHANNELS -> ({name in the store: publication GID}, [names the store
    does not have], [every name the store has]). Needs the app scope read_publications."""
    nodes = cache.get(CHANNELS_CACHE_KEY)
    if nodes is None:
        nodes = graphql(CHANNELS_QUERY)['publications']['nodes']
        cache.set(CHANNELS_CACHE_KEY, nodes, CHANNELS_CACHE_SECONDS)
    store = {str(n.get('name') or '').casefold(): n for n in nodes}
    found, missing = {}, []
    for name in settings.SHOPIFY_SALES_CHANNELS:
        node = store.get(name.casefold())
        if node:
            found[node['name']] = node['id']
        else:
            missing.append(name)
    return found, missing, [n.get('name') or '' for n in nodes]


def publish_to_channels(product_id, publication_ids):
    """Switch the product on for those sales channels (already on is fine). Needs the app scope write_publications.
    A DRAFT product is switched on too, but customers only see it once it is ACTIVE."""
    result = graphql(CHANNELS_MUTATION, {'id': product_gid(product_id), 'input': [{'publicationId': i} for i in publication_ids]})
    raise_user_errors(result['publishablePublish'])


SHELF_FIELD = {'namespace': 'custom', 'key': 'shelf_location', 'type': 'single_line_text_field'}
SHELF_DEFINITION_CACHE_KEY = 'shopify:shelf-definition'

SHELF_DEFINITION_MUTATION = """
mutation ShelfDefinition($definition: MetafieldDefinitionInput!) {
  metafieldDefinitionCreate(definition: $definition) { createdDefinition { id } userErrors { field message code } }
}
"""

SHELF_SET_MUTATION = """
mutation SetShelf($metafields: [MetafieldsSetInput!]!) {
  metafieldsSet(metafields: $metafields) { userErrors { field message } }
}
"""


def ensure_shelf_definition():
    """Make the "Shelf location" field a named, pinned field on the product page (once; remembered for a day).
    Without it the value is still saved, just listed among the product's other metafields."""
    if cache.get(SHELF_DEFINITION_CACHE_KEY):
        return
    definition = {
        **{k: SHELF_FIELD[k] for k in ('namespace', 'key', 'type')}, 'name': 'Shelf location', 'ownerType': 'PRODUCT', 'pin': True,
        'description': 'The shelf the book is on in the store (set by BookHero).',
    }
    try:
        errors = graphql(SHELF_DEFINITION_MUTATION, {'definition': definition})['metafieldDefinitionCreate']['userErrors']
    except ShopifyError as error:
        logger.warning('Could not create the Shelf location field in Shopify: %s', error)
        return
    if errors and not all(e.get('code') == 'TAKEN' for e in errors):  # TAKEN = it exists already
        logger.warning('Could not create the Shelf location field in Shopify: %s', errors)
        return
    cache.set(SHELF_DEFINITION_CACHE_KEY, True, 24 * 60 * 60)


VARIANT_QUERY = """
query BookVariant($id: ID!) {
  product(id: $id) { variants(first: 1) { nodes { id } } }
}
"""

SKU_MUTATION = """
mutation SetSku($product: ID!, $variants: [ProductVariantsBulkInput!]!) {
  productVariantsBulkUpdate(productId: $product, variants: $variants) { userErrors { field message } }
}
"""


def set_shelf_location(product_gid_or_id, shelf_code, isbn, price=None):
    """Write the book's current shelf on its product: the "Shelf location" field, and the SKU "<shelf>-<ISBN>" (with the
    ISBN as barcode). `price` (AED, the book's price when it has one) replaces the variant's price in the same call;
    None leaves the product's price as it is. A failure is logged, never raised: stock matters more."""
    gid = product_gid_or_id if str(product_gid_or_id).startswith('gid://') else product_gid(product_gid_or_id)
    ensure_shelf_definition()
    try:
        result = graphql(SHELF_SET_MUTATION, {'metafields': [{**SHELF_FIELD, 'ownerId': gid, 'value': shelf_code}]})['metafieldsSet']
        raise_user_errors(result)
    except ShopifyError as error:
        logger.warning('Could not set the shelf location of %s: %s', gid, error)
    try:
        variants = ((graphql(VARIANT_QUERY, {'id': gid})['product'] or {}).get('variants') or {}).get('nodes') or []
        if variants:
            variant = {'id': variants[0]['id'], 'barcode': isbn, 'inventoryItem': {'sku': book_sku(shelf_code, isbn)}}
            if price is not None:
                variant['price'] = str(price)
            raise_user_errors(graphql(SKU_MUTATION, {'product': gid, 'variants': [variant]})['productVariantsBulkUpdate'])
    except ShopifyError as error:
        logger.warning('Could not set the SKU / price of %s: %s', gid, error)


TAGS_MUTATION = """
mutation AddTags($id: ID!, $tags: [String!]!) {
  tagsAdd(id: $id, tags: $tags) { userErrors { field message } }
}
"""


def add_tags(product_gid_or_id, tags):
    """Add tags to a product; tags it already has, and its other tags, are left as they are."""
    if not tags:
        return
    gid = product_gid_or_id if str(product_gid_or_id).startswith('gid://') else product_gid(product_gid_or_id)
    result = graphql(TAGS_MUTATION, {'id': gid, 'tags': list(tags)})['tagsAdd']
    raise_user_errors(result)


TAGS_QUERY = """
query ProductTags($id: ID!) {
  product(id: $id) { tags }
}
"""

TAGS_REMOVE_MUTATION = """
mutation RemoveTags($id: ID!, $tags: [String!]!) {
  tagsRemove(id: $id, tags: $tags) { userErrors { field message } }
}
"""


def product_tags(product_gid_or_id):
    """The tags a product has now ([] when it is gone)."""
    gid = product_gid_or_id if str(product_gid_or_id).startswith('gid://') else product_gid(product_gid_or_id)
    product = graphql(TAGS_QUERY, {'id': gid})['product']
    return list(product['tags']) if product else []


def remove_tags(product_gid_or_id, tags):
    """Take these tags off a product; its other tags are left as they are."""
    if not tags:
        return
    gid = product_gid_or_id if str(product_gid_or_id).startswith('gid://') else product_gid(product_gid_or_id)
    raise_user_errors(graphql(TAGS_REMOVE_MUTATION, {'id': gid, 'tags': list(tags)})['tagsRemove'])


MEDIA_QUERY = """
query ProductMedia($id: ID!) {
  product(id: $id) { tags media(first: 20) { nodes { id ... on MediaImage { image { width } } } } }
}
"""


def product_media(product_id):
    """{'ours': created by BookHero, 'images': [{'id', 'width'}] of its images}, or None when the product is gone."""
    product = graphql(MEDIA_QUERY, {'id': product_gid(product_id)})['product']
    if product is None:
        return None
    images = [{'id': n['id'], 'width': int((n.get('image') or {}).get('width') or 0)} for n in product['media']['nodes'] if 'image' in n]
    return {'ours': BOOKHERO_TAG in product['tags'], 'images': images}


DETACH_MUTATION = """
mutation DetachImages($files: [FileUpdateInput!]!) {
  fileUpdate(files: $files) { userErrors { field message code } }
}
"""


def detach_images(product_id, media_ids):
    """Take images off the product (they stay in Shopify's Files, so they can be put back by hand)."""
    if not media_ids:
        return
    files = [{'id': media_id, 'referencesToRemove': [product_gid(product_id)]} for media_id in media_ids]
    raise_user_errors(graphql(DETACH_MUTATION, {'files': files})['fileUpdate'])


DESCRIPTION_MUTATION = """
mutation SetDescription($product: ProductUpdateInput!) {
  productUpdate(product: $product) { userErrors { field message } }
}
"""


def set_description(product_gid_or_id, book):
    """Replace the product's description with the book's (its text, then Dimensions / Author / ISBN / Format / Pages).
    A book without description text leaves the product's own description as it is. A failure is logged, never raised."""
    if not clean_description(book.description):
        return
    gid = product_gid_or_id if str(product_gid_or_id).startswith('gid://') else product_gid(product_gid_or_id)
    try:
        raise_user_errors(graphql(DESCRIPTION_MUTATION, {'product': {'id': gid, 'descriptionHtml': _description_html(book)}})['productUpdate'])
    except ShopifyError as error:
        logger.warning('Could not set the description of %s: %s', gid, error)


STAGED_MUTATION = """
mutation StagedUpload($input: [StagedUploadInput!]!) {
  stagedUploadsCreate(input: $input) {
    stagedTargets { url resourceUrl parameters { name value } }
    userErrors { field message }
  }
}
"""

ATTACH_MUTATION = """
mutation AttachImage($product: ProductUpdateInput!, $media: [CreateMediaInput!]) {
  productUpdate(product: $product, media: $media) {
    product { id }
    userErrors { field message }
  }
}
"""


def attach_image(product_id, raw, filename, alt=''):
    """Upload JPEG bytes straight to Shopify and add them to the product. Needs no public URL on our side.

    Shopify processes the image after this returns, so a bad image would show up in Shopify admin, not here.
    """
    staged = graphql(STAGED_MUTATION, {'input': [{'resource': 'PRODUCT_IMAGE', 'filename': filename, 'mimeType': 'image/jpeg', 'httpMethod': 'PUT'}]})['stagedUploadsCreate']
    raise_user_errors(staged)
    target = staged['stagedTargets'][0]
    put_file(target['url'], raw, {p['name']: p['value'] for p in target['parameters']})
    result = graphql(ATTACH_MUTATION, {
        'product': {'id': product_gid(product_id)},
        'media': [{'originalSource': target['resourceUrl'], 'alt': alt[:255], 'mediaContentType': 'IMAGE'}],
    })['productUpdate']
    raise_user_errors(result)


SET_STOCK_MUTATION = """
mutation SetStock($input: InventorySetQuantitiesInput!, $key: String!) {
  inventorySetQuantities(input: $input) @idempotent(key: $key) {
    userErrors { code field message }
  }
}
"""


def set_available(inventory_item_gid, quantity):
    """Set the 'available' count at our location (overwrites whatever Shopify had: our shelf count is the truth)."""
    result = graphql(SET_STOCK_MUTATION, {
        'key': str(uuid.uuid4()),
        'input': {
            'name': 'available',
            'reason': 'correction',
            'quantities': [{'inventoryItemId': inventory_item_gid, 'locationId': location_gid(), 'quantity': quantity, 'changeFromQuantity': None}],
        },
    })['inventorySetQuantities']
    raise_user_errors(result)


STOCK_QUERY = """
query Stock($ids: [ID!]!, $location: ID!) {
  nodes(ids: $ids) {
    ... on Product {
      id
      variants(first: 1) { nodes { inventoryItem { inventoryLevel(locationId: $location) { quantities(names: ["available"]) { quantity } } } } }
    }
  }
}
"""


def available_stock(product_ids, timeout=None):
    """{product_id: available units at our location} for the given numeric IDs.

    A product that exists but is not stocked at our location maps to None. Products gone from Shopify are left out.
    """
    found = {}
    ids = list(dict.fromkeys(str(p) for p in product_ids))
    for start in range(0, len(ids), STOCK_BATCH):
        batch = ids[start:start + STOCK_BATCH]
        nodes = graphql(STOCK_QUERY, {'ids': [product_gid(p) for p in batch], 'location': location_gid()}, timeout=timeout)['nodes']
        for node in nodes:
            if node is None:
                continue  # Shopify has no such product
            variants = node.get('variants', {}).get('nodes') or []
            level = variants[0]['inventoryItem']['inventoryLevel'] if variants else None
            found[numeric_id(node['id'])] = max(int(level['quantities'][0]['quantity']), 0) if level and level['quantities'] else None
    return found
