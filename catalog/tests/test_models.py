import pytest
from django.db import IntegrityError

from catalog.models import Category


def test_new_category_starts_at_version_one(make_category):
    assert make_category().version == 1


def test_every_save_increments_the_version(make_category):
    category = make_category()

    category.name = "Dairy products"
    category.save()
    category.save()

    category.refresh_from_db()
    assert category.version == 3


def test_save_with_update_fields_still_stores_the_new_version(make_category):
    category = make_category()

    category.name = "Dairy products"
    category.save(update_fields=["name"])

    category.refresh_from_db()
    assert category.version == 2


def test_database_rejects_negative_price(make_category, make_product):
    with pytest.raises(IntegrityError):
        make_product(make_category(), price=-1)


def test_database_rejects_duplicate_sku(make_category, make_product):
    category = make_category()
    make_product(category, sku="MILK-1")

    with pytest.raises(IntegrityError):
        make_product(category, sku="MILK-1")


def test_database_rejects_duplicate_name_under_the_same_parent(make_category):
    parent = make_category("Dairy")
    Category.objects.create(name="Yogurt", parent=parent)

    with pytest.raises(IntegrityError):
        Category.objects.create(name="YOGURT", parent=parent)
