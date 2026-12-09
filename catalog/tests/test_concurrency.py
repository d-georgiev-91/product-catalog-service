import pytest
from django.db.models import F
from django.urls import reverse

from catalog.models import Category
from catalog.serializers import CategorySerializer
from catalog.tests.conftest import if_match


@pytest.fixture
def category(make_category):
    return make_category("Dairy")


def detail_url(category):
    return reverse("category-detail", args=[category.pk])


def test_create_returns_the_first_version_as_etag(api_client, db):
    response = api_client.post(reverse("category-list"), {"name": "Dairy"}, format="json")

    assert response.status_code == 201
    assert response["ETag"] == '"1"'


def test_retrieve_returns_the_current_version_as_etag(api_client, category):
    category.save()

    response = api_client.get(detail_url(category))

    assert response["ETag"] == '"2"'
    assert response.data["version"] == 2


def test_successful_update_returns_the_new_etag(api_client, category):
    response = api_client.patch(
        detail_url(category), {"name": "Dairy products"}, format="json", **if_match(category)
    )

    assert response.status_code == 200
    assert response["ETag"] == '"2"'


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_change_without_if_match_is_rejected(api_client, category, method):
    response = getattr(api_client, method)(detail_url(category), {"name": "X"}, format="json")

    assert response.status_code == 428
    assert Category.objects.get(pk=category.pk).name == "Dairy"


@pytest.mark.parametrize("header", ['"99"', "garbage"])
@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_change_with_outdated_or_invalid_if_match_is_rejected(api_client, category, method, header):
    response = getattr(api_client, method)(
        detail_url(category), {"name": "X"}, format="json", HTTP_IF_MATCH=header
    )

    assert response.status_code == 412
    assert Category.objects.get(pk=category.pk).name == "Dairy"


def test_second_user_with_the_same_version_cannot_overwrite_the_first(api_client, category):
    seen_by_both = if_match(category)

    first = api_client.patch(
        detail_url(category), {"name": "Renamed by A"}, format="json", **seen_by_both
    )
    second = api_client.patch(
        detail_url(category), {"name": "Renamed by B"}, format="json", **seen_by_both
    )

    assert first.status_code == 200
    assert second.status_code == 412
    assert Category.objects.get(pk=category.pk).name == "Renamed by A"


def test_change_saved_between_the_check_and_the_write_is_detected(
    api_client, category, monkeypatch
):
    original_validate = CategorySerializer.validate

    def validate_while_someone_else_saves(self, attrs):
        # Runs after the version check in get_object() and before the UPDATE.
        Category.objects.filter(pk=category.pk).update(
            name="Saved by someone else", version=F("version") + 1
        )
        return original_validate(self, attrs)

    monkeypatch.setattr(CategorySerializer, "validate", validate_while_someone_else_saves)

    response = api_client.patch(
        detail_url(category), {"name": "Mine"}, format="json", **if_match(category)
    )

    assert response.status_code == 412
    assert Category.objects.get(pk=category.pk).name == "Saved by someone else"


def test_delete_after_a_concurrent_change_is_rejected(api_client, category):
    seen = if_match(category)
    category.save()  # someone else changes it

    response = api_client.delete(detail_url(category), **seen)

    assert response.status_code == 412
    assert Category.objects.filter(pk=category.pk).exists()
