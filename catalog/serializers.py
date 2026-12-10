import unicodedata
from decimal import Decimal

from django.db import models
from django.urls import reverse
from rest_framework import serializers

from catalog.exceptions import Conflict
from catalog.images import inspect_image
from catalog.models import (
    MAX_CATEGORY_DEPTH,
    Category,
    Image,
    Product,
    normalize_sku,
    sku_validator,
)
from catalog.search import Ordering, SearchCriteria

# Each word is one more LIKE condition; real queries are a few words long.
MAX_SEARCH_WORDS = 10

CYCLE_MESSAGE = "A category cannot be moved under itself or one of its subcategories."
DEPTH_MESSAGE = f"Categories can be nested at most {MAX_CATEGORY_DEPTH} levels deep."


class NormalizedCharField(serializers.CharField):
    """Text normalized to Unicode NFC, the composed form of every character.

    The same letter can arrive in two forms that look identical: "й" as one
    code point, or as "и" followed by a combining breve (some phones, macOS,
    text copied from PDFs or supplier files). MariaDB's LIKE treats the two
    as different, so a search would silently miss products. Normalizing all
    text on the way in means stored data and queries always use one form.
    """

    def to_internal_value(self, data):
        return unicodedata.normalize("NFC", super().to_internal_value(data))


class IdField(serializers.PrimaryKeyRelatedField):
    """A reference to another record by id, accepting only whole numbers.

    The lookup alone would turn 1.9 into 1 and silently pick a different
    record; DRF's IntegerField converts the value first and rejects it.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("pk_field", serializers.IntegerField())
        super().__init__(**kwargs)


class CatalogModelSerializer(serializers.ModelSerializer):
    # Every text field of a model, present or future, is normalized.
    serializer_field_mapping = {
        **serializers.ModelSerializer.serializer_field_mapping,
        models.CharField: NormalizedCharField,
        models.TextField: NormalizedCharField,
    }
    # Every foreign key, present or future, accepts only whole-number ids.
    serializer_related_field = IdField


class SkuField(serializers.CharField):
    """Accepts SKUs in any letter case and stores them uppercase.

    Normalizing before the format validator runs means "milk-1" is accepted
    as "MILK-1" instead of being rejected for its lowercase letters.
    """

    def to_internal_value(self, data):
        return normalize_sku(super().to_internal_value(data))


def image_url(request, image_id: int) -> str:
    """Where an image is served. Built from the id alone, so listing products
    never needs to load their images."""
    path = reverse("image-file", args=[image_id])
    return request.build_absolute_uri(path) if request is not None else path


class ImageSerializer(serializers.ModelSerializer):
    file = serializers.FileField(write_only=True)
    url = serializers.SerializerMethodField()

    class Meta:
        model = Image
        fields = ["id", "file", "url", "format", "width", "height", "size", "created_at"]
        read_only_fields = ["id", "format", "width", "height", "size", "created_at"]

    def get_url(self, image) -> str:
        return image_url(self.context.get("request"), image.pk)

    def validate(self, attrs):
        file = attrs["file"]
        try:
            info = inspect_image(file)
        except serializers.ValidationError as error:
            raise serializers.ValidationError({"file": error.detail}) from None
        # Stored as read from the content, not as the client described it.
        return {
            "file": file,
            "format": info.format,
            "width": info.width,
            "height": info.height,
            "size": file.size,
        }


class CategorySerializer(CatalogModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "parent", "version", "created_at", "updated_at"]
        read_only_fields = ["id", "version", "created_at", "updated_at"]
        # Uniqueness is checked in validate(): the generated validator would
        # answer with 400 instead of 409 and would miss duplicates at the root.
        validators = []

    def validate_parent(self, parent):
        # A new category has no subcategories, so only a move can create a
        # cycle. The view repeats both checks under a lock, against changes to
        # the tree happening at the same time; these fail fast.
        category = self.instance or Category()
        if self.instance is not None and category.would_create_cycle(parent):
            raise serializers.ValidationError(CYCLE_MESSAGE)
        if category.would_be_too_deep(parent):
            raise serializers.ValidationError(DEPTH_MESSAGE)
        return parent

    def validate(self, attrs):
        name = attrs.get("name", getattr(self.instance, "name", None))
        parent = attrs["parent"] if "parent" in attrs else getattr(self.instance, "parent", None)

        # The database collation compares case-insensitively, so "Dairy" and
        # "dairy" count as the same name. The unique constraint cannot catch
        # duplicates at the root, because NULL parents never compare equal.
        siblings = Category.objects.filter(parent=parent, name=name)
        if self.instance is not None:
            siblings = siblings.exclude(pk=self.instance.pk)
        if siblings.exists():
            raise Conflict(f'A category named "{name}" already exists at this level.')
        return attrs


class ProductSerializer(CatalogModelSerializer):
    sku = SkuField(max_length=64, validators=[sku_validator])
    # Saves clients a request per product when they display the category.
    category_name = serializers.CharField(source="category.name", read_only=True)
    # Clients send the image id; responses also give its URL.
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id",
            "title",
            "description",
            "image",
            "image_url",
            "sku",
            "price",
            "category",
            "category_name",
            "version",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "version", "created_at", "updated_at"]
        # SKU uniqueness is checked in validate_sku() to answer with 409.
        validators = []

    def get_image_url(self, product) -> str | None:
        # From image_id: listing products never loads their images.
        if product.image_id is None:
            return None
        return image_url(self.context.get("request"), product.image_id)

    def validate_sku(self, sku):
        duplicates = Product.objects.filter(sku=sku)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise Conflict(f'A product with SKU "{sku}" already exists.')
        return sku


class ProductSearchParamsSerializer(serializers.Serializer):
    """Validates the query string of the search endpoint."""

    q = NormalizedCharField(
        required=False,
        allow_blank=True,
        max_length=100,
        help_text="Words that must all appear in the title (any order), or an exact SKU.",
    )
    min_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0"), required=False
    )
    max_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0"), required=False
    )
    category = IdField(queryset=Category.objects.all(), required=False)
    # The default matters: a boolean missing from a query string would
    # otherwise count as false, like an unchecked HTML checkbox.
    include_subcategories = serializers.BooleanField(
        default=True,
        help_text="Also match products in subcategories of the category, at any depth.",
    )

    ordering = serializers.ChoiceField(
        choices=[ordering.value for ordering in Ordering],
        default=Ordering.TITLE.value,
        help_text="Sort order; a minus sign means descending.",
    )

    def validate_q(self, q):
        if len(q.split()) > MAX_SEARCH_WORDS:
            raise serializers.ValidationError(f"Use at most {MAX_SEARCH_WORDS} words.")
        return q

    def validate(self, attrs):
        min_price, max_price = attrs.get("min_price"), attrs.get("max_price")
        if min_price is not None and max_price is not None and min_price > max_price:
            raise serializers.ValidationError(
                {"max_price": ["Must be greater than or equal to min_price."]}
            )
        return attrs

    def to_criteria(self) -> SearchCriteria:
        data = self.validated_data
        category = data.get("category")
        return SearchCriteria(
            query=data.get("q", ""),
            min_price=data.get("min_price"),
            max_price=data.get("max_price"),
            category_id=category.pk if category is not None else None,
            include_subcategories=data["include_subcategories"],
            ordering=Ordering(data["ordering"]),
        )
