import pytest
from django.db import IntegrityError
from django.utils import timezone

from catalog.models import Category, Product


def soft_delete(instance):
    instance.deleted_at = timezone.now()
    instance.save()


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


def test_default_manager_hides_deleted_rows(make_category):
    kept = make_category("Dairy")
    deleted = make_category("Bakery")
    soft_delete(deleted)

    assert list(Category.objects.all()) == [kept]
    assert set(Category.all_objects.all()) == {kept, deleted}


def test_deleted_product_releases_its_sku(make_category, make_product):
    category = make_category()
    old = make_product(category, sku="MILK-1")
    soft_delete(old)

    new = make_product(category, sku="MILK-1")

    assert Product.all_objects.filter(sku="MILK-1").count() == 2
    assert list(Product.objects.filter(sku="MILK-1")) == [new]


def test_deleted_category_releases_its_name(make_category):
    parent = make_category("Dairy")
    old = make_category("Yogurt", parent=parent)
    soft_delete(old)

    make_category("Yogurt", parent=parent)

    assert Category.all_objects.filter(name="Yogurt").count() == 2
