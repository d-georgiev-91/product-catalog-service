"""
Rules spanning more than one row hold under concurrent requests: an active
product or subcategory never ends up in a deleted category, and concurrent
category moves never create a cycle.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.concurrency import OptimisticConcurrencyMixin
from catalog.models import Category, CategoryTreeLock, Product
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


@pytest.mark.parametrize("parent_name", [None, "Food"], ids=["root", "subcategory"])
def test_duplicate_name_saved_after_validation_is_a_conflict(
    api_client, make_category, monkeypatch, parent_name
):
    parent = make_category(parent_name) if parent_name else None
    original_validate = CategorySerializer.validate

    def validate_while_someone_creates_the_same_name(self, attrs):
        # Both requests have passed the duplicate check; the other one saves first.
        attrs = original_validate(self, attrs)
        Category.objects.create(name="Dairy", parent=parent)
        return attrs

    monkeypatch.setattr(
        CategorySerializer, "validate", validate_while_someone_creates_the_same_name
    )

    response = api_client.post(
        reverse("category-list"),
        {"name": "dairy", "parent": parent.pk if parent else None},
        format="json",
    )

    assert response.status_code == 409
    assert Category.objects.filter(name="Dairy", parent=parent).count() == 1


def test_rename_to_a_root_name_saved_after_validation_is_a_conflict(
    api_client, make_category, monkeypatch
):
    bakery = make_category("Bakery")
    original_validate = CategorySerializer.validate

    def validate_while_someone_creates_the_same_name(self, attrs):
        attrs = original_validate(self, attrs)
        Category.objects.create(name="Dairy")
        return attrs

    monkeypatch.setattr(
        CategorySerializer, "validate", validate_while_someone_creates_the_same_name
    )

    response = api_client.patch(
        reverse("category-detail", args=[bakery.pk]),
        {"name": "Dairy"},
        format="json",
        **if_match(bakery),
    )

    assert response.status_code == 409
    assert Category.objects.get(pk=bakery.pk).name == "Bakery"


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


# Category moves: two moves that are each valid alone, X under Y and Y under X,
# must never both succeed.


def move_request(category, parent):
    return lambda client: client.patch(
        reverse("category-detail", args=[category.pk]),
        {"parent": parent.pk},
        format="json",
        **if_match(category),
    )


def assert_no_cycle(*categories):
    # Walks independently of would_create_cycle(), so the code under test does
    # not check itself.
    for category in categories:
        seen = []
        parent_id = Category.all_objects.get(pk=category.pk).parent_id
        while parent_id is not None and parent_id not in seen:
            seen.append(parent_id)
            parent_id = Category.all_objects.get(pk=parent_id).parent_id
        assert category.pk not in seen
        assert parent_id is None


def test_move_is_rejected_when_an_opposite_move_is_saved_after_validation(
    api_client, make_category, monkeypatch
):
    x = make_category("X")
    y = make_category("Y")
    original_validate = CategorySerializer.validate

    def validate_while_someone_moves_y_under_x(self, attrs):
        attrs = original_validate(self, attrs)
        Category.objects.filter(pk=y.pk).update(parent=x)
        return attrs

    monkeypatch.setattr(CategorySerializer, "validate", validate_while_someone_moves_y_under_x)

    response = move_request(x, y)(api_client)

    assert response.status_code == 400
    assert "parent" in response.data
    assert Category.objects.get(pk=x.pk).parent is None


class TreeLockSpy:
    def __init__(self, monkeypatch):
        self.calls = 0
        original = CategoryTreeLock.acquire.__func__

        def acquire(cls):
            self.calls += 1
            original(cls)

        monkeypatch.setattr(CategoryTreeLock, "acquire", classmethod(acquire))


def test_move_takes_the_tree_lock(api_client, make_category, monkeypatch):
    spy = TreeLockSpy(monkeypatch)
    category = make_category("Yogurt")
    parent = make_category("Dairy")

    response = move_request(category, parent)(api_client)

    assert response.status_code == 200
    assert spy.calls == 1


def test_move_to_the_root_takes_the_tree_lock(api_client, make_category, monkeypatch):
    spy = TreeLockSpy(monkeypatch)
    category = make_category("Yogurt", parent=make_category("Dairy"))

    response = api_client.patch(
        reverse("category-detail", args=[category.pk]),
        {"parent": None},
        format="json",
        **if_match(category),
    )

    assert response.status_code == 200
    assert Category.objects.get(pk=category.pk).parent is None
    assert spy.calls == 1


@pytest.mark.parametrize(
    "method, data",
    [("patch", {"name": "Yogurts"}), ("put", {"name": "Yogurts", "parent": "same"})],
    ids=["rename", "put-with-the-same-parent"],
)
def test_changes_that_keep_the_parent_do_not_wait_for_moves(
    api_client, make_category, monkeypatch, method, data
):
    spy = TreeLockSpy(monkeypatch)
    parent = make_category("Dairy")
    category = make_category("Yogurt", parent=parent)
    if data.get("parent") == "same":
        data = {**data, "parent": parent.pk}

    response = getattr(api_client, method)(
        reverse("category-detail", args=[category.pk]), data, format="json", **if_match(category)
    )

    assert response.status_code == 200
    assert spy.calls == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_opposite_moves_never_create_a_cycle(monkeypatch):
    x = Category.objects.create(name="X")
    y = Category.objects.create(name="Y")
    first_checked = threading.Event()
    second_validated = threading.Event()
    second_finished = threading.Event()

    original_update = OptimisticConcurrencyMixin.perform_update

    def update_slowly(self, serializer):
        if serializer.instance.pk == x.pk:
            # X under Y has passed every check and is about to write.
            first_checked.set()
            assert second_validated.wait(WAIT)
            # Y under X has validated against the old tree. Give it time to
            # reach the tree lock and wait there; without the lock it would
            # write its move and commit now.
            second_finished.wait(1)
        original_update(self, serializer)

    original_validate = CategorySerializer.validate

    def validate_and_signal(self, attrs):
        attrs = original_validate(self, attrs)
        if self.instance.pk == y.pk:
            second_validated.set()
        return attrs

    monkeypatch.setattr(OptimisticConcurrencyMixin, "perform_update", update_slowly)
    monkeypatch.setattr(CategorySerializer, "validate", validate_and_signal)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(in_own_connection(move_request(x, y)))
        assert first_checked.wait(WAIT)
        second = pool.submit(in_own_connection(move_request(y, x), second_finished))
        first_response = first.result(WAIT)
        second_response = second.result(WAIT)

    assert first_response.status_code == 200
    assert second_response.status_code == 400
    assert "parent" in second_response.data
    assert Category.objects.get(pk=x.pk).parent_id == y.pk
    assert Category.objects.get(pk=y.pk).parent is None
    assert_no_cycle(x, y)


@pytest.mark.django_db(transaction=True)
def test_concurrent_moves_closing_a_longer_loop_never_create_a_cycle(monkeypatch):
    # X > Y already; moving Z under Y and X under Z at the same time would
    # close the loop X > Y > Z > X.
    x = Category.objects.create(name="X")
    y = Category.objects.create(name="Y", parent=x)
    z = Category.objects.create(name="Z")
    first_checked = threading.Event()
    second_validated = threading.Event()
    second_finished = threading.Event()

    original_update = OptimisticConcurrencyMixin.perform_update

    def update_slowly(self, serializer):
        if serializer.instance.pk == z.pk:
            first_checked.set()
            assert second_validated.wait(WAIT)
            second_finished.wait(1)
        original_update(self, serializer)

    original_validate = CategorySerializer.validate

    def validate_and_signal(self, attrs):
        attrs = original_validate(self, attrs)
        if self.instance.pk == x.pk:
            second_validated.set()
        return attrs

    monkeypatch.setattr(OptimisticConcurrencyMixin, "perform_update", update_slowly)
    monkeypatch.setattr(CategorySerializer, "validate", validate_and_signal)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(in_own_connection(move_request(z, y)))
        assert first_checked.wait(WAIT)
        second = pool.submit(in_own_connection(move_request(x, z), second_finished))
        first_response = first.result(WAIT)
        second_response = second.result(WAIT)

    assert first_response.status_code == 200
    assert second_response.status_code == 400
    assert_no_cycle(x, y, z)
