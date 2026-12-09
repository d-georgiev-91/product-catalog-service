import pytest
from django.urls import reverse
from django.utils import timezone

from catalog.models import Category
from catalog.tests.conftest import if_match

LIST_URL = reverse("category-list")


def detail_url(category):
    return reverse("category-detail", args=[category.pk])


def test_create_root_category(api_client, db):
    response = api_client.post(LIST_URL, {"name": "Мляко и яйца"}, format="json")

    assert response.status_code == 201
    assert response.data["name"] == "Мляко и яйца"
    assert response.data["parent"] is None
    assert response.data["version"] == 1


def test_create_subcategory(api_client, make_category):
    parent = make_category("Dairy")

    response = api_client.post(LIST_URL, {"name": "Yogurt", "parent": parent.pk}, format="json")

    assert response.status_code == 201
    assert response.data["parent"] == parent.pk


def test_name_is_trimmed(api_client, db):
    response = api_client.post(LIST_URL, {"name": "  Dairy  "}, format="json")

    assert response.status_code == 201
    assert response.data["name"] == "Dairy"


@pytest.mark.parametrize("payload", [{}, {"name": ""}, {"name": "   "}, {"name": "x" * 101}])
def test_invalid_name_is_rejected(api_client, db, payload):
    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 400
    assert "name" in response.data


def test_unknown_parent_is_rejected(api_client, db):
    response = api_client.post(LIST_URL, {"name": "Yogurt", "parent": 999}, format="json")

    assert response.status_code == 400
    assert "parent" in response.data


def test_duplicate_root_name_is_a_conflict_regardless_of_case(api_client, make_category):
    make_category("Мляко и яйца")

    response = api_client.post(LIST_URL, {"name": "МЛЯКО И ЯЙЦА"}, format="json")

    assert response.status_code == 409


def test_duplicate_name_under_the_same_parent_is_a_conflict(api_client, make_category):
    parent = make_category("Dairy")
    make_category("Yogurt", parent=parent)

    response = api_client.post(LIST_URL, {"name": "yogurt", "parent": parent.pk}, format="json")

    assert response.status_code == 409


def test_same_name_is_allowed_under_different_parents(api_client, make_category):
    dairy = make_category("Dairy")
    vegan = make_category("Vegan")
    make_category("Yogurt", parent=dairy)

    response = api_client.post(LIST_URL, {"name": "Yogurt", "parent": vegan.pk}, format="json")

    assert response.status_code == 201


def test_list_is_paginated_in_creation_order(api_client, make_category):
    for name in ["A", "B", "C"]:
        make_category(name)

    response = api_client.get(LIST_URL, {"page_size": 2})

    assert response.status_code == 200
    assert response.data["count"] == 3
    assert [c["name"] for c in response.data["results"]] == ["A", "B"]
    assert response.data["next"] is not None


def test_page_size_is_capped(api_client, make_category):
    make_category()

    response = api_client.get(LIST_URL, {"page_size": 10_000})

    assert response.status_code == 200
    assert response.data["count"] == 1


def test_retrieve_category(api_client, make_category):
    category = make_category()

    response = api_client.get(detail_url(category))

    assert response.status_code == 200
    assert response.data["id"] == category.pk


def test_retrieve_missing_category(api_client, db):
    response = api_client.get(reverse("category-detail", args=[999]))

    assert response.status_code == 404


def test_rename_with_patch(api_client, make_category):
    category = make_category("Dairy")

    response = api_client.patch(
        detail_url(category), {"name": "Dairy products"}, format="json", **if_match(category)
    )

    assert response.status_code == 200
    category.refresh_from_db()
    assert category.name == "Dairy products"


def test_move_to_another_parent(api_client, make_category):
    old_parent = make_category("Dairy")
    new_parent = make_category("Vegan")
    category = make_category("Yogurt", parent=old_parent)

    response = api_client.patch(
        detail_url(category), {"parent": new_parent.pk}, format="json", **if_match(category)
    )

    assert response.status_code == 200
    category.refresh_from_db()
    assert category.parent == new_parent


def test_put_without_parent_keeps_the_current_parent(api_client, make_category):
    parent = make_category("Dairy")
    category = make_category("Yogurt", parent=parent)

    response = api_client.put(
        detail_url(category), {"name": "Yoghurt"}, format="json", **if_match(category)
    )

    assert response.status_code == 200
    category.refresh_from_db()
    assert category.parent == parent


def test_category_cannot_become_its_own_parent(api_client, make_category):
    category = make_category()

    response = api_client.patch(
        detail_url(category), {"parent": category.pk}, format="json", **if_match(category)
    )

    assert response.status_code == 400
    assert "parent" in response.data


def test_category_cannot_be_moved_under_its_descendant(api_client, make_category):
    root = make_category("Dairy")
    child = make_category("Yogurt", parent=root)
    grandchild = make_category("Goat yogurt", parent=child)

    response = api_client.patch(
        detail_url(root), {"parent": grandchild.pk}, format="json", **if_match(root)
    )

    assert response.status_code == 400
    root.refresh_from_db()
    assert root.parent is None


def test_rename_into_an_existing_sibling_name_is_a_conflict(api_client, make_category):
    make_category("Dairy")
    category = make_category("Bakery")

    response = api_client.patch(
        detail_url(category), {"name": "dairy"}, format="json", **if_match(category)
    )

    assert response.status_code == 409


def test_delete_is_soft(api_client, make_category):
    category = make_category()

    response = api_client.delete(detail_url(category), **if_match(category))

    assert response.status_code == 204
    assert not Category.objects.filter(pk=category.pk).exists()
    assert Category.all_objects.get(pk=category.pk).deleted_at is not None


def test_deleted_category_is_hidden(api_client, make_category):
    category = make_category()
    api_client.delete(detail_url(category), **if_match(category))

    assert api_client.get(detail_url(category)).status_code == 404
    assert api_client.get(LIST_URL).data["count"] == 0


def test_name_of_a_deleted_category_can_be_reused(api_client, make_category):
    category = make_category("Dairy")
    api_client.delete(detail_url(category), **if_match(category))

    response = api_client.post(LIST_URL, {"name": "Dairy"}, format="json")

    assert response.status_code == 201


def test_deleted_category_cannot_be_used_as_parent(api_client, make_category):
    parent = make_category("Dairy")
    api_client.delete(detail_url(parent), **if_match(parent))

    response = api_client.post(LIST_URL, {"name": "Yogurt", "parent": parent.pk}, format="json")

    assert response.status_code == 400
    assert "parent" in response.data


def test_deleted_products_and_subcategories_do_not_block_deletion(
    api_client, make_category, make_product
):
    category = make_category("Dairy")
    child = make_category("Yogurt", parent=category)
    product = make_product(category)
    for instance in (child, product):
        instance.deleted_at = timezone.now()
        instance.save()

    response = api_client.delete(detail_url(category), **if_match(category))

    assert response.status_code == 204


def test_delete_category_with_subcategories_is_a_conflict(api_client, make_category):
    parent = make_category("Dairy")
    make_category("Yogurt", parent=parent)

    response = api_client.delete(detail_url(parent), **if_match(parent))

    assert response.status_code == 409
    assert Category.objects.filter(pk=parent.pk).exists()


def test_delete_category_with_products_is_a_conflict(api_client, make_category, make_product):
    category = make_category()
    make_product(category)

    response = api_client.delete(detail_url(category), **if_match(category))

    assert response.status_code == 409
    assert Category.objects.filter(pk=category.pk).exists()


@pytest.mark.parametrize("parent", [lambda pk: pk + 0.9, lambda pk: True])
def test_parent_id_must_be_a_whole_number(api_client, make_category, parent):
    category = make_category("Dairy")

    response = api_client.post(
        reverse("category-list"), {"name": "Yogurt", "parent": parent(category.pk)}, format="json"
    )

    assert response.status_code == 400
    assert "parent" in response.data
