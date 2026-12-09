from rest_framework import serializers

from catalog.exceptions import Conflict
from catalog.models import Category, Product, sku_validator


class SkuField(serializers.CharField):
    """Accepts SKUs in any letter case and stores them uppercase.

    Normalizing before the format validator runs means "milk-1" is accepted
    as "MILK-1" instead of being rejected for its lowercase letters.
    """

    def to_internal_value(self, data):
        return super().to_internal_value(data).upper()


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "parent", "version", "created_at", "updated_at"]
        read_only_fields = ["id", "version", "created_at", "updated_at"]
        # Uniqueness is checked in validate(): the generated validator would
        # answer with 400 instead of 409 and would miss duplicates at the root.
        validators = []

    def validate_parent(self, parent):
        if parent is None or self.instance is None:
            return parent
        # Walk up from the new parent: reaching this category means the move
        # would create a cycle. The tree is shallow, so this is a few queries.
        ancestor = parent
        while ancestor is not None:
            if ancestor.pk == self.instance.pk:
                raise serializers.ValidationError(
                    "A category cannot be moved under itself or one of its subcategories."
                )
            ancestor = ancestor.parent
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


class ProductSerializer(serializers.ModelSerializer):
    sku = SkuField(max_length=64, validators=[sku_validator])
    # Saves clients a request per product when they display the category.
    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Product
        fields = [
            "id",
            "title",
            "description",
            "image",
            "sku",
            "price",
            "category",
            "category_name",
            "is_active",
            "version",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "version", "created_at", "updated_at"]
        # SKU uniqueness is checked in validate_sku() to answer with 409.
        validators = []

    def validate_sku(self, sku):
        duplicates = Product.objects.filter(sku=sku)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise Conflict(f'A product with SKU "{sku}" already exists.')
        return sku
