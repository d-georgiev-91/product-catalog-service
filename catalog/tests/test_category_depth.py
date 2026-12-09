"""The category tree is at most MAX_CATEGORY_DEPTH levels deep."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.urls import reverse

from catalog.models import MAX_CATEGORY_DEPTH, Category
from catalog.serializers import DEPTH_MESSAGE, CategorySerializer
from catalog.tests.conftest import if_match
from catalog.tests.test_category_integrity import WAIT, in_own_connection


def chain(make_category, levels, name="Level"):
    """A straight line of categories; returns them from the top down."""
    categories, parent = [], None
    for level in range(1, levels + 1):
        parent = make_category(f"{name} {level}", parent)
        categories.append(parent)
    return categories


def create(api_client, name, parent):
    return api_client.post(
        reverse("category-list"), {"name": name, "parent": parent.pk}, format="json"
    )


def move(api_client, category, parent):
    category.refresh_from_db()
    return api_client.patch(
        reverse("category-detail", args=[category.pk]),
        {"parent": parent.pk},
        format="json",
        **if_match(category),
    )


# Measuring the tree


def test_depth_counts_levels_from_the_root(make_category):
    levels = chain(make_category, 3)

    assert Category.depth_of(None) == 0
    assert [Category.depth_of(category) for category in levels] == [1, 2, 3]


def test_height_counts_levels_of_the_subtree(make_category):
    top, middle, bottom = chain(make_category, 3)
    make_category("Sibling of middle", top)

    assert [top.height(), middle.height(), bottom.height()] == [3, 2, 1]
    assert Category().height() == 1


def test_deleted_subcategories_do_not_count_in_height(make_category):
    top, bottom = chain(make_category, 2)
    Category.objects.filter(pk=bottom.pk).update(deleted_at="2026-01-01T00:00:00Z")

    assert top.height() == 1


def test_measuring_stops_past_the_limit(make_category, django_assert_max_num_queries):
    levels = chain(make_category, MAX_CATEGORY_DEPTH + 5)

    with django_assert_max_num_queries(MAX_CATEGORY_DEPTH + 1):
        assert Category.depth_of(levels[-1]) == MAX_CATEGORY_DEPTH + 1
    with django_assert_max_num_queries(MAX_CATEGORY_DEPTH + 1):
        assert levels[0].height() == MAX_CATEGORY_DEPTH + 1


# Creating


def test_category_can_be_created_at_the_deepest_level(api_client, make_category):
    levels = chain(make_category, MAX_CATEGORY_DEPTH - 1)

    response = create(api_client, "Deepest", levels[-1])

    assert response.status_code == 201


def test_category_below_the_deepest_level_is_rejected(api_client, make_category):
    levels = chain(make_category, MAX_CATEGORY_DEPTH)

    response = create(api_client, "Too deep", levels[-1])

    assert response.status_code == 400
    assert response.data == {"parent": [DEPTH_MESSAGE]}
    assert not Category.objects.filter(name="Too deep").exists()


# Moving


def test_subtree_can_be_moved_if_its_deepest_level_still_fits(api_client, make_category):
    levels = chain(make_category, MAX_CATEGORY_DEPTH - 3)
    subtree_top, _, _ = chain(make_category, 3, name="Subtree")

    response = move(api_client, subtree_top, levels[-1])

    assert response.status_code == 200


def test_subtree_is_not_moved_if_its_deepest_level_would_not_fit(api_client, make_category):
    levels = chain(make_category, MAX_CATEGORY_DEPTH - 2)
    subtree_top, _, _ = chain(make_category, 3, name="Subtree")

    response = move(api_client, subtree_top, levels[-1])

    assert response.status_code == 400
    assert response.data == {"parent": [DEPTH_MESSAGE]}
    subtree_top.refresh_from_db()
    assert subtree_top.parent is None


def test_renaming_a_category_at_the_deepest_level_is_allowed(api_client, make_category):
    deepest = chain(make_category, MAX_CATEGORY_DEPTH)[-1]

    response = api_client.patch(
        reverse("category-detail", args=[deepest.pk]),
        {"name": "Renamed", "parent": deepest.parent_id},
        format="json",
        **if_match(deepest),
    )

    assert response.status_code == 200


# Changes to the tree between validation and saving


def change_tree_during_validation(monkeypatch, change):
    original_validate = CategorySerializer.validate

    def validate_while_someone_changes_the_tree(self, attrs):
        # Runs after validate_parent() and before the view saves.
        change()
        return original_validate(self, attrs)

    monkeypatch.setattr(CategorySerializer, "validate", validate_while_someone_changes_the_tree)


def test_create_is_rejected_if_a_move_made_the_parent_too_deep(
    api_client, make_category, monkeypatch
):
    levels = chain(make_category, MAX_CATEGORY_DEPTH - 1)
    other_root = make_category("Other root")
    # Someone moves the whole chain one level down while we validate.
    change_tree_during_validation(
        monkeypatch,
        lambda: Category.objects.filter(pk=levels[0].pk).update(parent=other_root),
    )

    response = create(api_client, "Deepest", levels[-1])

    assert response.status_code == 400
    assert response.data == {"parent": [DEPTH_MESSAGE]}


def test_move_is_rejected_if_a_create_made_the_subtree_too_tall(
    api_client, make_category, monkeypatch
):
    levels = chain(make_category, MAX_CATEGORY_DEPTH - 2)
    subtree_top, subtree_bottom = chain(make_category, 2, name="Subtree")
    # Someone adds a level below the subtree while we validate the move.
    change_tree_during_validation(
        monkeypatch, lambda: Category.objects.create(name="New", parent=subtree_bottom)
    )

    response = move(api_client, subtree_top, levels[-1])

    assert response.status_code == 400
    assert response.data == {"parent": [DEPTH_MESSAGE]}


@pytest.mark.parametrize("levels", [1, MAX_CATEGORY_DEPTH])
def test_search_finds_products_at_every_allowed_depth(
    api_client, make_category, make_product, levels
):
    categories = chain(make_category, levels)
    make_product(categories[-1], sku="DEEP-1")

    response = api_client.get(reverse("product-search"), {"category": categories[0].pk})

    assert [product["sku"] for product in response.data["results"]] == ["DEEP-1"]


@pytest.mark.django_db(transaction=True)
def test_concurrent_create_and_move_never_exceed_the_depth(monkeypatch):
    # Two threads with their own connections, as in test_category_integrity.
    # A subcategory is being added below a subtree while the subtree is being
    # moved: each fits on its own, together they would be one level too deep.
    levels, parent = [], None
    for level in range(MAX_CATEGORY_DEPTH - 2):
        parent = Category.objects.create(name=f"Level {level}", parent=parent)
        levels.append(parent)
    subtree_top = Category.objects.create(name="Subtree top")
    subtree_bottom = Category.objects.create(name="Subtree bottom", parent=subtree_top)

    create_checked = threading.Event()
    move_validated = threading.Event()
    move_finished = threading.Event()
    original_create = CategorySerializer.create

    def create_slowly(self, validated_data):
        # The new subcategory has passed every check and is about to be saved.
        create_checked.set()
        assert move_validated.wait(WAIT)
        # The move has validated against the old subtree. Give it time to
        # reach the tree lock and wait there; without the lock it would save
        # and commit now.
        move_finished.wait(1)
        return original_create(self, validated_data)

    original_validate = CategorySerializer.validate

    def validate_and_signal(self, attrs):
        attrs = original_validate(self, attrs)
        if self.instance is not None:
            move_validated.set()
        return attrs

    monkeypatch.setattr(CategorySerializer, "create", create_slowly)
    monkeypatch.setattr(CategorySerializer, "validate", validate_and_signal)

    def create_request(client):
        return create(client, "New bottom", subtree_bottom)

    def move_request(client):
        return move(client, subtree_top, levels[-1])

    with ThreadPoolExecutor(max_workers=2) as pool:
        created = pool.submit(in_own_connection(create_request))
        assert create_checked.wait(WAIT)
        moved = pool.submit(in_own_connection(move_request, move_finished))
        create_response = created.result(WAIT)
        move_response = moved.result(WAIT)

    assert create_response.status_code == 201
    assert move_response.status_code == 400
    assert move_response.data == {"parent": [DEPTH_MESSAGE]}
    deepest = Category.objects.get(name="New bottom")
    assert Category.depth_of(deepest) <= MAX_CATEGORY_DEPTH
