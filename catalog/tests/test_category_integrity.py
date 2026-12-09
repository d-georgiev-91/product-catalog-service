"""
An active product or subcategory never ends up in a deleted category, even
when the category is deleted at the same moment something is added to it.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.concurrency import OptimisticConcurrencyMixin
from catalog.models import Category, Product
from catalog.serializers import CategorySerializer, ProductSerializer
from catalog.tests.conftest import if_match


def soft_delete(category):
    Category.objects.filter(pk=category.pk).update(deleted_at=timezone.now())


def delete_during_validation(monkeypatch, serializer_class, category):
    """Deletes the category after the request has validated it, before the write."""
    original_validate = serializer_class.validate

    def validate_while_someone_deletes(self, attrs):
        attrs = original_validate(self, attrs)
        soft_delete(category)
        return attrs

    monkeypatch.setattr(serializer_class, "validate", validate_while_someone_deletes)


# Simulated: one connection, the deletion is injected between validation and write.


def test_product_is_not_created_in_a_category_deleted_after_validation(
    api_client, make_category, monkeypatch
):
    category = make_category("Dairy")
    delete_during_validation(monkeypatch, ProductSerializer, category)

    response = api_client.post(
        reverse("product-list"),
        {"title": "Fresh milk", "sku": "MILK-1", "price": "1.99", "category": category.pk},
        format="json",
    )

    assert response.status_code == 400
    assert "category" in response.data
    assert not Product.all_objects.exists()


def test_product_is_not_moved_to_a_category_deleted_after_validation(
    api_client, make_category, make_product, monkeypatch
):
    product = make_product(make_category("Dairy"))
    target = make_category("Bakery")
    delete_during_validation(monkeypatch, ProductSerializer, target)

    response = api_client.patch(
        reverse("product-detail", args=[product.pk]),
        {"category": target.pk},
        format="json",
        **if_match(product),
    )

    assert response.status_code == 400
    assert Product.objects.get(pk=product.pk).category.name == "Dairy"


def test_subcategory_is_not_created_under_a_parent_deleted_after_validation(
    api_client, make_category, monkeypatch
):
    parent = make_category("Dairy")
    delete_during_validation(monkeypatch, CategorySerializer, parent)

    response = api_client.post(
        reverse("category-list"), {"name": "Yogurt", "parent": parent.pk}, format="json"
    )

    assert response.status_code == 400
    assert "parent" in response.data
    assert not Category.all_objects.filter(name="Yogurt").exists()


def test_category_is_not_moved_under_a_parent_deleted_after_validation(
    api_client, make_category, monkeypatch
):
    category = make_category("Yogurt")
    target = make_category("Dairy")
    delete_during_validation(monkeypatch, CategorySerializer, target)

    response = api_client.patch(
        reverse("category-detail", args=[category.pk]),
        {"parent": target.pk},
        format="json",
        **if_match(category),
    )

    assert response.status_code == 400
    assert Category.objects.get(pk=category.pk).parent is None


# Real concurrency: two threads, each with its own database connection. The
# data must be committed for the other connection to see it, hence
# transaction=True. Events force the dangerous interleaving every time.

WAIT = 5  # seconds; only reached when something is broken


def in_own_connection(request, finished=None):
    """Runs a request in a worker thread, which gets its own connection."""

    def run():
        try:
            return request(APIClient())
        finally:
            if finished is not None:
                finished.set()
            connection.close()

    return run


def create_product_request(category):
    return lambda client: client.post(
        reverse("product-list"),
        {"title": "Fresh milk", "sku": "MILK-1", "price": "1.99", "category": category.pk},
        format="json",
    )


def delete_category_request(category):
    return lambda client: client.delete(
        reverse("category-detail", args=[category.pk]), **if_match(category)
    )


def assert_no_active_product_in_a_deleted_category():
    assert not Product.objects.filter(category__deleted_at__isnull=False).exists()


@pytest.mark.django_db(transaction=True)
def test_product_created_while_its_category_is_being_deleted(monkeypatch):
    category = Category.objects.create(name="Dairy")
    deletion_checked = threading.Event()
    creation_validated = threading.Event()
    creation_finished = threading.Event()

    original_destroy = OptimisticConcurrencyMixin.perform_destroy

    def destroy_slowly(self, instance):
        # The deletion has found the category empty and is about to write.
        deletion_checked.set()
        assert creation_validated.wait(WAIT)
        # The creation has seen the category as active. Give it time to reach
        # the lock and wait there; without the lock it would commit now.
        creation_finished.wait(1)
        original_destroy(self, instance)

    original_validate = ProductSerializer.validate

    def validate_and_signal(self, attrs):
        attrs = original_validate(self, attrs)
        creation_validated.set()
        return attrs

    monkeypatch.setattr(OptimisticConcurrencyMixin, "perform_destroy", destroy_slowly)
    monkeypatch.setattr(ProductSerializer, "validate", validate_and_signal)

    with ThreadPoolExecutor(max_workers=2) as pool:
        deletion = pool.submit(in_own_connection(delete_category_request(category)))
        assert deletion_checked.wait(WAIT)
        creation = pool.submit(
            in_own_connection(create_product_request(category), creation_finished)
        )
        deleted = deletion.result(WAIT)
        created = creation.result(WAIT)

    assert deleted.status_code == 204
    assert created.status_code == 400
    assert not Product.all_objects.exists()
    assert_no_active_product_in_a_deleted_category()


@pytest.mark.django_db(transaction=True)
def test_category_deleted_while_a_product_is_being_created_in_it(monkeypatch):
    category = Category.objects.create(name="Dairy")
    about_to_insert = threading.Event()
    deletion_finished = threading.Event()

    original_create = ProductSerializer.create

    def create_slowly(self, validated_data):
        # The creation has seen the category as active and is about to insert.
        # Give the deletion time to reach the lock and wait there; without the
        # lock it would find no products, delete the category and commit now.
        about_to_insert.set()
        deletion_finished.wait(1)
        return original_create(self, validated_data)

    monkeypatch.setattr(ProductSerializer, "create", create_slowly)

    with ThreadPoolExecutor(max_workers=2) as pool:
        creation = pool.submit(in_own_connection(create_product_request(category)))
        assert about_to_insert.wait(WAIT)
        deletion = pool.submit(
            in_own_connection(delete_category_request(category), deletion_finished)
        )
        created = creation.result(WAIT)
        deleted = deletion.result(WAIT)

    assert created.status_code == 201
    assert deleted.status_code == 409
    assert Category.objects.filter(pk=category.pk).exists()
    assert_no_active_product_in_a_deleted_category()
