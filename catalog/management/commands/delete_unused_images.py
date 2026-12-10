"""
Deletes uploaded images that no product uses, like the daily Celery task.

    python manage.py delete_unused_images              # older than the setting (30 days)
    python manage.py delete_unused_images --days 7

For running it by hand, or from cron where there is no Celery.
"""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from catalog.image_cleanup import delete_unused_images


class Command(BaseCommand):
    help = "Deletes images that no product uses and that are older than the given number of days."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=settings.UNUSED_IMAGE_RETENTION_DAYS)

    def handle(self, *args, days, **options):
        if days < 1:
            # 0 would delete an image uploaded a moment ago, before the client
            # had a chance to attach it to its product.
            raise CommandError("--days must be at least 1.")
        count = delete_unused_images(older_than=timedelta(days=days))
        self.stdout.write(f"Deleted {count} unused image(s) older than {days} day(s).")
