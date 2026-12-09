"""Which API requests produce which log events."""

import logging
from types import SimpleNamespace

import pytest
from django.db.models import F
from django.urls import reverse
from rest_framework.test import APIClient

from catalog import views
from catalog.models import Product
from catalog.tests.conftest import if_match


@pytest.fixture
def catalog_logs(caplog):
    caplog.set_level(logging.INFO, logger="catalog")
    return caplog


def events(caplog):
    return [getattr(record, "event", None) for record in caplog.records]


@pytest.fixture
def dairy(make_category):
    return make_category("Dairy")


@pytest.fixture
def milk(dairy, make_product):
    return make_product(dairy, sku="MILK-1", title="Fresh milk")


def test_deleting_a_product_is_logged(api_client, milk, catalog_logs):
    api_client.delete(reverse("product-detail", args=[milk.pk]), **if_match(milk))

    [record] = catalog_logs.records
    assert record.event == "deleted"
    assert (record.model, record.id, record.label) == ("Product", milk.pk, str(milk))


def test_deleting_a_category_is_logged(api_client, make_category, catalog_logs):
    empty = make_category("Empty")

    api_client.delete(reverse("category-detail", args=[empty.pk]), **if_match(empty))

    [record] = catalog_logs.records
    assert (record.event, record.model, record.id) == ("deleted", "Category", empty.pk)


def test_refused_delete_is_logged_as_a_conflict_not_as_a_deletion(
    api_client, dairy, milk, catalog_logs
):
    response = api_client.delete(reverse("category-detail", args=[dairy.pk]), **if_match(dairy))

    assert response.status_code == 409
    assert events(catalog_logs) == ["conflict"]


def test_delete_losing_a_race_is_logged_as_precondition_failed_not_as_a_deletion(
    api_client, milk, catalog_logs, monkeypatch
):
    original_get_object = views.ProductDetailView.get_object

    def get_object_while_someone_else_saves(self):
        # Runs after the version check in get_object() and before the UPDATE.
        instance = original_get_object(self)
        Product.objects.filter(pk=milk.pk).update(version=F("version") + 1)
        return instance

    monkeypatch.setattr(views.ProductDetailView, "get_object", get_object_while_someone_else_saves)

    response = api_client.delete(reverse("product-detail", args=[milk.pk]), **if_match(milk))

    assert response.status_code == 412
    assert events(catalog_logs) == ["precondition_failed"]


def test_duplicate_sku_is_logged_as_a_conflict(api_client, dairy, milk, catalog_logs):
    payload = {"title": "Milk", "sku": "MILK-1", "price": "1.00", "category": dairy.pk}

    response = api_client.post(reverse("product-list"), payload, format="json")

    assert response.status_code == 409
    [record] = catalog_logs.records
    assert record.event == "conflict"
    assert "MILK-1" in record.getMessage()
    assert (record.method, record.path) == ("POST", reverse("product-list"))


def test_validation_errors_are_not_logged(api_client, dairy, catalog_logs):
    payload = {"title": "Milk", "sku": "MILK-1", "price": "-1", "category": dairy.pk}

    response = api_client.post(reverse("product-list"), payload, format="json")

    assert response.status_code == 400
    assert catalog_logs.records == []


def test_successful_writes_are_not_logged(api_client, dairy, catalog_logs):
    response = api_client.patch(
        reverse("category-detail", args=[dairy.pk]),
        {"name": "Dairy products"},
        format="json",
        **if_match(dairy),
    )

    assert response.status_code == 200
    assert catalog_logs.records == []


def test_fast_search_is_not_logged(api_client, milk, catalog_logs):
    api_client.get(reverse("product-search"), {"q": "milk"})

    assert catalog_logs.records == []


def test_slow_search_is_logged_with_its_parameters(api_client, milk, catalog_logs, settings):
    settings.SLOW_SEARCH_MS = 0  # every search counts as slow

    api_client.get(reverse("product-search"), {"q": "milk", "ordering": "price"})

    [record] = catalog_logs.records
    assert record.levelno == logging.WARNING
    assert record.event == "slow_search"
    assert record.params == {"q": "milk", "ordering": "price"}
    assert record.count == 1
    assert record.duration_ms >= 0


@pytest.mark.parametrize(("duration", "logged"), [(0.499, False), (0.5, True)])
def test_search_is_slow_from_the_threshold_on(
    api_client, milk, catalog_logs, settings, monkeypatch, duration, logged
):
    settings.SLOW_SEARCH_MS = 500
    clock = iter([100.0, 100.0 + duration])
    # Only the views module sees the fake clock.
    monkeypatch.setattr(views, "time", SimpleNamespace(perf_counter=lambda: next(clock)))

    api_client.get(reverse("product-search"))

    assert events(catalog_logs) == (["slow_search"] if logged else [])
    if logged:
        assert catalog_logs.records[0].duration_ms == 500


def test_rejected_search_is_not_logged_as_slow(api_client, catalog_logs, settings, db):
    settings.SLOW_SEARCH_MS = 0

    response = api_client.get(reverse("product-search"), {"min_price": "-1"})

    assert response.status_code == 400
    assert catalog_logs.records == []


def test_unexpected_error_is_logged_with_its_traceback(milk, caplog, monkeypatch):
    def broken_search(self, criteria):
        raise ZeroDivisionError("division by zero")

    monkeypatch.setattr(type(views.ProductSearchView.product_search), "search", broken_search)
    client = APIClient(raise_request_exception=False)

    response = client.get(reverse("product-search"))

    assert response.status_code == 500
    [record] = [r for r in caplog.records if r.name == "django.request"]
    assert record.levelno == logging.ERROR
    assert record.exc_info[0] is ZeroDivisionError


def test_request_for_a_foreign_host_is_rejected_without_an_error_log(api_client, db):
    # caplog sees records of every logger, so we listen where our console
    # handler does: on the root logger, which the record must never reach.
    reaching_root = []
    listener = logging.Handler()
    listener.emit = reaching_root.append
    logging.getLogger().addHandler(listener)
    try:
        response = api_client.get(reverse("category-list"), HTTP_HOST="evil.example.com")
    finally:
        logging.getLogger().removeHandler(listener)

    assert response.status_code == 400
    assert reaching_root == []
