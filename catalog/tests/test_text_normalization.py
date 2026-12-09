"""
Text is stored and searched in Unicode NFC, so letters that look identical but
arrive decomposed ("и" + combining breve instead of "й") are still found.
"""

import importlib
import unicodedata
from decimal import Decimal

from django.apps import apps
from django.urls import reverse

from catalog.models import Category, Product
from catalog.search import DatabaseProductSearch, SearchCriteria
from catalog.tests.conftest import if_match

COMPOSED = "Био йогурт"
DECOMPOSED = unicodedata.normalize("NFD", COMPOSED)


def is_nfc(text):
    return unicodedata.is_normalized("NFC", text)


def test_the_two_forms_look_the_same_but_differ():
    assert COMPOSED != DECOMPOSED
    assert len(DECOMPOSED) == len(COMPOSED) + 1  # the separate combining breve


def test_database_like_does_not_match_the_other_form(make_category, make_product):
    # Why normalization is needed: MariaDB's LIKE compares code points, so
    # without it a search in one form misses a title stored in the other.
    make_product(make_category(), title=COMPOSED)

    found = DatabaseProductSearch().search(SearchCriteria(query="йогурт"))
    missed = DatabaseProductSearch().search(
        SearchCriteria(query=unicodedata.normalize("NFD", "йогурт"))
    )

    assert len(found) == 1
    assert len(missed) == 0


# Writes through the API


def test_product_text_is_stored_composed(api_client, make_category):
    category = make_category()

    response = api_client.post(
        reverse("product-list"),
        {
            "title": DECOMPOSED,
            "description": unicodedata.normalize("NFD", "Натурален йогурт"),
            "sku": "YOG-1",
            "price": "1.20",
            "category": category.pk,
        },
        format="json",
    )

    assert response.status_code == 201
    product = Product.objects.get(pk=response.data["id"])
    assert product.title == COMPOSED
    assert is_nfc(product.description)


def test_product_update_stores_text_composed(api_client, make_category, make_product):
    product = make_product(make_category())

    response = api_client.patch(
        reverse("product-detail", args=[product.pk]),
        {"title": DECOMPOSED},
        format="json",
        **if_match(product),
    )

    assert response.status_code == 200
    assert Product.objects.get(pk=product.pk).title == COMPOSED


def test_category_name_is_stored_composed(api_client, db):
    response = api_client.post(
        reverse("category-list"), {"name": unicodedata.normalize("NFD", "Йогурти")}, format="json"
    )

    assert response.status_code == 201
    assert Category.objects.get(pk=response.data["id"]).name == "Йогурти"


def test_category_names_differing_only_in_form_are_duplicates(api_client, make_category):
    make_category("Йогурти")

    response = api_client.post(
        reverse("category-list"), {"name": unicodedata.normalize("NFD", "Йогурти")}, format="json"
    )

    assert response.status_code == 409


# Search


def test_decomposed_search_finds_a_composed_title(api_client, make_category, make_product):
    make_product(make_category(), title=COMPOSED)

    response = api_client.get(
        reverse("product-search"), {"q": unicodedata.normalize("NFD", "йогурт")}
    )

    assert response.data["count"] == 1


def test_title_saved_decomposed_is_found_by_a_normal_search(api_client, make_category):
    category = make_category()
    api_client.post(
        reverse("product-list"),
        {"title": DECOMPOSED, "sku": "YOG-1", "price": "1.20", "category": category.pk},
        format="json",
    )

    response = api_client.get(reverse("product-search"), {"q": "йогурт"})

    assert response.data["count"] == 1


# Data saved before normalization existed

migration = importlib.import_module("catalog.migrations.0007_normalize_text_to_nfc")


def test_migration_normalizes_existing_text_and_bumps_the_version(make_category, make_product):
    category = make_category("Dairy")
    product = make_product(category, title="Fresh milk")
    # Written around the API, as older data could have been.
    Category.objects.filter(pk=category.pk).update(name=unicodedata.normalize("NFD", "Йогурти"))
    Product.objects.filter(pk=product.pk).update(
        title=DECOMPOSED, description=unicodedata.normalize("NFD", "Натурален")
    )

    migration.normalize_text_to_nfc(apps, schema_editor=None)

    category.refresh_from_db()
    product.refresh_from_db()
    assert category.name == "Йогурти"
    assert (product.title, product.description) == (COMPOSED, "Натурален")
    assert category.version == 2
    assert product.version == 2


def test_migration_leaves_text_already_composed_untouched(make_category, make_product):
    product = make_product(make_category(), title=COMPOSED, price=Decimal("1.20"))

    migration.normalize_text_to_nfc(apps, schema_editor=None)

    product.refresh_from_db()
    assert product.version == 1


def test_migration_also_normalizes_deleted_rows(make_category):
    category = make_category()
    Category.objects.filter(pk=category.pk).update(
        name=unicodedata.normalize("NFD", "Йогурти"), deleted_at="2026-01-01T00:00:00Z"
    )

    migration.normalize_text_to_nfc(apps, schema_editor=None)

    assert Category.all_objects.get(pk=category.pk).name == "Йогурти"
