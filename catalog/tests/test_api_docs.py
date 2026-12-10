"""The OpenAPI schema behind Swagger UI: how the endpoints are grouped."""

import pytest
from django.urls import reverse


@pytest.fixture
def schema(api_client, db):
    return api_client.get(reverse("schema"), {"format": "json"}).json()


def test_endpoints_are_grouped_by_resource(schema):
    groups = {
        operation["operationId"]: operation["tags"]
        for path in schema["paths"].values()
        for operation in path.values()
    }

    assert groups["categories_list"] == ["categories"]
    assert groups["products_list"] == ["products"]
    assert groups["products_search_list"] == ["products"]
    assert groups["images_create"] == ["images"]


def test_every_endpoint_is_in_a_described_group(schema):
    described = {tag["name"] for tag in schema["tags"]}

    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            assert set(operation["tags"]) <= described, f"{method.upper()} {path}"


def test_schema_endpoint_itself_is_not_listed(schema):
    assert "/api/schema/" not in schema["paths"]
