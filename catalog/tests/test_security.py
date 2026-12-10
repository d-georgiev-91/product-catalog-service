"""
Injection attacks across the whole API: SQL, XSS, mass assignment, file
uploads, log lines and task messages.

Most of these are prevented by design (ORM parameters, JSON responses,
read-only fields, content sniffing); the tests keep it that way.
"""

import json
import logging
import pickle
import sys
from datetime import UTC, datetime

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from kombu.exceptions import ContentDisallowed
from kombu.serialization import loads as kombu_loads
from kombu.serialization import prepare_accept_content

from catalog.models import Category, Image, Product
from catalog.tests.conftest import if_match
from catalog.tests.images import image_bytes, upload
from config.celery import app as celery_app
from config.logs import JsonFormatter, TextFormatter

SQL_INJECTIONS = [
    "' OR '1'='1",
    "' OR 1=1 --",
    "1; DROP TABLE catalog_product; --",
    "') UNION SELECT id, name FROM catalog_category --",
    '" OR ""="',
    "\\' OR 1=1 #",
    "мляко' AND SLEEP(5) --",
]

XSS = [
    "<script>alert(1)</script>",
    '<img src=x onerror="alert(1)">',
    "javascript:alert(1)",
    '"><svg onload=alert(1)>',
]


@pytest.fixture
def dairy(make_category):
    return make_category("Dairy")


@pytest.fixture
def catalog(dairy, make_product):
    make_product(dairy, sku="MILK-1", title="Fresh milk")
    make_product(dairy, sku="YOG-1", title="Yogurt")


@pytest.fixture
def client():
    # Answers with the error response, as in production, instead of raising.
    return Client(raise_request_exception=False)


def search(api_client, **params):
    return api_client.get(reverse("product-search"), params)


def assert_safe_json(response):
    """A response a browser will never run as a page or a script."""
    assert response["Content-Type"] == "application/json"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Frame-Options"] == "DENY"


# SQL injection


@pytest.mark.parametrize("payload", SQL_INJECTIONS)
def test_sql_in_the_search_text_matches_nothing(api_client, catalog, payload):
    response = search(api_client, q=payload)

    assert response.status_code == 200
    assert response.data["count"] == 0
    assert Product.objects.count() == 2


@pytest.mark.parametrize(
    "params",
    [
        {"category": "1 OR 1=1"},
        {"category": "1; DROP TABLE catalog_product"},
        {"min_price": "0 OR 1=1"},
        {"max_price": "1); DELETE FROM catalog_product; --"},
        {"ordering": "price; DROP TABLE catalog_product"},
        {"ordering": "(SELECT 1)"},
        {"include_subcategories": "1) OR (1=1"},
    ],
)
def test_sql_in_typed_search_parameters_is_rejected(api_client, catalog, params):
    response = search(api_client, **params)

    assert response.status_code == 400
    assert Product.objects.count() == 2


@pytest.mark.parametrize("params", [{"page": "1 OR 1=1"}, {"page_size": "10; DROP TABLE x"}])
def test_sql_in_pagination_parameters_is_harmless(api_client, catalog, params):
    response = api_client.get(reverse("product-list"), params)

    assert response.status_code in (200, 404)
    assert Product.objects.count() == 2


def test_sql_in_an_id_in_the_url_finds_nothing(api_client, catalog):
    response = api_client.get("/api/v1/products/1%20OR%201=1/")

    assert response.status_code == 404


@pytest.mark.parametrize("payload", SQL_INJECTIONS)
def test_sql_in_saved_text_is_stored_as_plain_text(api_client, dairy, payload):
    response = api_client.post(
        reverse("product-list"),
        {
            "title": payload,
            "description": payload,
            "sku": "SQL-1",
            "price": "1.00",
            "category": dairy.pk,
        },
        format="json",
    )

    assert response.status_code == 201
    product = Product.objects.get(pk=response.data["id"])
    assert (product.title, product.description) == (payload, payload)
    assert Category.objects.filter(pk=dairy.pk).exists()
    # And searching for it finds exactly that product, as text.
    assert [p["id"] for p in search(api_client, q=payload).data["results"]] == [product.pk]


def test_sql_in_a_category_name_is_stored_as_plain_text(api_client, db):
    name = "'); DROP TABLE catalog_category; --"

    response = api_client.post(reverse("category-list"), {"name": name}, format="json")

    assert response.status_code == 201
    assert Category.objects.get(pk=response.data["id"]).name == name


# XSS: a JSON API returns text exactly as stored; escaping it is the job of
# whatever renders it into HTML. Changing the data would corrupt real names.


@pytest.mark.parametrize("payload", XSS)
def test_markup_in_product_text_is_returned_verbatim_as_json(api_client, dairy, payload):
    response = api_client.post(
        reverse("product-list"),
        {
            "title": payload,
            "description": payload,
            "sku": "XSS-1",
            "price": "1.00",
            "category": dairy.pk,
        },
        format="json",
    )

    assert response.status_code == 201
    assert_safe_json(response)
    detail = api_client.get(reverse("product-detail", args=[response.data["id"]]))
    listed = api_client.get(reverse("product-list"))
    found = search(api_client, q=payload)
    for read in (detail, listed, found):
        assert_safe_json(read)
    assert (detail.json()["title"], detail.json()["description"]) == (payload, payload)
    assert [p["title"] for p in listed.json()["results"]] == [payload]
    assert [p["title"] for p in found.json()["results"]] == [payload]


@pytest.mark.parametrize("payload", XSS)
def test_markup_in_a_category_name_is_returned_verbatim_as_json(api_client, db, payload):
    response = api_client.post(reverse("category-list"), {"name": payload}, format="json")

    assert response.status_code == 201
    assert_safe_json(response)
    assert response.data["name"] == payload


def test_errors_that_echo_the_input_are_json(api_client, db):
    response = search(api_client, ordering="<script>alert(1)</script>")

    assert response.status_code == 400
    assert_safe_json(response)


def test_unknown_url_with_markup_is_a_json_404_that_does_not_echo_it(client, db):
    response = client.get("/api/v1/<script>alert(1)</script>/")

    assert response.status_code == 404
    assert response["Content-Type"] == "application/json"
    assert b"<script>" not in response.content


# Mass assignment: fields the server owns cannot be set by a client.

SERVER_OWNED = {
    "id": 999_999,
    "version": 50,
    "created_at": "2000-01-01T00:00:00Z",
    "updated_at": "2000-01-01T00:00:00Z",
    "deleted_at": "2000-01-01T00:00:00Z",
}


def test_product_create_ignores_server_owned_fields(api_client, dairy):
    response = api_client.post(
        reverse("product-list"),
        {
            "title": "Milk",
            "sku": "MILK-9",
            "price": "1.00",
            "category": dairy.pk,
            "category_name": "Forged",
            "image_url": "https://evil.example/x.png",
            **SERVER_OWNED,
        },
        format="json",
    )

    assert response.status_code == 201
    product = Product.objects.get(pk=response.data["id"])
    assert product.pk != 999_999
    assert product.version == 1
    assert product.deleted_at is None
    assert product.created_at > datetime(2001, 1, 1, tzinfo=UTC)
    assert response.data["category_name"] == "Dairy"
    assert response.data["image_url"] is None


def test_product_update_ignores_server_owned_fields(api_client, dairy, make_product):
    product = make_product(dairy)

    response = api_client.patch(
        reverse("product-detail", args=[product.pk]),
        {"title": "Renamed", **SERVER_OWNED},
        format="json",
        **if_match(product),
    )

    assert response.status_code == 200
    stored = Product.objects.get(pk=product.pk)
    assert (stored.title, stored.version, stored.deleted_at) == ("Renamed", 2, None)
    assert stored.created_at == product.created_at


def test_category_create_and_update_ignore_server_owned_fields(api_client, db):
    created = api_client.post(
        reverse("category-list"), {"name": "Dairy", **SERVER_OWNED}, format="json"
    )
    category = Category.objects.get(pk=created.data["id"])

    updated = api_client.patch(
        reverse("category-detail", args=[category.pk]),
        {"name": "Milk", **SERVER_OWNED},
        format="json",
        **if_match(category),
    )

    assert (created.status_code, updated.status_code) == (201, 200)
    stored = Category.objects.get(pk=category.pk)
    assert (stored.name, stored.version, stored.deleted_at) == ("Milk", 2, None)
    assert stored.pk != 999_999


def test_server_owned_timestamps_use_the_server_clock(api_client, dairy):
    before = timezone.now()

    response = api_client.post(
        reverse("product-list"),
        {
            "title": "Milk",
            "sku": "MILK-8",
            "price": "1.00",
            "category": dairy.pk,
            "created_at": "2099-01-01T00:00:00Z",
        },
        format="json",
    )

    assert before <= Product.objects.get(pk=response.data["id"]).created_at <= timezone.now()


# File injection: what is stored and served depends only on the content.


def post_file(api_client, content, name, content_type):
    return api_client.post(
        reverse("image-upload"),
        {"file": upload(content, name=name, content_type=content_type)},
        format="multipart",
    )


@pytest.mark.parametrize(
    ("content", "name", "content_type"),
    [
        (b"<?php system($_GET['c']); ?>", "shell.php", "application/x-php"),
        (b"<?php system($_GET['c']); ?>", "shell.png", "image/png"),
        (b"<html><script>alert(1)</script></html>", "page.html", "text/html"),
        (b"#!/bin/sh\nrm -rf /", "photo.jpg", "image/jpeg"),
        (b"PK\x03\x04" + b"\x00" * 100, "archive.png", "image/png"),
    ],
    ids=["php", "php named png", "html", "shell script", "zip"],
)
def test_upload_that_is_code_not_an_image_is_rejected(
    api_client, db, media_root, content, name, content_type
):
    response = post_file(api_client, content, name, content_type)

    assert response.status_code == 400
    assert not Image.objects.exists()
    assert not media_root.exists() or not any(media_root.rglob("*.*"))


@pytest.mark.parametrize(
    ("name", "content_type"),
    [
        ("shell.php", "application/x-php"),
        ("photo.png.php", "image/png"),
        ("page.html", "text/html"),
        ("photo.jpg", "image/jpeg"),
    ],
)
def test_real_image_is_stored_and_served_by_its_content_whatever_it_is_called(
    api_client, client, db, name, content_type
):
    response = post_file(api_client, image_bytes("PNG"), name, content_type)

    assert response.status_code == 201
    image = Image.objects.get()
    assert image.file.name.endswith(".png")
    assert name.split(".")[0] not in image.file.name
    served = client.get(reverse("image-file", args=[image.pk]))
    assert served["Content-Type"] == "image/png"
    assert served["X-Content-Type-Options"] == "nosniff"


def test_image_with_code_appended_is_only_ever_served_as_an_image(api_client, client, db):
    # A real PNG followed by markup and PHP: Pillow accepts it, as browsers
    # would. It is stored as .png and served as image/png with nosniff, so
    # neither a browser nor the server ever runs what is appended.
    payload = b"<html><script>alert(1)</script></html><?php system($_GET['c']); ?>"
    content = image_bytes("PNG") + payload

    response = post_file(api_client, content, "polyglot.html", "text/html")

    assert response.status_code == 201
    image = Image.objects.get()
    assert image.file.name.endswith(".png")
    served = client.get(reverse("image-file", args=[image.pk]))
    assert served["Content-Type"] == "image/png"
    assert served["X-Content-Type-Options"] == "nosniff"
    assert b"".join(served.streaming_content) == content


@pytest.mark.parametrize(
    "name",
    ["photo\x00.php.png", "снимка 🍎 " * 300 + ".png", "..\\..\\windows\\win.ini.png", ""],
    ids=["nul byte", "long unicode", "windows path", "empty"],
)
def test_odd_file_names_never_reach_the_stored_name(api_client, db, name):
    response = post_file(api_client, image_bytes("PNG"), name or "x", "image/png")

    assert response.status_code in (201, 400)
    for image in Image.objects.all():
        assert image.file.name.startswith("images/")
        assert ".." not in image.file.name
        assert "\x00" not in image.file.name


# Log injection: a value from a request cannot start a fake log line.

FORGED = 'Milk\n{"level": "ERROR", "message": "Fake entry"}\r\nINFO forged'


def record_with(label):
    record = logging.LogRecord("catalog.views", logging.INFO, __file__, 1, "Deleted", None, None)
    record.label = label
    return record


def test_json_log_keeps_a_value_with_line_breaks_on_one_line():
    line = JsonFormatter().format(record_with(FORGED))

    assert "\n" not in line and "\r" not in line
    assert json.loads(line)["label"] == FORGED


def test_text_log_keeps_a_value_with_line_breaks_on_one_line():
    line = TextFormatter().format(record_with(FORGED))

    assert "\n" not in line and "\r" not in line
    assert "label=Milk\\n" in line


def test_text_log_escapes_line_breaks_in_the_message_but_keeps_the_traceback():
    # Django logs the request path in its message; %0A in a URL is a newline.
    try:
        raise ZeroDivisionError("boom")
    except ZeroDivisionError:
        exc_info = sys.exc_info()
    message = "Internal Server Error: %s"
    record = logging.LogRecord(
        "django.request", logging.ERROR, __file__, 1, message, (FORGED,), exc_info
    )

    first, *traceback = TextFormatter().format(record).split("\n")

    assert first.endswith(
        'Internal Server Error: Milk\\n{"level": "ERROR", "message": "Fake entry"}\\r\\nINFO forged'
    )
    assert traceback[0] == "Traceback (most recent call last):"
    assert traceback[-1] == "ZeroDivisionError: boom"


def test_deleting_a_product_with_a_forged_title_logs_one_line(
    api_client, dairy, make_product, caplog
):
    product = make_product(dairy, title=FORGED.replace("\r", ""))
    caplog.set_level(logging.INFO, logger="catalog")

    api_client.delete(reverse("product-detail", args=[product.pk]), **if_match(product))

    [record] = [r for r in caplog.records if getattr(r, "event", None) == "deleted"]
    assert "\n" not in JsonFormatter().format(record)
    assert "\n" not in TextFormatter().format(record)


# Task messages: the worker accepts JSON only, never pickle, which would run
# code chosen by whoever can write to the broker.


def test_worker_refuses_pickled_messages():
    accepted = prepare_accept_content(celery_app.conf.accept_content)
    malicious = pickle.dumps({"task": "catalog.delete_unused_images"})

    with pytest.raises(ContentDisallowed):
        kombu_loads(malicious, "application/x-python-serialize", "binary", accept=accepted)


def test_tasks_are_sent_as_json():
    assert celery_app.conf.task_serializer == "json"
    assert set(celery_app.conf.accept_content) == {"json"}
