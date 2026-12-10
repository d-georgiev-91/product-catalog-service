import unicodedata
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from catalog.images import inspect_image
from catalog.management.commands.seed_catalog import CATALOG
from catalog.models import Category, Image, Product, sku_validator


def count(tree):
    """Categories and products described by a part of the seed data."""
    categories = products = 0
    for content in tree.values():
        categories += 1
        if isinstance(content, dict):
            sub_categories, sub_products = count(content)
            categories += sub_categories
            products += sub_products
        else:
            products += len(content)
    return categories, products


def seed():
    output = StringIO()
    call_command("seed_catalog", stdout=output)
    return output.getvalue()


def test_seed_creates_the_whole_catalog(db):
    categories, products = count(CATALOG)

    output = seed()

    assert Category.objects.count() == categories
    assert Product.objects.count() == products
    assert f"Created {categories} categories and {products} products." in output


def test_seeding_twice_creates_nothing_new(db):
    seed()

    output = seed()

    categories, products = count(CATALOG)
    assert Category.objects.count() == categories
    assert Product.objects.count() == products
    # No images were made for products that already existed.
    assert Image.objects.count() == products
    assert "Created 0 categories and 0 products." in output


def test_seeding_keeps_existing_data(db, make_category, make_product):
    make_product(make_category("Own category"), sku="OWN-1")

    seed()

    assert Product.objects.filter(sku="OWN-1").exists()


def test_seeded_products_pass_the_api_validation(db):
    # The command writes through the ORM, not the API, so its data is
    # checked here against the same rules the API enforces.
    seed()

    for product in Product.objects.all():
        try:
            sku_validator(product.sku)
        except ValidationError:
            pytest.fail(f"Invalid SKU {product.sku}")
        assert product.price >= 0
        assert product.price == product.price.quantize(product.price.__class__("0.01"))
        assert product.description
        # A real image that the upload validation would accept, as stored.
        with product.image.file.open("rb") as stored:
            info = inspect_image(File(stored))
        assert (info.format, info.width, info.height) == (
            product.image.format,
            product.image.width,
            product.image.height,
        )
        assert product.image.size == product.image.file.size
        for text in (product.title, product.description):
            assert unicodedata.is_normalized("NFC", text)


def test_seeded_catalog_can_be_searched(db, api_client):
    seed()
    root = Category.objects.get(name="Мляко и яйца", parent=None)
    _, products_under_root = count({"root": CATALOG["Мляко и яйца"]})

    by_name = api_client.get(reverse("product-search"), {"q": "кисело мляко"})
    by_category = api_client.get(reverse("product-search"), {"category": root.pk})

    assert by_name.data["count"] == 4
    assert by_category.data["count"] == products_under_root


def seed_if_empty():
    output = StringIO()
    call_command("seed_catalog", "--if-empty", stdout=output)
    return output.getvalue()


def test_if_empty_seeds_a_new_database(db):
    seed_if_empty()

    assert Product.objects.count() == count(CATALOG)[1]


def test_if_empty_leaves_a_catalog_with_data_untouched(db, make_category, make_product):
    make_product(make_category("Own category"), sku="OWN-1")

    output = seed_if_empty()

    assert Product.objects.count() == 1
    assert "nothing seeded" in output


def test_if_empty_does_not_bring_back_deleted_data(db):
    seed()
    Product.objects.update(deleted_at=timezone.now())
    Category.objects.update(deleted_at=timezone.now())

    seed_if_empty()

    assert not Product.objects.exists()
    assert not Category.objects.exists()


def test_if_empty_treats_categories_alone_as_data(db, make_category):
    make_category("Own category")

    seed_if_empty()

    assert not Product.objects.exists()
