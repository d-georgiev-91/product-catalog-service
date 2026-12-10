"""
Deleting uploaded images that no product uses.

An image uploaded but never attached, or replaced by another one, would stay
in storage forever. Run daily by Celery beat (catalog.tasks) and by hand with
the delete_unused_images management command.
"""

import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from catalog.models import Image

logger = logging.getLogger(__name__)


def delete_unused_images(older_than: timedelta, now=None) -> int:
    """Deletes images uploaded before now - older_than that no product uses.

    Returns how many were deleted. Running it again deletes nothing more, so a
    task that is delivered twice does no harm.
    """
    cutoff = (now or timezone.now()) - older_than
    # A lookup across a relation ignores the default manager, so a soft-deleted
    # product still counts as using its image: deleting the image would break
    # the row, and the foreign key would refuse it anyway.
    candidates = list(
        Image.objects.filter(created_at__lt=cutoff, products__isnull=True).values_list(
            "pk", flat=True
        )
    )
    deleted = [pk for pk in candidates if delete_if_unused(pk)]
    if deleted:
        logger.info(
            "Deleted unused images",
            extra={"event": "unused_images_deleted", "count": len(deleted), "ids": deleted},
        )
    return len(deleted)


def delete_if_unused(pk) -> bool:
    """Deletes one image unless a product has started using it meanwhile."""
    try:
        with transaction.atomic():
            image = Image.objects.filter(pk=pk).first()
            if image is None:  # already gone, e.g. a second run at the same time
                return False
            name = image.file.name
            # Django checks for products first (PROTECT); the database's
            # foreign key catches one attached in the instant after that check.
            image.delete()
            # The file goes only once the row is gone for good. If deleting the
            # file fails, a file nobody can reach is left, which is harmless
            # (robust: logged, and the other images are still cleaned up); the
            # other order could leave a row pointing to a missing file.
            transaction.on_commit(lambda: image.file.storage.delete(name), robust=True)
    except IntegrityError:  # Django's ProtectedError is one too
        return False
    return True
