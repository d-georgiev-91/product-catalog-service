"""
The search endpoint on its own, with a fake search backend. No database.

The view depends only on the ProductSearch interface. These tests show it
validates the query string into SearchCriteria, hands them to whatever
backend it is given, and paginates and serializes what comes back, so a
search engine implementation can replace the database one without changing
the view. (The category filter is left to the integration tests: checking
that the category exists needs the database.)
"""

import logging
from decimal import Decimal

import pytest
from rest_framework.test import APIRequestFactory

from catalog.models import Category, Product
from catalog.search import Ordering, ProductSearch, SearchCriteria
from catalog.views import ProductSearchView

URL = "/api/v1/products/search/"


class FakeProductSearch(ProductSearch):
    """Returns the given products in the given order and remembers what it was asked."""

    def __init__(self, products=()):
        self.products = list(products)
        self.calls = []

    def search(self, criteria):
        self.calls.append(criteria)
        return self.products


def products(*titles):
    dairy = Category(id=5, name="Dairy")
    return [
        Product(id=i, title=title, sku=f"SKU-{i}", price=Decimal("1.00"), category=dairy)
        for i, title in enumerate(titles, start=1)
    ]


def get(backend, **params):
    view = ProductSearchView.as_view(product_search=backend)
    return view(APIRequestFactory().get(URL, params))


def test_query_string_becomes_criteria_for_the_backend():
    backend = FakeProductSearch()

    get(
        backend,
        q="  кисело мляко ",
        min_price="1.5",
        max_price="3",
        include_subcategories="false",
        ordering="-price",
    )

    assert backend.calls == [
        SearchCriteria(
            query="кисело мляко",
            min_price=Decimal("1.5"),
            max_price=Decimal("3"),
            include_subcategories=False,
            ordering=Ordering.PRICE_DESC,
        )
    ]


def test_no_parameters_means_default_criteria():
    backend = FakeProductSearch()

    get(backend)

    assert backend.calls == [SearchCriteria()]


@pytest.mark.parametrize(
    "params",
    [
        {"min_price": "5", "max_price": "1"},
        {"min_price": "-1"},
        {"ordering": "popularity"},
        {"q": "x" * 101},
        {"include_subcategories": "maybe"},
    ],
    ids=["min above max", "negative price", "unknown ordering", "query too long", "not a bool"],
)
def test_invalid_parameters_never_reach_the_backend(params):
    backend = FakeProductSearch()

    response = get(backend, **params)

    assert response.status_code == 400
    assert backend.calls == []


def test_results_keep_the_backend_order_and_are_paginated():
    backend = FakeProductSearch(products("Yogurt", "Milk", "Butter"))

    first = get(backend, page_size="2")
    second = get(backend, page_size="2", page="2")

    assert first.status_code == 200
    assert first.data["count"] == 3
    assert [p["title"] for p in first.data["results"]] == ["Yogurt", "Milk"]
    assert "page=2" in first.data["next"]
    assert [p["title"] for p in second.data["results"]] == ["Butter"]
    assert second.data["next"] is None


def test_results_are_serialized_like_every_product_response():
    backend = FakeProductSearch(products("Milk"))

    [product] = get(backend).data["results"]

    assert product["sku"] == "SKU-1"
    assert product["price"] == "1.00"
    assert (product["category"], product["category_name"]) == (5, "Dairy")
    assert product["image_url"] is None


def test_no_results_is_an_empty_page_not_an_error():
    response = get(FakeProductSearch())

    assert response.status_code == 200
    assert (response.data["count"], response.data["results"]) == (0, [])


def test_page_past_the_end_is_a_404():
    response = get(FakeProductSearch(products("Milk")), page="2")

    assert response.status_code == 404


@pytest.mark.parametrize(("threshold_ms", "logged"), [(0, True), (60_000, False)])
def test_slow_search_is_logged_with_what_was_searched(settings, caplog, threshold_ms, logged):
    settings.SLOW_SEARCH_MS = threshold_ms
    caplog.set_level(logging.WARNING, logger="catalog")

    get(FakeProductSearch(products("Milk")), q="milk")

    records = [r for r in caplog.records if getattr(r, "event", None) == "slow_search"]
    assert bool(records) is logged
    if logged:
        assert (records[0].params, records[0].count) == ({"q": "milk"}, 1)
