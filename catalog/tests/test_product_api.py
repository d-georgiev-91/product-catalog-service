from decimal import Decimal

import pytest
from django.urls import reverse

from catalog.models import Product
from catalog.tests.conftest import if_match

LIST_URL = reverse("product-list")


def detail_url(product):
    return reverse("product-detail", args=[product.pk])


@pytest.fixture
def category(make_category):
    return make_category("Dairy")


@pytest.fixture
def image(make_image):
    return make_image()


@pytest.fixture
def payload(category, image):
    return {
        "title": "Прясно мляко 3%",
        "description": "Fresh milk, 1 l",
        "image": image.pk,
        "sku": "MILK-1",
        "price": "1.99",
        "category": category.pk,
    }


def test_create_product(api_client, payload, category, image):
    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 201
    assert response.data["title"] == "Прясно мляко 3%"
    assert response.data["price"] == "1.99"
    assert response.data["category"] == category.pk
    assert response.data["category_name"] == "Dairy"
    assert response.data["image"] == image.pk
    assert response.data["image_url"] == (
        "http://testserver" + reverse("image-file", args=[image.pk])
    )
    assert response["ETag"] == '"1"'


def test_description_and_image_are_optional(api_client, payload):
    del payload["description"], payload["image"]

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 201
    assert response.data["image"] is None
    assert response.data["image_url"] is None


def test_image_can_be_changed_and_removed(api_client, make_product, category, make_image):
    product = make_product(category)
    new_image = make_image("JPEG")

    changed = api_client.patch(
        detail_url(product), {"image": new_image.pk}, format="json", **if_match(product)
    )
    removed = api_client.patch(
        detail_url(product), {"image": None}, format="json", HTTP_IF_MATCH=changed["ETag"]
    )

    assert changed.data["image"] == new_image.pk
    assert changed["ETag"] == '"2"'
    assert (removed.data["image"], removed.data["image_url"]) == (None, None)


def test_one_image_can_be_shared_by_several_products(api_client, payload, image):
    first = api_client.post(LIST_URL, payload, format="json")
    second = api_client.post(LIST_URL, {**payload, "sku": "MILK-2"}, format="json")

    assert first.data["image_url"] == second.data["image_url"]


@pytest.mark.parametrize("field", ["title", "sku", "price", "category"])
def test_required_fields(api_client, payload, field):
    del payload[field]

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 400
    assert field in response.data


def test_sku_is_stored_uppercase_without_surrounding_spaces(api_client, payload):
    payload["sku"] = "  milk-1  "

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 201
    assert response.data["sku"] == "MILK-1"


@pytest.mark.parametrize("sku", ["MILK 1", "MILK--1", "-MILK", "MILK-", "MLK_1", "МЛЯКО-1"])
def test_invalid_sku_format_is_rejected(api_client, payload, sku):
    payload["sku"] = sku

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 400
    assert "sku" in response.data


@pytest.mark.parametrize("sku", ["MILK-1", "milk-1"])
def test_duplicate_sku_is_a_conflict(api_client, payload, make_product, category, sku):
    make_product(category, sku="MILK-1")
    payload["sku"] = sku

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 409


def test_sku_of_a_deleted_product_can_be_reused(api_client, payload, make_product, category):
    old = make_product(category, sku="MILK-1")
    api_client.delete(detail_url(old), **if_match(old))

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 201


@pytest.mark.parametrize("price", ["-0.01", "1.999", "100000000.00", "abc", ""])
def test_invalid_price_is_rejected(api_client, payload, price):
    payload["price"] = price

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 400
    assert "price" in response.data


def test_price_is_exact(api_client, payload):
    payload["price"] = "0.10"

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.data["price"] == "0.10"
    assert Product.objects.get().price == Decimal("0.10")


def test_free_product_is_allowed(api_client, payload):
    payload["price"] = "0"

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 201


def test_unknown_category_is_rejected(api_client, payload):
    payload["category"] = 999

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 400
    assert "category" in response.data


def test_deleted_category_is_rejected(api_client, payload, category):
    api_client.delete(reverse("category-detail", args=[category.pk]), **if_match(category))

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 400
    assert "category" in response.data


@pytest.mark.parametrize(
    "value", [999999, "https://cdn.example.com/milk.jpg", 1.5], ids=["unknown", "url", "fraction"]
)
def test_image_must_be_the_id_of_an_uploaded_image(api_client, payload, value):
    payload["image"] = value

    response = api_client.post(LIST_URL, payload, format="json")

    assert response.status_code == 400
    assert "image" in response.data


def test_list_loads_categories_without_extra_queries(
    api_client, make_product, make_image, category, django_assert_num_queries
):
    for i in range(5):
        product = make_product(category, sku=f"SKU-{i}")
        product.image = make_image()
        product.save()

    # One query to count the products, one to load the page with categories.
    # Image URLs are built from the image ids, so images are never loaded.
    with django_assert_num_queries(2):
        response = api_client.get(LIST_URL)

    assert response.data["count"] == 5
    assert {p["category_name"] for p in response.data["results"]} == {"Dairy"}
    assert all(p["image_url"] for p in response.data["results"])


def test_retrieve_product(api_client, make_product, category):
    product = make_product(category)

    response = api_client.get(detail_url(product))

    assert response.status_code == 200
    assert response.data["sku"] == product.sku


def test_retrieve_missing_product(api_client, db):
    response = api_client.get(reverse("product-detail", args=[999]))

    assert response.status_code == 404


def test_change_price(api_client, make_product, category):
    product = make_product(category, price=Decimal("1.99"))

    response = api_client.patch(
        detail_url(product), {"price": "1.49"}, format="json", **if_match(product)
    )

    assert response.status_code == 200
    assert response.data["price"] == "1.49"
    assert response.data["version"] == 2


def test_keeping_the_own_sku_is_not_a_conflict(api_client, make_product, category):
    product = make_product(category, sku="MILK-1")

    response = api_client.patch(
        detail_url(product), {"sku": "milk-1", "title": "Milk"}, format="json", **if_match(product)
    )

    assert response.status_code == 200


def test_changing_sku_to_another_products_sku_is_a_conflict(api_client, make_product, category):
    make_product(category, sku="MILK-1")
    product = make_product(category, sku="MILK-2")

    response = api_client.patch(
        detail_url(product), {"sku": "MILK-1"}, format="json", **if_match(product)
    )

    assert response.status_code == 409


def test_move_to_another_category(api_client, make_product, make_category, category):
    product = make_product(category)
    other = make_category("Organic")

    response = api_client.patch(
        detail_url(product), {"category": other.pk}, format="json", **if_match(product)
    )

    assert response.status_code == 200
    assert response.data["category_name"] == "Organic"


def test_update_requires_if_match(api_client, make_product, category):
    product = make_product(category)

    response = api_client.patch(detail_url(product), {"price": "1.00"}, format="json")

    assert response.status_code == 428


def test_delete_is_soft_and_hides_the_product(api_client, make_product, category):
    product = make_product(category)

    response = api_client.delete(detail_url(product), **if_match(product))

    assert response.status_code == 204
    assert api_client.get(detail_url(product)).status_code == 404
    assert Product.all_objects.get(pk=product.pk).deleted_at is not None


def test_category_can_be_deleted_after_its_products(api_client, make_product, category):
    product = make_product(category)
    api_client.delete(detail_url(product), **if_match(product))

    response = api_client.delete(
        reverse("category-detail", args=[category.pk]), **if_match(category)
    )

    assert response.status_code == 204


def test_deeply_nested_json_body_is_a_bad_request(api_client, db):
    response = api_client.post(
        reverse("product-list"),
        "[" * 100_000 + "]" * 100_000,
        content_type="application/json",
    )

    assert response.status_code == 400


def test_category_id_must_be_a_whole_number(api_client, make_category):
    category = make_category("Dairy")
    payload = {"title": "Milk", "sku": "MILK-1", "price": "1.00", "category": category.pk + 0.9}

    response = api_client.post(reverse("product-list"), payload, format="json")

    assert response.status_code == 400
    assert "category" in response.data
