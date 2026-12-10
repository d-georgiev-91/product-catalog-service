# Product Catalog Service

[![CI](https://github.com/d-georgiev-91/product-catalog-service/actions/workflows/ci.yml/badge.svg)](https://github.com/d-georgiev-91/product-catalog-service/actions/workflows/ci.yml)

A service for managing the products and categories of an e-commerce catalog, with a search API.

Built with Python 3.14, Django 6.1, Django REST Framework and MariaDB 11.8, with Celery and
RabbitMQ for background tasks and nginx in front, all in Docker Compose; tested with pytest and
checked by ruff and GitHub Actions on every change.

## Running the service

The only requirement is Docker with Compose v2.

```bash
docker compose up --build
```

This starts MariaDB, applies the database migrations and serves the API with Gunicorn behind
nginx on http://localhost:8000, along with RabbitMQ and a Celery worker and scheduler for
background tasks. On the very first start it also fills the empty database with a small demo
catalog (20 categories, 33 products, each with a generated image), so search can be tried
right away:

```bash
curl 'http://localhost:8000/api/v1/products/search/?q=кисело+мляко&ordering=price'
```

The demo data is only added to a database that has never had any data, controlled by
`SEED_DEMO_DATA` in `docker-compose.yml`; a production deployment does not set it.

Stop the service with `Ctrl+C`; `docker compose down` removes the containers but
keeps the data, `docker compose down -v` removes the data as well.

The interactive API documentation (Swagger UI) is available at http://localhost:8000/api/docs/
and the OpenAPI schema at http://localhost:8000/api/schema/.

`docker compose up -d --wait` returns once the API is ready: Docker asks
http://localhost:8000/api/health/, which answers `200` only when the service is serving
requests and reaches the database (`503` otherwise), the same check a load balancer would use
before sending traffic.

nginx takes in every request completely before Gunicorn sees it. Gunicorn's workers handle one
request at a time, so without it a few clients sending slowly (a bad mobile connection, or on
purpose) held all of them: three uploads at one byte per second made every other request wait
29 seconds. Behind nginx, 50 such clients leave other requests at about 15 ms. nginx also drops
connections that stall for 10 seconds, refuses bodies over 6 MB before reading them, and
answers its own errors in JSON (`503` with `Retry-After` while the API is down).

> The secret key in `docker-compose.yml` is a placeholder for running the service locally.
> In production, secrets come from the deployment environment, never from the repository.

## Local development

Requirements: Python 3.14, Docker with Compose v2, and the MySQL/MariaDB client headers needed
to build `mysqlclient` (on Ubuntu: `sudo apt install pkg-config default-libmysqlclient-dev`).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

Start the database and the development server together (`Ctrl+C` stops both):

```bash
honcho -f Procfile.dev start
```

Or run them separately, for example to debug the server from an IDE:

```bash
docker compose up -d db
python manage.py migrate
python manage.py runserver
```

To load the same demo catalog into the development database (only what is missing is added):

```bash
python manage.py seed_catalog
```

During development MariaDB is exposed on port `3307`, so it does not clash with a database
server that may already be running on the default port.

The development server needs neither RabbitMQ nor a worker: the API never sends tasks. The
daily image cleanup can be run directly instead, `python manage.py delete_unused_images`.

Tests run against a real MariaDB test database (created and removed automatically), so the
database container must be running:

```bash
docker compose up -d db
pytest
```

The unit tests in `catalog/tests/unit/` need no database (pytest-django would fail them if
they tried to use one) and run in a fraction of a second: `pytest catalog/tests/unit`.

What the tests cover:

- **Search**: `test_search.py` runs every filter, their combinations and edge cases (empty
  results, Cyrillic, letter case, subcategories on and off, pagination, sorting, wildcards)
  against MariaDB. Unit tests check the parameter validation (`unit/test_search_params.py`)
  and the endpoint on its own with a fake search backend (`unit/test_search_view.py`), which
  shows it works with any implementation of the `ProductSearch` interface.
- **API**: every endpoint through HTTP, including validation errors, `409` conflicts, ETags and
  concurrency races.
- **Security** (`test_security.py`): SQL injection, XSS, mass assignment, disguised file
  uploads, forged log lines and pickled task messages.
- **Operations**: logging, the health check, the background cleanup and the proxy's limits.

Linting and formatting:

```bash
ruff check .
ruff format .
```

A smoke test checks the service as it is deployed: the Docker image, its start-up script,
production settings and real HTTP requests, from searching the demo catalog to a full
create–update–delete cycle with ETags. It needs only Python 3:

```bash
docker compose up -d --build --wait
python3 scripts/smoke_test.py
```

A pre-push hook runs CI's lint and test steps on exactly the commits being pushed, in a
temporary checkout, so uncommitted changes cannot affect the result, and cancels the push if
anything fails. Enable it once per clone (it needs the database container running):

```bash
scripts/install-hooks.sh
```

It catches everyday mistakes before they reach GitHub; CI stays the final check, in a clean
environment. `git push --no-verify` skips the hook in an emergency.

Every push to `main` and every pull request runs the same checks on GitHub Actions
(`.github/workflows/ci.yml`): linting and formatting, a missing-migration check, OpenAPI schema
validation, the whole test suite against MariaDB 11.8, and the smoke test against a freshly
built and started service.

## API

All endpoints are under `/api/v1/` and exchange JSON, except image uploads (multipart) and
image files. List endpoints are paginated with
`?page=` and `?page_size=` (at most 100).

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/categories/` | List categories |
| `POST` | `/api/v1/categories/` | Create a category |
| `GET` | `/api/v1/categories/{id}/` | Retrieve a category |
| `PUT` / `PATCH` | `/api/v1/categories/{id}/` | Update a category |
| `DELETE` | `/api/v1/categories/{id}/` | Delete a category |
| `GET` | `/api/v1/products/` | List products |
| `POST` | `/api/v1/products/` | Create a product |
| `GET` | `/api/v1/products/{id}/` | Retrieve a product |
| `PUT` / `PATCH` | `/api/v1/products/{id}/` | Update a product |
| `DELETE` | `/api/v1/products/{id}/` | Delete a product |
| `GET` | `/api/v1/products/search/` | Search products |
| `POST` | `/api/v1/images/` | Upload an image (multipart, field `file`) |
| `GET` | `/api/v1/images/{id}/` | Image details: format, size in pixels and bytes, URL |
| `GET` | `/api/v1/images/{id}/file` | The image itself |

Prices are in EUR and exchanged as decimal strings (`"1.99"`), so no client parses them as
floating point numbers and loses precision. SKUs are accepted in any letter case and stored
uppercase.

Errors are JSON with a message per field or a `detail` message, and use standard status codes.
This includes errors Django answers outside the API views, such as unknown URLs and
unexpected server errors, which never reveal internal details:

| Status | When |
|---|---|
| `400 Bad Request` | Invalid input, e.g. a negative price, a malformed SKU or an unknown category |
| `404 Not Found` | The resource does not exist or was deleted |
| `409 Conflict` | A duplicate SKU or category name, or deleting a category that is still in use |
| `412 Precondition Failed` | The resource was changed by someone else in the meantime (see below) |
| `413 Content Too Large` | An upload over the size limit |
| `428 Precondition Required` | An update or delete without the `If-Match` header |
| `503 Service Unavailable` | The API or its database is down; retry after `Retry-After` seconds |

### Images

An image is uploaded on its own and gets an id, which products then reference. Product
responses carry both the id and the image's URL, built from the id:

```bash
curl -F "file=@yogurt.jpg" http://localhost:8000/api/v1/images/
# {"id": 12, "url": "http://localhost:8000/api/v1/images/12/file", "format": "JPEG", ...}

curl -X PATCH http://localhost:8000/api/v1/products/7/ \
     -H 'Content-Type: application/json' -H 'If-Match: "3"' -d '{"image": 12}'
# {..., "image": 12, "image_url": "http://localhost:8000/api/v1/images/12/file", ...}
```

Uploads are checked by their content, never by the file name or the `Content-Type` the client
sends: only JPEG, PNG and WebP are accepted (no SVG, which can carry scripts), at most
`IMAGE_MAX_BYTES` (5 MB by default; raise nginx's `client_max_body_size` with it) and 25
megapixels, so a small file cannot claim dimensions that would take gigabytes to decode. Larger
requests are refused with `413` before they are read. Files are stored under a random name, and
the image's format and dimensions are read from the file itself.

Images never change; a new picture is a new upload with a new id. That's why the file is
served with a one-year `Cache-Control`, so browsers and a CDN can keep it. Files go through
Django's storage API: a local folder (a Docker volume in Compose) here, S3 or similar in
production with only a settings change, where a CDN would serve them instead of the service.

### Background tasks

An image that is uploaded but never attached to a product, or replaced by another one, would
otherwise stay in storage forever. Once a day (03:30 UTC) Celery beat queues a task in
RabbitMQ, and the Celery worker deletes every image that no product uses and that is older than
`UNUSED_IMAGE_RETENTION_DAYS` (30 by default), so a client always has time to attach an image
it has just uploaded. The same cleanup runs by hand with:

```bash
docker compose exec worker python manage.py delete_unused_images --days 30
```

- **Safe against a product attaching the image at the same moment.** The foreign key from
  products to images settles who wins. If the product is saved first, the image is in use and
  the cleanup skips it. If the cleanup deletes it first, saving the product fails: `400` if the
  image is already gone when the request is checked, `409` if it disappears between the check
  and the save. No product ever points to a missing image. Images of deleted products are
  kept too, as their rows still point to them.
- **Safe to run twice.** Celery acknowledges a task only after it ran, so a task whose worker
  died is delivered again; a second run finds nothing left to delete.
- **Row first, file after.** The file is removed only once the deletion is committed. A failed
  file deletion leaves an unreachable file, never a product image whose file is missing.
- **One scheduler.** Exactly one `beat` process may run, or every scheduled task is sent twice.

The age counts from the upload, as images do not record when they stopped being used: an old
image replaced yesterday is deleted at the next run. The API itself never talks to RabbitMQ,
so it keeps serving if the broker is down; queued tasks survive a broker restart.

### Searching

```bash
curl 'http://localhost:8000/api/v1/products/search/?q=кисело+мляко&category=2&min_price=1&max_price=3'
```

| Parameter | Meaning |
|---|---|
| `q` | Every word must appear in the title, in any order and as part of a word (`мляк` finds `Кисело мляко`), ignoring letter case. The whole query also matches an exact SKU, so one search box finds products by name or by code. |
| `min_price`, `max_price` | Price range in EUR, both inclusive. |
| `category` | Products in this category. |
| `include_subcategories` | `true` by default: also products in its subcategories, at any depth, so searching in "Dairy" finds the yogurts filed under "Dairy > Yogurt". `false` matches only the category itself. |
| `ordering` | `title` (default), `-title`, `price` or `-price`; a minus sign means descending. Products with the same price are listed by title. |

All parameters are optional and combined with AND. Results are paginated like every list, and
every order ends with the product id, so equal titles or prices never swap places between pages.
Invalid values, a minimum price above the maximum, an unknown category or ordering are answered
with `400` and a message per parameter.

All text is normalized to Unicode NFC on the way in, both what is stored and what is searched
for. The same letter can arrive in two forms that look identical, such as `й` as one character
or as `и` followed by a combining breve (some phones, macOS, text copied from PDFs), and
MariaDB's `LIKE` treats them as different, so without this a search could silently miss
products.

Search sits behind a small `ProductSearch` interface (`catalog/search.py`) and the endpoint
depends only on it. The database implementation is enough for a catalog of tens of thousands
of products; a search engine such as Elasticsearch could replace it without changing the API.

### Deleting

Deletion is soft: the row is kept with a `deleted_at` timestamp and disappears from the API,
which answers `404` for it from then on. A deleted product releases its SKU and a deleted
category its name, so both can be reused.

A category that still has products or subcategories cannot be deleted (`409`); they have to be
moved or deleted first. This is a deliberate policy: the service never deletes or re-categorizes
products implicitly, and allowing it would need an agreed rule for what happens to them.

### Concurrent changes

Every resource has a `version` that changes on each update and is also returned as the `ETag`
response header. Updates and deletes must send it back in the `If-Match` header, so that a
change made by someone else in the meantime is never silently overwritten:

```bash
curl -i http://localhost:8000/api/v1/categories/1/            # ETag: "3"
curl -X PATCH http://localhost:8000/api/v1/categories/1/ \
     -H 'Content-Type: application/json' -H 'If-Match: "3"' \
     -d '{"name": "Dairy"}'
```

A request without `If-Match` is answered with `428 Precondition Required`, and one with an
outdated version with `412 Precondition Failed`; the client should then fetch the resource
again and repeat the change. The check is optimistic: no rows are locked, the version is
compared in the same `UPDATE` statement that writes the change. Code that saves a model
directly, such as a script or a future background task, follows the same rule: saving an
outdated instance raises `StaleObjectError` instead of overwriting a newer change.

Duplicate SKUs and category names are checked before saving, but two requests can pass that
check at the same moment; a unique index in the database then rejects the second one, which is
answered with `409`. MariaDB has no partial indexes, so the unique indexes are on generated
columns: the SKU or name is `NULL` for deleted rows, which never collide, so deleted rows release
their SKU or name; and root categories get the parent key `0`, because two roots with a `NULL`
parent would never collide either.

Versions protect one row at a time, but one rule spans two tables: an active product or
subcategory never belongs to a deleted category. Deleting a category and adding something to
it at the same moment could each pass their check and then both write. That's why both
operations briefly lock the category row (`SELECT ... FOR UPDATE`) and check after taking the
lock: one waits for the other and then sees its change, so either the deletion answers `409` or
the addition answers `400`. The lock covers a single row for a few milliseconds and never
blocks reads.

The category tree has the same problem: moving X under Y and Y under X at the same moment would
each pass the cycle check and create a loop, and a move plus a new subcategory below it could
each fit the depth limit but exceed it together. Such changes are rare, so they simply run one
at a time: moves and creates under a parent lock a single shared row (`CategoryTreeLock`) and
repeat their checks under the lock. Renames and other changes that keep the parent never take
this lock.

## Logging

Logs go to stdout, where Docker collects them. In production every record is one JSON object
per line, ready for a log collector; with `DEBUG` on the same records are printed as readable
text. `LOG_FORMAT` (`json` or `text`) and `LOG_LEVEL` (default `INFO`) override this. In both
formats a line break inside a logged value (a product title, a URL) is escaped, so data from a
request can never start a fake log line.

Only events that matter in operation are logged, each with an `event` name and structured
fields:

| Event | Level | When |
|---|---|---|
| `conflict` | INFO | A `409`: duplicate SKU or name, category in use |
| `constraint_violation` | WARNING | The database rejected a duplicate that validation let through, i.e. two concurrent requests |
| `precondition_failed` | INFO | A `412`: the client changed an outdated version |
| `precondition_required` | WARNING | A `428`: a client is not sending `If-Match` |
| `deleted` | INFO | A product or category was deleted (model, id and name) |
| `slow_search` | WARNING | A search took longer than `SLOW_SEARCH_MS` (default 500), with its parameters |
| `image_file_missing` | ERROR | An image exists but its file is gone from storage (lost volume, mismatched restore); the client gets a `404` |
| `health_check_failed` | WARNING | The health check could not reach the database; the instance reports `503` |
| `unused_images_deleted` | INFO | The daily cleanup deleted images no product uses (count and ids) |

```json
{"time": "2026-12-09T22:58:58.827+00:00", "level": "INFO", "logger": "catalog.concurrency", "message": "Deleted Product 34", "event": "deleted", "model": "Product", "id": 34, "label": "MILK-1 Fresh milk"}
```

Unexpected errors are logged by Django at `ERROR` with their traceback. Validation errors
(`400`) and missing resources (`404`) are not logged, as they are the client's ordinary
mistakes, and request bodies are never logged.

## Performance

Search was measured on a generated catalog of 50,000 products in 1,512 categories (five levels
deep), through the real endpoint, as the median of 15 requests on a development machine:

| Search | Time | How MariaDB reads the products |
|---|---|---|
| A single category | 5 ms | Category index, only its products |
| Price range (about 1,000 matches) | 10 ms | Price index |
| No filters, any of the four orderings | 15–17 ms | First page straight from an index; the count reads the table |
| Category with its subcategories (126 categories) | 28 ms | Recursive query for the subtree, then the category index |
| `q` with a common word | 38 ms | Every product (`LIKE '%word%'` cannot use an index) |
| A page in the middle (page 1,250) | 77 ms | `OFFSET` reads and discards the 25,000 rows before it |
| `q` with two words or a SKU (few matches) | 84–101 ms | Walks the title index hoping to fill a page early |

Every search stays around 100 ms or less, so MariaDB is enough at this size and no full-text
index or search engine is needed yet. Searches slower than `SLOW_SEARCH_MS` are logged, so the
moment that changes is visible. What the measurement taught us:

- **Every ordering has a matching index**, so the first page is read from an index instead of
  sorting the whole table. Price is indexed together with title in both directions, because
  equal prices are always listed A–Z by title. Before that, sorting by price or by title
  descending took 50–165 ms.
- **Statistics matter after bulk imports.** Right after loading the 50,000 products, the
  optimizer still treated the tables as small and chose a plan ten times slower. MariaDB
  refreshes the statistics on its own once enough rows change, but after a bulk import
  `ANALYZE TABLE` should be run straight away.
- **Rare words are the slowest case.** To return a page sorted by title, MariaDB reads the
  title index in order until it has found 20 matches; when there are only a few, that means
  reading most of the table one row at a time. A search engine handles this case better, which
  is what the `ProductSearch` interface leaves room for.

To reproduce the numbers, run the benchmark on a separate, empty database (the development
database must be stopped because both use port `3307`):

```bash
docker compose stop db
docker compose -p catalog-benchmark up -d --wait db   # a separate, empty database
python manage.py migrate
python manage.py benchmark_search                     # --products and --runs to change the size
docker compose -p catalog-benchmark down -v           # removes it with all its data
docker compose start db
```

The command refuses to run on a database that has ever held data.

## Design decisions and assumptions

- **Category tree.** A category has at most one parent; names are unique among siblings,
  ignoring letter case. Moves that would create a cycle are rejected, and the tree is at most
  10 levels deep (grocery catalogs use about six). Without a limit, a search below level 1,000
  would silently miss products, because MariaDB stops recursive queries there.
- **Searching a category includes its subcategories** by default, because products are filed
  in the deepest categories; `include_subcategories=false` covers the other reading of the
  requirement.
- **One search box for names and codes.** `q` matches words in the title and, as a whole, an
  exact SKU, which is how shoppers and staff search in practice.
- **Prices** are in EUR, stored as `DECIMAL(10, 2)` and exchanged as strings, never as floats.
  The API accepts only non-negative amounts with at most two decimal places, and a database
  constraint rejects negative prices from any other source.
- **SKUs** contain only letters, digits and single hyphens, are stored uppercase and are unique
  among products that are not deleted. A duplicate is a `409`, not a server error.
- **Images are uploaded to the service** and products reference them by id, with the URL
  derived from the id in every response. A client can never point a product at an arbitrary
  URL, and listing products never needs to load their images.
- **Deletion is soft**, and a category in use cannot be deleted, so data is never lost or
  re-categorized implicitly.
- **Concurrency** is optimistic for single resources (versions and ETags) and uses short row
  locks only where a rule spans two tables.
- **Background work runs in Celery with RabbitMQ**, kept out of requests: tasks are thin
  wrappers around plain functions, safe to run twice, and the API keeps working without the
  broker.
- **No authentication.** The API is deliberately public; in a real deployment it would sit
  behind the platform's authentication and permissions.
- **Scale.** A catalog of tens of thousands of products is comfortably served by MariaDB, as
  measured in *Performance*; the search interface leaves room for a search engine beyond that.

## Project structure

```
catalog/
  models.py           Category, Product and the lock that serializes category moves
  base_models.py      Reusable building blocks: timestamps, versions, soft deletion
  serializers.py      Validation and JSON representation, search parameters
  views.py            Endpoints, including the locks for rules that span two tables
  search.py           ProductSearch interface and its database implementation
  concurrency.py      ETags, If-Match and conditional updates
  exceptions.py       409, 412 and 428 errors and the mapping of database errors
  images.py           What counts as an acceptable image upload
  parsers.py          JSON parser that answers 400, not 500, to absurdly nested bodies
  image_cleanup.py    Deleting images no product uses
  tasks.py            Celery tasks (thin wrappers around plain functions)
  management/         seed_catalog (demo catalog), benchmark_search and delete_unused_images
  migrations/
  tests/              Integration tests against MariaDB, including concurrency races
  tests/unit/         Unit tests that need no database
config/               Django settings, URL configuration, JSON error pages, log formats,
                      health check, Celery application
docker/               Container start-up and health check scripts, database initialization,
                      nginx configuration
scripts/              smoke_test.py (the deployed service) and install-hooks.sh
.githooks/pre-push    Lint and tests before every push
```

## Known limitations

- **Text search uses `LIKE '%word%'`**, which cannot use an index and scans the products
  table. That is fast enough for tens of thousands of products (under about 100 ms for 50,000),
  but not for millions.
- **Deep pages get slower**, because `OFFSET` reads every row before the page. Clients that
  walk the whole catalog (feeds, exports) would be better served by cursor pagination.
- **Bulk updates bypass versions.** `QuerySet.update()` and raw SQL do not change `version`
  unless they set it explicitly, so a client could overwrite such a change unnoticed.
- **A product's ETag covers the product only.** Renaming its category changes `category_name`
  in the response but not the product's version, so the ETag is suitable for `If-Match` but
  not for HTTP caching with `If-None-Match`.
- **`If-Match` takes a single ETag**; `*` and lists of ETags are rejected with `412`.
- **No rate limiting**, although search is the most expensive public endpoint.
- **Migrations run when the API container starts.** That is right for one instance; with
  several, they would run at the same time, so a deployment would run them once as a separate
  step before starting the new version.

## What next

- **Image sizes and a CDN**: resized variants for lists and product pages (e.g.
  `/images/{id}/{width}`), made by a background task after upload, files in S3 behind a CDN,
  and metadata such as camera location stripped from uploaded photos.
- **A search engine** (Elasticsearch or Algolia) as another `ProductSearch` implementation, fed
  by a Celery task after every change and using the product version so that updates arriving
  out of order never overwrite newer data. It would also bring relevance ranking, typo
  tolerance, Latin transliteration (`mlyako`) and facet counts.
- **Popularity sorting**, from a score computed periodically from sales data.
- **Error monitoring** such as Sentry, a request id on every log line to follow one request
  through the logs, gunicorn's own messages in the same JSON format, and an alert when a
  scheduled task has not run (a stopped scheduler logs nothing).
- **Authentication and permissions** and rate limiting.
- **A richer catalog model**: several categories per product and several parents per category,
  promo prices and periods, units and price per kilogram, brands, stock, taking products off
  sale without deleting them, and bilingual names.
- **Incremental sync**: an `updated_since` filter, so indexers and feeds fetch only what
  changed.

