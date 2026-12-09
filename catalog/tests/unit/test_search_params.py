"""
Validation of the search query string and its translation into criteria.
No database: none of these requests filters by category.
"""

from decimal import Decimal

import pytest

from catalog.search import DatabaseProductSearch, Ordering, SearchCriteria
from catalog.serializers import MAX_SEARCH_WORDS, ProductSearchParamsSerializer


def criteria(**params):
    serializer = ProductSearchParamsSerializer(data=params)
    assert serializer.is_valid(), serializer.errors
    return serializer.to_criteria()


def errors(**params):
    serializer = ProductSearchParamsSerializer(data=params)
    assert not serializer.is_valid()
    return serializer.errors


def test_no_parameters_mean_no_criteria():
    assert criteria() == SearchCriteria()


def test_defaults_include_subcategories_and_order_by_title():
    found = criteria()

    assert found.include_subcategories is True
    assert found.ordering is Ordering.TITLE


def test_all_parameters_are_translated():
    assert criteria(
        q="кисело мляко",
        min_price="1",
        max_price="2.50",
        include_subcategories="false",
        ordering="-price",
    ) == SearchCriteria(
        query="кисело мляко",
        min_price=Decimal("1"),
        max_price=Decimal("2.50"),
        include_subcategories=False,
        ordering=Ordering.PRICE_DESC,
    )


def test_prices_are_decimals_not_floats():
    found = criteria(min_price="0.10")

    assert isinstance(found.min_price, Decimal)
    assert found.min_price == Decimal("0.10")


@pytest.mark.parametrize("min_price, max_price", [("1", "1"), ("0", "0"), ("0.99", "1.00")])
def test_valid_price_ranges(min_price, max_price):
    assert criteria(min_price=min_price, max_price=max_price).max_price == Decimal(max_price)


def test_inverted_price_range_is_reported_on_max_price():
    assert "max_price" in errors(min_price="2", max_price="1.99")


@pytest.mark.parametrize("price", ["-0.01", "abc", "1.999", "100000000.00", ""])
def test_invalid_prices_are_rejected(price):
    assert "min_price" in errors(min_price=price)


@pytest.mark.parametrize("ordering", [ordering.value for ordering in Ordering])
def test_every_ordering_is_accepted(ordering):
    assert criteria(ordering=ordering).ordering == Ordering(ordering)


@pytest.mark.parametrize("ordering", ["popularity", "Price", "price ", "id", ""])
def test_unknown_orderings_are_rejected(ordering):
    assert "ordering" in errors(ordering=ordering)


@pytest.mark.parametrize(
    "value, expected", [("true", True), ("1", True), ("false", False), ("0", False)]
)
def test_include_subcategories_values(value, expected):
    assert criteria(include_subcategories=value).include_subcategories is expected


def test_word_limit_is_inclusive():
    assert criteria(q=" ".join(["мляко"] * MAX_SEARCH_WORDS)).query
    assert "q" in errors(q=" ".join(["мляко"] * (MAX_SEARCH_WORDS + 1)))


def test_query_length_limit():
    assert criteria(q="x" * 100).query
    assert "q" in errors(q="x" * 101)


def test_blank_query_means_no_text_criterion():
    assert criteria(q="   ").query == ""


@pytest.mark.parametrize("ordering", list(Ordering))
def test_every_ordering_has_a_total_database_order(ordering):
    # A new Ordering value without a database order would fail at runtime.
    order_by = DatabaseProductSearch.ORDER_BY[ordering]

    assert order_by[-1] in ("id", "-id")
