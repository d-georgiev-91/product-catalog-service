"""Celery tasks. Thin: the work itself lives in plain functions with their own tests."""

from datetime import timedelta

from celery import shared_task
from django.conf import settings

from catalog.image_cleanup import delete_unused_images


@shared_task(name="catalog.delete_unused_images")
def delete_unused_images_task() -> int:
    return delete_unused_images(older_than=timedelta(days=settings.UNUSED_IMAGE_RETENTION_DAYS))
