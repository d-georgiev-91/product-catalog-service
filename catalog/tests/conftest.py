from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from catalog.models import Category, Product


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    """Uploaded files go to a temporary folder, never into the project."""
    settings.MEDIA_ROOT = tmp_path / "media"
    return settings.MEDIA_ROOT


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def make_category(db):
    def make(name="Dairy", parent=None):
        return Category.objects.create(name=name, parent=parent)

    return make


@pytest.fixture
def make_product(db):
    def make(category, sku="SKU-1", title="Fresh milk", price=Decimal("1.99")):
        return Product.objects.create(category=category, sku=sku, title=title, price=price)

    return make


def if_match(instance):
    """Headers carrying the ETag of the given instance, as a client would send them."""
    return {"HTTP_IF_MATCH": f'"{instance.version}"'}
