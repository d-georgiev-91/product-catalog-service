from django.core.validators import MinValueValidator, RegexValidator
from django.db import models

sku_validator = RegexValidator(
    regex=r"^[A-Z0-9]+(-[A-Z0-9]+)*$",
    message="SKU may contain only uppercase letters, digits and single hyphens.",
)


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


class VersionedModel(models.Model):
    # Changes on every update, so clients can detect concurrent modifications
    # (optimistic concurrency, like rowversion in SQL Server).
    version = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            self.version += 1
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "version"}
        super().save(*args, **kwargs)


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


class Category(TimestampedModel, VersionedModel, SoftDeleteModel):
    name = models.CharField(max_length=100)
    # PROTECT: a category with subcategories cannot be removed from the
    # database by accident; the API also refuses to soft delete it.
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="children",
    )
    active_name = models.GeneratedField(
        expression=active_value("name"),
        output_field=models.CharField(max_length=100, null=True),
        db_persist=True,
    )

    # Extends the parent Meta, which is not inherited automatically, so the
    # default manager stays the one that hides deleted rows.
    class Meta(SoftDeleteModel.Meta):
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(
                fields=["parent", "active_name"],
                name="unique_active_category_name_per_parent",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class Product(TimestampedModel, VersionedModel, SoftDeleteModel):
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    image = models.URLField(max_length=500, blank=True)
    sku = models.CharField(max_length=64, validators=[sku_validator])
    active_sku = models.GeneratedField(
        expression=active_value("sku"),
        output_field=models.CharField(max_length=64, null=True),
        db_persist=True,
    )
    # Decimal, never float: prices must be exact. Currency is EUR.
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
    )
    # PROTECT: a category that still has products cannot be removed.
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    is_active = models.BooleanField(default=True)

    class Meta(SoftDeleteModel.Meta):
        indexes = [
            models.Index(fields=["price"]),
            models.Index(fields=["title"]),
            models.Index(fields=["is_active"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["active_sku"], name="unique_active_product_sku"),
            models.CheckConstraint(
                condition=models.Q(price__gte=0),
                name="product_price_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.sku} {self.title}"
