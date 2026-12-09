"""
Reusable model building blocks, independent of the catalog domain: timestamps,
optimistic concurrency (versions) and soft deletion.
"""

from django.db import models


def active_value(field_name: str):
    """The value of a field for active rows and NULL for deleted ones.

    MariaDB has no partial unique indexes, so uniqueness among active rows is
    enforced with a unique index on a generated column: NULLs never collide,
    which lets a deleted row release its SKU or name for reuse.
    """
    return models.Case(
        models.When(deleted_at__isnull=True, then=models.F(field_name)),
        default=None,
    )


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class StaleObjectError(Exception):
    """The row was changed by someone else after this instance was loaded."""


class VersionedModel(models.Model):
    # Changes on every update, so clients can detect concurrent modifications
    # (optimistic concurrency, like rowversion in SQL Server).
    version = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self._state.adding:
            super().save(*args, **kwargs)
            return
        # Every save is a conditional update, like the API's: it only writes
        # if the row still has the version this instance was loaded with, so
        # code working with a stale instance (a script, a background task)
        # can never silently overwrite a newer change.
        self._expected_version = self.version
        self.version += 1
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "version"}
        # Without force_update, Django would try an INSERT when no row matches.
        kwargs["force_update"] = True
        try:
            super().save(*args, **kwargs)
        except self.NotUpdated:
            self.version = self._expected_version
            raise StaleObjectError(
                f"{type(self).__name__} {self.pk} was changed by someone else "
                f"after version {self.version} was loaded."
            ) from None

    def _do_update(self, base_qs, *args, **kwargs):
        # Django's save() runs its UPDATE through this queryset (internal API,
        # the same hook the django-concurrency library uses). Narrowing it to
        # the expected version keeps the check and the write in one statement.
        # A new object with an explicit primary key also tries an UPDATE
        # first; there is no expected version for it yet.
        if not self._state.adding:
            base_qs = base_qs.filter(version=self._expected_version)
        return super()._do_update(base_qs, *args, **kwargs)


class ActiveManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)


class SoftDeleteModel(models.Model):
    # Deleted rows are kept for history and auditing, but hidden from the API.
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)

    all_objects = models.Manager()
    objects = ActiveManager()

    class Meta:
        abstract = True
        # Every query, related lookup and serializer ignores deleted rows,
        # unless all_objects is used explicitly.
        default_manager_name = "objects"
