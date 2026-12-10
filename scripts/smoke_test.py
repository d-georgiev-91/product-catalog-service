"""
Smoke test of the running service, as it is deployed: the Docker image, its
start-up script, production settings and real HTTP requests.

    docker compose up -d --build --wait
    python3 scripts/smoke_test.py            # or: BASE_URL=http://host:port ...

The pytest suite tests the code through Django's test client; this checks that
the deployed container actually serves it. Only the standard library is used,
so it runs anywhere Python 3 is installed. Exits with 1 on the first failure.
"""

import json
import os
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")
API = f"{BASE_URL}/api/v1"
# Unique per run, so the test can be repeated against the same database.
RUN = str(int(time.time()))


def tiny_png() -> bytes:
    """A valid 1x1 PNG, built by hand because only the standard library is used."""

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)  # 1x1, 8-bit RGB
    pixels = zlib.compress(b"\x00\x2e\x7d\x32")  # one row: filter byte + one green pixel
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


def upload(url, field, filename, content):
    """POST one file as multipart/form-data, as a browser form would."""
    boundary = uuid.uuid4().hex
    body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{boundary}--\r\n".encode()
    )
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return Response(res.status, res.headers, res.read().decode())
    except urllib.error.HTTPError as error:
        return Response(error.code, error.headers, error.read().decode())


def download(url):
    """Status, headers and raw bytes; images are not text."""
    try:
        with urllib.request.urlopen(url, timeout=10) as res:
            return res.status, res.headers, res.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


class Response:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body

    def json(self):
        return json.loads(self.body)


def request(method, url, data=None, headers=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return Response(res.status, res.headers, res.read().decode())
    except urllib.error.HTTPError as error:
        return Response(error.code, error.headers, error.read().decode())


def check(description, condition, details=""):
    if not condition:
        print(f"FAIL  {description}  {details}")
        sys.exit(1)
    print(f"ok    {description}")


def wait_until_ready(timeout=60):
    # "docker compose up --wait" already waits for the health check; this
    # also covers a service started without it.
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if request("GET", f"{BASE_URL}/api/health/").status == 200:
                return
        except OSError:
            pass  # not accepting connections yet
        time.sleep(1)
    check(f"service answers at {BASE_URL} within {timeout} s", False)


def search(**params):
    return request("GET", f"{API}/products/search/?{urllib.parse.urlencode(params)}")


def main():
    wait_until_ready()

    health = request("GET", f"{BASE_URL}/api/health/")
    check(
        "health check reports ok",
        health.status == 200 and json.loads(health.body) == {"status": "ok"},
    )

    # Documentation and production settings
    check("Swagger UI loads", request("GET", f"{BASE_URL}/api/docs/").status == 200)
    check("OpenAPI schema loads", request("GET", f"{BASE_URL}/api/schema/").status == 200)
    missing = request("GET", f"{BASE_URL}/no-such-page/")
    check(
        "debug mode is off (no debug page for unknown URLs)",
        missing.status == 404 and "DEBUG = True" not in missing.body,
    )
    check(
        "unknown URLs are answered with JSON",
        missing.headers.get("Content-Type") == "application/json"
        and json.loads(missing.body) == {"detail": "Not found."},
        missing.body[:200],
    )

    # Demo data seeded on the first start, found by name and by SKU
    by_sku = search(q="yog-003")
    check(
        "demo catalog is seeded and found by SKU",
        by_sku.status == 200 and by_sku.json()["results"][0]["sku"] == "YOG-003",
        by_sku.body[:200],
    )
    status, headers, _ = download(by_sku.json()["results"][0]["image_url"])
    check(
        "demo product images are served",
        status == 200 and headers.get("Content-Type") == "image/png",
        f"{status} {headers.get('Content-Type')}",
    )
    by_words = search(q="мляко кисело", ordering="price")
    prices = [float(p["price"]) for p in by_words.json()["results"]]
    check(
        "Cyrillic search matches words in any order, sorted by price",
        by_words.status == 200 and prices and prices == sorted(prices),
        by_words.body[:200],
    )

    # Image upload: checked by content, not by name
    rejected = upload(f"{API}/images/", "file", "photo.png", b"not an image")
    check("a file that is not an image is rejected (400)", rejected.status == 400, rejected.body)
    png = tiny_png()
    uploaded = upload(f"{API}/images/", "file", "../../photo.jpg", png)
    check("upload an image", uploaded.status == 201, uploaded.body)
    image = uploaded.json()
    check("image format is read from the content", image["format"] == "PNG", uploaded.body)

    # Full lifecycle with optimistic concurrency
    category = request("POST", f"{API}/categories/", {"name": f"Smoke test {RUN}"})
    check("create a category", category.status == 201, category.body)
    category_id = category.json()["id"]

    created = request(
        "POST",
        f"{API}/products/",
        {
            "title": f"Smoke test product {RUN}",
            "sku": f"smoke-{RUN}",
            "price": "1.50",
            "category": category_id,
            "image": image["id"],
        },
    )
    check("create a product", created.status == 201, created.body)
    product = created.json()
    status, headers, content = download(product["image_url"])
    check(
        "the product's image is served as uploaded",
        status == 200 and content == png and "immutable" in headers.get("Cache-Control", ""),
        f"{status} {headers.get('Cache-Control')}",
    )
    product_url = f"{API}/products/{product['id']}/"
    check("SKU is stored uppercase", product["sku"] == f"SMOKE-{RUN}")
    check("created product has ETag 1", created.headers.get("ETag") == '"1"')

    updated = request("PATCH", product_url, {"price": "1.75"}, {"If-Match": '"1"'})
    check("update with the current ETag", updated.status == 200, updated.body)
    check("update returns the new ETag", updated.headers.get("ETag") == '"2"')

    stale = request("PATCH", product_url, {"price": "9.99"}, {"If-Match": '"1"'})
    check("update with an outdated ETag is rejected (412)", stale.status == 412, stale.body)

    missing_header = request("PATCH", product_url, {"price": "9.99"})
    check("update without If-Match is rejected (428)", missing_header.status == 428)

    found = search(q=f"SMOKE-{RUN}")
    check(
        "new product is found by search with the updated price",
        found.json()["count"] == 1 and found.json()["results"][0]["price"] == "1.75",
        found.body[:200],
    )

    invalid = request("POST", f"{API}/products/", {"title": "X", "sku": "bad sku!", "price": "-1"})
    check(
        "invalid input is a JSON 400 with a message per field",
        invalid.status == 400
        and invalid.headers.get("Content-Type", "").startswith("application/json")
        and {"sku", "price", "category"} <= invalid.json().keys(),
        invalid.body,
    )

    in_use = request("DELETE", f"{API}/categories/{category_id}/", headers={"If-Match": '"1"'})
    check("category with products cannot be deleted (409)", in_use.status == 409)

    deleted = request("DELETE", product_url, headers={"If-Match": '"2"'})
    check("delete the product", deleted.status == 204)
    check("deleted product is gone (404)", request("GET", product_url).status == 404)

    emptied = request("DELETE", f"{API}/categories/{category_id}/", headers={"If-Match": '"1"'})
    check("empty category can be deleted", emptied.status == 204)

    print("\nSmoke test passed.")


if __name__ == "__main__":
    main()
