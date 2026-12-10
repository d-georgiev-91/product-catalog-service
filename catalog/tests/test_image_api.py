import re

import pytest
from django.test import Client
from django.urls import reverse

from catalog.models import Image
from catalog.tests.images import image_bytes, upload


def post_image(api_client, file):
    return api_client.post(reverse("image-upload"), {"file": file}, format="multipart")


@pytest.fixture
def uploaded(api_client, db):
    response = post_image(api_client, upload(image_bytes("PNG", size=(40, 30))))
    assert response.status_code == 201
    return response.data


# Uploading


def test_upload_returns_the_image_as_read_from_its_content(api_client, db):
    content = image_bytes("JPEG", size=(40, 30))

    response = post_image(api_client, upload(content, name="photo.png"))

    assert response.status_code == 201
    assert response.data["format"] == "JPEG"
    assert (response.data["width"], response.data["height"]) == (40, 30)
    assert response.data["size"] == len(content)
    assert "file" not in response.data


def test_upload_returns_where_the_image_is_served(uploaded):
    # Like any file URL, and unlike the API resources, without a trailing slash.
    assert uploaded["url"] == f"http://testserver/api/v1/images/{uploaded['id']}/file"


def test_file_url_with_a_trailing_slash_does_not_exist(db, uploaded):
    response = Client(raise_request_exception=False).get(uploaded["url"] + "/")

    assert response.status_code == 404


def test_stored_file_name_never_comes_from_the_client(api_client, db, media_root):
    response = post_image(api_client, upload(image_bytes("PNG"), name="../../etc/passwd.png"))

    stored = Image.objects.get(pk=response.data["id"]).file.name
    assert re.fullmatch(r"images/[0-9a-f]{32}\.png", stored)
    assert (media_root / stored).is_file()
    assert not (media_root.parent / "etc").exists()


def test_two_uploads_of_the_same_name_do_not_overwrite_each_other(api_client, db):
    first = post_image(api_client, upload(image_bytes("PNG"), name="photo.png"))
    second = post_image(api_client, upload(image_bytes("JPEG"), name="photo.png"))

    first_file, second_file = (
        Image.objects.get(pk=response.data["id"]).file.name for response in (first, second)
    )
    assert first_file != second_file


def test_upload_that_is_not_an_image_is_rejected(api_client, db):
    response = post_image(api_client, upload(b"<script>alert(1)</script>", name="photo.png"))

    assert response.status_code == 400
    assert "valid JPEG, PNG or WebP" in str(response.data["file"])
    assert not Image.objects.exists()


def test_upload_without_a_file_is_rejected(api_client, db):
    response = api_client.post(reverse("image-upload"), {}, format="multipart")

    assert response.status_code == 400
    assert "file" in response.data


def test_upload_must_be_multipart(api_client, db):
    response = api_client.post(reverse("image-upload"), {"file": "abc"}, format="json")

    assert response.status_code == 415


def test_oversized_request_is_refused_before_it_is_read(api_client, db, settings):
    settings.IMAGE_MAX_BYTES = 1000

    response = api_client.post(
        reverse("image-upload"),
        {"file": upload(image_bytes("PNG"))},
        format="multipart",
        CONTENT_LENGTH=str(1000 + 64 * 1024 + 1),
    )

    assert response.status_code == 413
    assert not Image.objects.exists()


def test_file_over_the_limit_within_the_request_headroom_is_rejected(api_client, db, settings):
    content = image_bytes("PNG")
    settings.IMAGE_MAX_BYTES = len(content) - 1

    response = post_image(api_client, upload(content))

    assert response.status_code == 400
    assert "file" in response.data


# Reading


def test_image_details_can_be_read_back(api_client, uploaded):
    response = api_client.get(reverse("image-detail", args=[uploaded["id"]]))

    assert response.status_code == 200
    assert response.data == uploaded


def test_file_is_served_with_its_real_type_and_cached_for_a_year(db, uploaded):
    response = Client().get(reverse("image-file", args=[uploaded["id"]]))

    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert response["Cache-Control"] == "public, max-age=31536000, immutable"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert b"".join(response.streaming_content) == Image.objects.get().file.open("rb").read()


def test_file_can_be_checked_with_head(db, uploaded):
    response = Client().head(reverse("image-file", args=[uploaded["id"]]))

    assert response.status_code == 200


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_file_cannot_be_written_to(db, uploaded, method):
    # With CSRF checks on, as for a real client: Django's CSRF check would
    # otherwise answer first, with an HTML 403.
    client = Client(enforce_csrf_checks=True)

    response = getattr(client, method)(reverse("image-file", args=[uploaded["id"]]))

    assert response.status_code == 405
    assert response["Allow"] == "GET, HEAD"
    assert response.json() == {"detail": f'Method "{method.upper()}" not allowed.'}


def test_image_whose_file_is_gone_is_a_404_and_logged_as_an_error(db, uploaded, caplog):
    stored = Image.objects.get()
    stored.file.storage.delete(stored.file.name)

    response = Client(raise_request_exception=False).get(
        reverse("image-file", args=[uploaded["id"]])
    )

    assert response.status_code == 404
    assert set(response.json()) == {"detail"}
    [record] = [r for r in caplog.records if getattr(r, "event", None) == "image_file_missing"]
    assert record.levelname == "ERROR"
    assert (record.image_id, record.file) == (stored.pk, stored.file.name)


@pytest.mark.parametrize("name", ["image-detail", "image-file"])
def test_unknown_image_is_a_json_404(db, name):
    response = Client(raise_request_exception=False).get(reverse(name, args=[999999]))

    assert response.status_code == 404
    assert set(response.json()) == {"detail"}


# API documentation


def test_docs_describe_the_upload_as_a_file(api_client):
    # Swagger UI shows a file picker only for a binary field; a "uri" one
    # would be a text box.
    response = api_client.get("/api/schema/", {"format": "json"})

    request = response.json()["components"]["schemas"]["ImageRequest"]
    assert request["properties"]["file"] == {
        "type": "string",
        "format": "binary",
        "writeOnly": True,
    }
