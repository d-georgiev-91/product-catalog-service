import uuid

from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models.functions import Coalesce

from catalog.base_models import SoftDeleteModel, TimestampedModel, VersionedModel, active_value

# Real grocery catalogs need about six levels. The limit keeps every walk up
# or down the tree to a few queries, and far below MariaDB's limit of 1000
# iterations for recursive queries, beyond which the subtree search would
# silently miss categories.
MAX_CATEGORY_DEPTH = 10

sku_validator = RegexValidator(
    regex=r"^[A-Z0-9]+(-[A-Z0-9]+)*$",
    message="SKU may contain only uppercase letters, digits and single hyphens.",
)


def normalize_sku(value: str) -> str:
    """SKUs are case-insensitive: "milk-1" means "MILK-1".

    Only ASCII is uppercased. str.upper() would also turn "ß" into "SS" or
    the Turkish "ı" into "I", silently storing a different code than the
    client sent; left as they are, such SKUs fail the format check instead.
    """
    value = value.strip()
    return value.upper() if value.isascii() else value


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
    # The parent for the unique index below, with 0 for root categories: a
    # unique index never treats two NULLs as equal, so on parent_id alone it
    # would let two concurrent requests create the same root category.
    parent_key = models.GeneratedField(
        expression=Coalesce("parent", 0),
        output_field=models.BigIntegerField(),
        db_persist=True,
    )

    # Extends the parent Meta, which is not inherited automatically, so the
    # default manager stays the one that hides deleted rows.
    class Meta(SoftDeleteModel.Meta):
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(
                fields=["parent_key", "active_name"],
                name="unique_active_category_name_per_level",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def would_create_cycle(self, new_parent) -> bool:
        """Whether moving this category under new_parent would make it its own ancestor.

        Walks up by id with fresh queries, so it never trusts related objects
        cached before a lock was taken. A cycle already present in the data is
        also reported, instead of looping forever.
        """
        seen = set()
        ancestor_id = new_parent.pk if new_parent is not None else None
        while ancestor_id is not None:
            if ancestor_id == self.pk or ancestor_id in seen:
                return True
            seen.add(ancestor_id)
            ancestor_id = (
                Category.all_objects.filter(pk=ancestor_id)
                .values_list("parent_id", flat=True)
                .first()
            )
        return False

    @staticmethod
    def depth_of(category) -> int:
        """Levels from the root down to this category; a root is level 1, None is 0.

        Stops counting past the limit, so it stays cheap even on bad data.
        """
        depth = 0
        ancestor_id = category.pk if category is not None else None
        while ancestor_id is not None and depth <= MAX_CATEGORY_DEPTH:
            depth += 1
            ancestor_id = (
                Category.all_objects.filter(pk=ancestor_id)
                .values_list("parent_id", flat=True)
                .first()
            )
        return depth

    def height(self) -> int:
        """Levels in this category's subtree, itself included; a leaf is 1."""
        if self.pk is None:
            return 1
        height, level = 0, [self.pk]
        while level and height <= MAX_CATEGORY_DEPTH:
            height += 1
            level = list(Category.objects.filter(parent_id__in=level).values_list("id", flat=True))
        return height

    def would_be_too_deep(self, new_parent) -> bool:
        """Whether placing this category (and its subtree) under new_parent exceeds the limit."""
        return Category.depth_of(new_parent) + self.height() > MAX_CATEGORY_DEPTH


class CategoryTreeLock(models.Model):
    """A single row locked by every change to the shape of the category tree.

    Moves and creates under a parent run one at a time. Two concurrent moves,
    X under Y and Y under X, would each pass the cycle check and then change
    different rows, leaving a cycle; a move and a create below it would each
    pass the depth check and together exceed it. Such changes are rare, so
    making them wait for each other costs nothing, and the checks are
    repeated under this lock. A row lock is released by commit or rollback
    and works on any database, unlike MariaDB's session-level GET_LOCK().
    """

    def __str__(self) -> str:
        return "category tree lock"

    @classmethod
    def acquire(cls):
        # The row is created on first use; a concurrent creator waits on the
        # unique primary key and then locks the existing row.
        cls.objects.select_for_update().get_or_create(pk=1)


def image_upload_path(image, filename: str) -> str:
    # The client's file name is ignored: it could contain "../" or clash
    # with another upload. A random name with the real format's extension.
    return f"images/{uuid.uuid4().hex}.{image.format.lower()}"


class Image(TimestampedModel):
    """An uploaded product image.

    Images never change: a new picture is a new upload with a new id. That is
    why they need no version or soft delete, and why their URL can be cached
    forever. Where the file lives is up to the storage backend (a local folder
    here; S3 or similar in production, with only a settings change).
    """

    file = models.FileField(upload_to=image_upload_path)
    # What the file really is, as read from its content when it was uploaded.
    format = models.CharField(max_length=10)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    size = models.PositiveIntegerField(help_text="In bytes.")

    def __str__(self) -> str:
        return f"{self.format} {self.width}x{self.height}"

    @property
    def content_type(self) -> str:
        return f"image/{self.format.lower()}"


class Product(TimestampedModel, VersionedModel, SoftDeleteModel):
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    # An uploaded image, by id. Clients get its URL in the response, built
    # from the id alone. PROTECT: an image in use cannot be removed.
    image = models.ForeignKey(
        Image, on_delete=models.PROTECT, null=True, blank=True, related_name="products"
    )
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

    class Meta(SoftDeleteModel.Meta):
        # Price range filters use the first column; sorting by price uses the
        # whole index, so a page is read in order instead of sorting every
        # product. "-price" needs its own index because it sorts price and
        # title in opposite directions.
        indexes = [
            models.Index(fields=["price", "title"]),
            models.Index(fields=["-price", "title"]),
            models.Index(fields=["title"]),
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
