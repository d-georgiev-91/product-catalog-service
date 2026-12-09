from django.core.validators import MinValueValidator, RegexValidator
from django.db import models

sku_validator = RegexValidator(
    regex=r"^[A-Z0-9]+(-[A-Z0-9]+)*$",
    message="SKU may contain only uppercase letters, digits and single hyphens.",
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


class Category(TimestampedModel, VersionedModel):
    name = models.CharField(max_length=100)
    # PROTECT: a category with subcategories cannot be deleted by accident.
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="children",
    )

    class Meta:
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(
                fields=["parent", "name"],
                name="unique_category_name_per_parent",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class Product(TimestampedModel, VersionedModel):
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    image = models.URLField(max_length=500, blank=True)
    sku = models.CharField(max_length=64, unique=True, validators=[sku_validator])
    # Decimal, never float: prices must be exact. Currency is EUR.
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
    )
    # PROTECT: a category that still has products cannot be deleted.
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    is_active = models.BooleanField(default=True)

    class Meta:
        indexes = [
            models.Index(fields=["price"]),
            models.Index(fields=["title"]),
            models.Index(fields=["is_active"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(price__gte=0),
                name="product_price_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.sku} {self.title}"
