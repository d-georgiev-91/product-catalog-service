from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from catalog.models import Category, Product
from catalog.search import DatabaseProductSearch, Ordering, SearchCriteria

SEARCH_URL = reverse("product-search")


@pytest.fixture
def search(db):
    def run(**criteria):
        return list(DatabaseProductSearch().search(SearchCriteria(**criteria)))

    return run


def titles(products):
    return [product.title for product in products]


@pytest.fixture
def catalog(make_category, make_product):
    """Dairy > Yogurt > Goat yogurt, and Bakery, with one product at each level."""
    dairy = make_category("Dairy")
    yogurt = make_category("Yogurt", parent=dairy)
    goat = make_category("Goat yogurt", parent=yogurt)
    bakery = make_category("Bakery")
    make_product(dairy, sku="MILK-1", title="Прясно мляко 3%", price=Decimal("1.99"))
    make_product(yogurt, sku="YOG-1", title="Кисело мляко 2%", price=Decimal("1.20"))
    make_product(goat, sku="GOAT-1", title="Козе кисело мляко", price=Decimal("3.50"))
    make_product(bakery, sku="BREAD-1", title="Бял хляб", price=Decimal("0.99"))
    return {"dairy": dairy, "yogurt": yogurt, "goat": goat, "bakery": bakery}


# Without criteria


def test_no_criteria_returns_every_product_ordered_by_title(search, catalog):
    assert titles(search()) == [
        "Бял хляб",
        "Кисело мляко 2%",
        "Козе кисело мляко",
        "Прясно мляко 3%",
    ]


def test_products_with_the_same_title_are_ordered_by_id(search, make_category, make_product):
    category = make_category()
    first = make_product(category, sku="A-1", title="Milk")
    second = make_product(category, sku="A-2", title="Milk")

    assert [p.pk for p in search()] == [first.pk, second.pk]


@pytest.mark.parametrize("ordering", list(Ordering))
def test_every_order_is_total_so_pages_never_overlap(db, ordering):
    # The database may order equal titles or prices differently from one page
    # request to the next; ending with the id makes every position unique.
    products = DatabaseProductSearch().search(SearchCriteria(ordering=ordering))

    assert products.query.order_by[-1] in ("id", "-id")


def test_deleted_products_are_never_found(search, catalog):
    Product.objects.filter(sku="MILK-1").update(deleted_at=timezone.now())

    assert "Прясно мляко 3%" not in titles(search())
    assert search(query="MILK-1") == []


def test_empty_catalog_returns_no_products(search):
    assert search(query="мляко") == []


# Text query: name


def test_query_matches_part_of_a_word(search, catalog):
    assert titles(search(query="мляк")) == [
        "Кисело мляко 2%",
        "Козе кисело мляко",
        "Прясно мляко 3%",
    ]


@pytest.mark.parametrize("query", ["КИСЕЛО", "кисело", "КиСеЛо"])
def test_query_ignores_letter_case_in_cyrillic(search, catalog, query):
    assert titles(search(query=query)) == ["Кисело мляко 2%", "Козе кисело мляко"]


def test_query_ignores_letter_case_in_latin(search, make_category, make_product):
    make_product(make_category(), sku="COLA-1", title="Coca-Cola Zero")

    assert titles(search(query="coca-COLA")) == ["Coca-Cola Zero"]


def test_every_word_must_appear_in_the_title(search, catalog):
    assert titles(search(query="кисело мляко")) == ["Кисело мляко 2%", "Козе кисело мляко"]
    assert search(query="кисело хляб") == []


def test_words_match_in_any_order(search, catalog):
    assert titles(search(query="мляко козе")) == ["Козе кисело мляко"]


def test_extra_whitespace_between_words_is_ignored(search, catalog):
    assert titles(search(query="  козе    мляко  ")) == ["Козе кисело мляко"]


def test_query_without_matches_returns_no_products(search, catalog):
    assert search(query="шоколад") == []


@pytest.mark.parametrize("query", ["_", "\\"])
def test_like_wildcards_in_the_query_are_matched_literally(search, catalog, query):
    # Unescaped, "_" would match any single character, so every product.
    assert search(query=query) == []


def test_percent_sign_matches_only_titles_containing_it(search, catalog):
    # Unescaped, "%" would match every product.
    assert titles(search(query="%")) == ["Кисело мляко 2%", "Прясно мляко 3%"]
    assert titles(search(query="3%")) == ["Прясно мляко 3%"]


# Text query: SKU


def test_query_finds_a_product_by_its_exact_sku(search, catalog):
    assert titles(search(query="GOAT-1")) == ["Козе кисело мляко"]


def test_sku_in_the_query_ignores_letter_case_and_whitespace(search, catalog):
    assert titles(search(query="  goat-1 ")) == ["Козе кисело мляко"]


def test_part_of_a_sku_does_not_match(search, catalog):
    assert search(query="GOAT") == []


def test_query_finds_products_by_name_and_by_sku_together(search, make_category, make_product):
    category = make_category()
    make_product(category, sku="X-1", title="Product named Y-2")
    make_product(category, sku="Y-2", title="Something else")

    assert titles(search(query="Y-2")) == ["Product named Y-2", "Something else"]


# Price range


def test_min_price_is_inclusive(search, catalog):
    assert titles(search(min_price=Decimal("1.99"))) == ["Козе кисело мляко", "Прясно мляко 3%"]


def test_max_price_is_inclusive(search, catalog):
    assert titles(search(max_price=Decimal("1.20"))) == ["Бял хляб", "Кисело мляко 2%"]


def test_price_range_with_both_bounds(search, catalog):
    assert titles(search(min_price=Decimal("1.00"), max_price=Decimal("2.00"))) == [
        "Кисело мляко 2%",
        "Прясно мляко 3%",
    ]


def test_price_range_of_a_single_price(search, catalog):
    assert titles(search(min_price=Decimal("0.99"), max_price=Decimal("0.99"))) == ["Бял хляб"]


def test_price_range_without_products_returns_nothing(search, catalog):
    assert search(min_price=Decimal("100")) == []


def test_free_products_are_found_from_zero(search, make_category, make_product):
    make_product(make_category(), sku="FREE-1", title="Free sample", price=Decimal("0"))

    assert titles(search(max_price=Decimal("0"))) == ["Free sample"]


# Category


def test_category_includes_all_subcategories_by_default(search, catalog):
    assert titles(search(category_id=catalog["dairy"].pk)) == [
        "Кисело мляко 2%",
        "Козе кисело мляко",
        "Прясно мляко 3%",
    ]


def test_category_in_the_middle_of_the_tree_includes_only_its_own_subtree(search, catalog):
    assert titles(search(category_id=catalog["yogurt"].pk)) == [
        "Кисело мляко 2%",
        "Козе кисело мляко",
    ]


def test_category_without_subcategories_matches_only_itself(search, catalog):
    found = search(category_id=catalog["dairy"].pk, include_subcategories=False)

    assert titles(found) == ["Прясно мляко 3%"]


def test_leaf_category_matches_its_own_products(search, catalog):
    assert titles(search(category_id=catalog["goat"].pk)) == ["Козе кисело мляко"]


def test_category_without_products_returns_nothing(search, catalog, make_category):
    assert search(category_id=make_category("Frozen").pk) == []


def test_subcategory_tree_ends_on_a_cycle_in_broken_data(search, catalog):
    # Cannot happen through the API, which prevents cycles; checks that the
    # recursive query still terminates if the data is ever broken.
    Category.objects.filter(pk=catalog["dairy"].pk).update(parent=catalog["goat"])

    subtree = DatabaseProductSearch._subtree_ids(catalog["dairy"].pk)

    assert sorted(subtree) == sorted(catalog[name].pk for name in ("dairy", "yogurt", "goat"))
    assert len(search(category_id=catalog["dairy"].pk)) == 3


# Ordering


def test_default_order_is_by_title(search, catalog):
    assert titles(search()) == titles(search(ordering=Ordering.TITLE))


def test_order_by_title_descending(search, catalog):
    assert titles(search(ordering=Ordering.TITLE_DESC)) == [
        "Прясно мляко 3%",
        "Козе кисело мляко",
        "Кисело мляко 2%",
        "Бял хляб",
    ]


def test_title_descending_is_the_exact_reverse_of_ascending(search, make_category, make_product):
    # Equal titles are reversed too, so the title index can simply be read
    # backwards instead of sorting the whole table.
    category = make_category()
    for sku, title in [("A-1", "Milk"), ("A-2", "Bread"), ("A-3", "Milk"), ("A-4", "Yogurt")]:
        make_product(category, sku=sku, title=title)

    ascending = [p.pk for p in search(ordering=Ordering.TITLE)]

    assert [p.pk for p in search(ordering=Ordering.TITLE_DESC)] == ascending[::-1]


def test_order_by_price_ascending(search, catalog):
    assert [p.price for p in search(ordering=Ordering.PRICE)] == [
        Decimal("0.99"),
        Decimal("1.20"),
        Decimal("1.99"),
        Decimal("3.50"),
    ]


def test_order_by_price_descending(search, catalog):
    assert [p.price for p in search(ordering=Ordering.PRICE_DESC)] == [
        Decimal("3.50"),
        Decimal("1.99"),
        Decimal("1.20"),
        Decimal("0.99"),
    ]


@pytest.mark.parametrize("ordering", [Ordering.PRICE, Ordering.PRICE_DESC])
def test_equal_prices_are_ordered_by_title(search, make_category, make_product, ordering):
    category = make_category()
    make_product(category, sku="B-1", title="Banana", price=Decimal("1.00"))
    make_product(category, sku="A-1", title="Apple", price=Decimal("1.00"))

    assert titles(search(ordering=ordering)) == ["Apple", "Banana"]


def test_price_order_compares_amounts_not_text(search, make_category, make_product):
    # As text, "10.00" would sort before "9.00".
    category = make_category()
    make_product(category, sku="A-1", title="Ten", price=Decimal("10.00"))
    make_product(category, sku="A-2", title="Nine", price=Decimal("9.00"))

    assert titles(search(ordering=Ordering.PRICE)) == ["Nine", "Ten"]


def test_ordering_applies_to_filtered_results(search, catalog):
    found = search(query="мляко", ordering=Ordering.PRICE_DESC)

    assert titles(found) == ["Козе кисело мляко", "Прясно мляко 3%", "Кисело мляко 2%"]


# Combinations


def test_query_category_and_price_range_combine_with_and(search, catalog):
    found = search(
        query="мляко",
        category_id=catalog["yogurt"].pk,
        min_price=Decimal("2.00"),
        max_price=Decimal("5.00"),
    )

    assert titles(found) == ["Козе кисело мляко"]


def test_sku_query_still_respects_the_other_filters(search, catalog):
    assert search(query="GOAT-1", max_price=Decimal("1.00")) == []
    assert search(query="GOAT-1", category_id=catalog["bakery"].pk) == []


# API: response and wiring


def test_search_returns_a_page_of_products(api_client, catalog):
    response = api_client.get(SEARCH_URL, {"q": "козе"})

    assert response.status_code == 200
    assert response.data["count"] == 1
    assert response.data["next"] is None
    product = response.data["results"][0]
    assert product["sku"] == "GOAT-1"
    assert product["price"] == "3.50"
    assert product["category_name"] == "Goat yogurt"


def test_search_without_parameters_lists_every_product(api_client, catalog):
    response = api_client.get(SEARCH_URL)

    assert response.data["count"] == 4


def test_empty_query_is_ignored(api_client, catalog):
    response = api_client.get(SEARCH_URL, {"q": ""})

    assert response.status_code == 200
    assert response.data["count"] == 4


def test_all_parameters_are_applied(api_client, catalog):
    response = api_client.get(
        SEARCH_URL,
        {
            "q": "мляко",
            "category": catalog["dairy"].pk,
            "include_subcategories": "false",
            "min_price": "1.00",
            "max_price": "2.00",
        },
    )

    assert [p["sku"] for p in response.data["results"]] == ["MILK-1"]


def test_subcategories_are_included_when_the_parameter_is_missing(api_client, catalog):
    response = api_client.get(SEARCH_URL, {"category": catalog["dairy"].pk})

    assert response.data["count"] == 3


@pytest.mark.parametrize("value, expected", [("true", 3), ("1", 3), ("false", 1), ("0", 1)])
def test_include_subcategories_accepts_boolean_values(api_client, catalog, value, expected):
    response = api_client.get(
        SEARCH_URL, {"category": catalog["dairy"].pk, "include_subcategories": value}
    )

    assert response.data["count"] == expected


def test_results_are_paginated(api_client, catalog):
    first = api_client.get(SEARCH_URL, {"q": "мляко", "page_size": 2})
    second = api_client.get(SEARCH_URL, {"q": "мляко", "page_size": 2, "page": 2})

    assert first.data["count"] == 3
    assert len(first.data["results"]) == 2
    assert "q=" in first.data["next"]  # the next link keeps the search parameters
    assert len(second.data["results"]) == 1
    assert second.data["next"] is None


@pytest.mark.parametrize("ordering", ["title", "-title", "price", "-price"])
def test_every_ordering_is_accepted(api_client, catalog, ordering):
    response = api_client.get(SEARCH_URL, {"ordering": ordering})

    assert response.status_code == 200
    assert response.data["count"] == 4


def test_results_are_ordered_by_title_when_no_ordering_is_given(api_client, catalog):
    response = api_client.get(SEARCH_URL)

    assert [p["title"] for p in response.data["results"]] == [
        "Бял хляб",
        "Кисело мляко 2%",
        "Козе кисело мляко",
        "Прясно мляко 3%",
    ]


def test_ordering_is_applied(api_client, catalog):
    response = api_client.get(SEARCH_URL, {"ordering": "-price"})

    assert [p["price"] for p in response.data["results"]] == ["3.50", "1.99", "1.20", "0.99"]


def test_pages_follow_the_chosen_order(api_client, catalog):
    params = {"ordering": "price", "page_size": 2}
    first = api_client.get(SEARCH_URL, params)
    second = api_client.get(SEARCH_URL, {**params, "page": 2})

    prices = [p["price"] for page in (first, second) for p in page.data["results"]]
    assert prices == ["0.99", "1.20", "1.99", "3.50"]
    assert "ordering=price" in first.data["next"]


def test_unknown_parameters_are_ignored(api_client, catalog):
    response = api_client.get(SEARCH_URL, {"color": "red"})

    assert response.status_code == 200
    assert response.data["count"] == 4


def test_search_uses_a_fixed_number_of_queries(
    api_client, catalog, make_product, django_assert_num_queries
):
    for i in range(10):
        make_product(catalog["goat"], sku=f"EXTRA-{i}", title=f"Козе мляко {i}")

    # Category validation, subcategory ids, count, and the page with its
    # categories joined in: never one query per product.
    with django_assert_num_queries(4):
        response = api_client.get(SEARCH_URL, {"category": catalog["dairy"].pk})

    assert response.data["count"] == 13


# API: validation


@pytest.mark.parametrize(
    "params, field",
    [
        ({"min_price": "-0.01"}, "min_price"),
        ({"max_price": "-1"}, "max_price"),
        ({"min_price": "abc"}, "min_price"),
        ({"max_price": "1.999"}, "max_price"),
        ({"min_price": "100000000.00"}, "min_price"),
        ({"min_price": "5", "max_price": "4.99"}, "max_price"),
        ({"category": "abc"}, "category"),
        ({"category": "999999"}, "category"),
        ({"include_subcategories": "maybe"}, "include_subcategories"),
        ({"q": "x" * 101}, "q"),
        ({"q": " ".join(["word"] * 11)}, "q"),
        ({"ordering": "popularity"}, "ordering"),
        ({"ordering": "id"}, "ordering"),
        ({"ordering": "Price"}, "ordering"),
    ],
    ids=[
        "negative-min",
        "negative-max",
        "not-a-number",
        "too-many-decimals",
        "too-large",
        "min-above-max",
        "category-not-a-number",
        "unknown-category",
        "invalid-boolean",
        "query-too-long",
        "too-many-words",
        "unknown-ordering",
        "ordering-by-a-field-not-offered",
        "ordering-is-case-sensitive",
    ],
)
def test_invalid_parameters_are_rejected(api_client, catalog, params, field):
    response = api_client.get(SEARCH_URL, params)

    assert response.status_code == 400
    assert field in response.data


def test_deleted_category_is_rejected(api_client, catalog):
    Category.objects.filter(pk=catalog["bakery"].pk).update(deleted_at=timezone.now())

    response = api_client.get(SEARCH_URL, {"category": catalog["bakery"].pk})

    assert response.status_code == 400
    assert "category" in response.data


def test_equal_min_and_max_price_are_valid(api_client, catalog):
    response = api_client.get(SEARCH_URL, {"min_price": "0.99", "max_price": "0.99"})

    assert response.status_code == 200
    assert response.data["count"] == 1


def test_search_does_not_clash_with_product_ids(api_client, catalog):
    # "search" must not be routed to the product detail view.
    response = api_client.get(reverse("product-list") + "search/")

    assert response.status_code == 200
    assert "results" in response.data
