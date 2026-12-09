"""Every error is JSON, also the ones Django answers outside the API views."""

import pytest
from django.test import Client
from django.urls import reverse

from catalog import views


@pytest.fixture
def client():
    # Answer with the error page, as in production, instead of raising.
    return Client(raise_request_exception=False)


@pytest.mark.parametrize("path", ["/api/v1/nope/", "/nope", "/api/v1/products/abc/"])
def test_unknown_url_is_a_json_404(client, db, path):
    response = client.get(path)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not found."}


def test_foreign_host_is_a_json_400(client, db):
    response = client.get(reverse("category-list"), HTTP_HOST="evil.example.com")

    assert response.status_code == 400
    assert response.json() == {"detail": "Bad request."}


def test_unexpected_error_is_a_json_500_without_details(client, db, monkeypatch):
    def broken_search(self, criteria):
        raise ZeroDivisionError("internal detail that must not leak")

    monkeypatch.setattr(type(views.ProductSearchView.product_search), "search", broken_search)

    response = client.get(reverse("product-search"))

    assert response.status_code == 500
    assert response.json() == {"detail": "A server error occurred."}


def test_missing_resource_in_an_api_view_keeps_the_same_shape(client, db):
    response = client.get(reverse("product-detail", args=[999999]))

    assert response.status_code == 404
    assert set(response.json()) == {"detail"}
