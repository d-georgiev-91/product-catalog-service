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
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")
API = f"{BASE_URL}/api/v1"
# Unique per run, so the test can be repeated against the same database.
RUN = str(int(time.time()))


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
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if request("GET", f"{API}/categories/").status == 200:
                return
        except OSError:
            pass  # not accepting connections yet
        time.sleep(1)
    check(f"service answers at {BASE_URL} within {timeout} s", False)


def search(**params):
    return request("GET", f"{API}/products/search/?{urllib.parse.urlencode(params)}")


def main():
    wait_until_ready()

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
    by_words = search(q="мляко кисело", ordering="price")
    prices = [float(p["price"]) for p in by_words.json()["results"]]
    check(
        "Cyrillic search matches words in any order, sorted by price",
        by_words.status == 200 and prices and prices == sorted(prices),
        by_words.body[:200],
    )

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
        },
    )
    check("create a product", created.status == 201, created.body)
    product = created.json()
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
