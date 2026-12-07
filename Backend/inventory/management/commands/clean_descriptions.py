"""Turn book descriptions saved with HTML tags into plain text (descriptions are cleaned when saved since then).

    python manage.py clean_descriptions                 # dry run: how many would change, a few examples
    python manage.py clean_descriptions --apply         # save the cleaned descriptions
    python manage.py clean_descriptions --apply --shopify
        # also send the cleaned description to the Shopify product of approved books (live / out of stock)
"""

from django.core.management.base import BaseCommand

from integrations.metadata.parsing import clean_description
from inventory.constants import BookStatus
from inventory.models import Book

ON_SHOPIFY = (BookStatus.LIVE, BookStatus.OUT_OF_STOCK)


class Command(BaseCommand):
    help = 'Remove HTML tags from saved book descriptions (dry run unless --apply).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Save the cleaned descriptions.')
        parser.add_argument('--shopify', action='store_true', help='With --apply: also update the Shopify product description of approved books.')

    def handle(self, *args, apply=False, shopify=False, **options):
        changed = []
        for book in Book.objects.exclude(description='').only('id', 'title', 'description', 'status', 'product_id').iterator(chunk_size=500):
            clean = clean_description(book.description)
            if clean != book.description:
                changed.append((book, clean))
        self.stdout.write(f'{len(changed)} description(s) to clean.')
        for book, clean in changed[:5]:
            self.stdout.write(f'  #{book.pk} {book.title[:50]}: {book.description[:70]!r} -> {clean[:70]!r}')
        if not apply:
            self.stdout.write('Dry run: nothing saved. Add --apply to save.')
            return

        for book, clean in changed:
            Book.objects.filter(pk=book.pk).update(description=clean)
        self.stdout.write(self.style.SUCCESS(f'Saved {len(changed)} cleaned description(s).'))
        if not shopify:
            return

        from integrations.shopify.products import set_description  # here: only needed with --shopify

        sent = 0
        for book, _ in changed:
            if book.status in ON_SHOPIFY and book.product_id:
                full = Book.objects.get(pk=book.pk)  # the product description also lists dimensions, author, ISBN...
                set_description(full.product_id, full)
                sent += 1
        self.stdout.write(self.style.SUCCESS(f'Sent {sent} description(s) to Shopify.'))
