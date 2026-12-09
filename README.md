# Product Catalog Service

[![CI](https://github.com/d-georgiev-91/product-catalog-service/actions/workflows/ci.yml/badge.svg)](https://github.com/d-georgiev-91/product-catalog-service/actions/workflows/ci.yml)

A service for managing products and categories in an e-commerce system, with a search API.

Built with Django, Django REST Framework, MariaDB and Docker Compose.

> Work in progress.

## Running the service

The only requirement is Docker with Compose v2.

```bash
docker compose up --build
```

This starts MariaDB, applies the database migrations and serves the API with Gunicorn on
http://localhost:8000. On the very first start it also fills the empty database with a small demo
catalog (20 categories, 33 products), so search can be tried right away:

```bash
curl 'http://localhost:8000/api/v1/products/search/?q=кисело+мляко&ordering=price'
```

The demo data is only added to a database that has never had any data, controlled by
`SEED_DEMO_DATA` in `docker-compose.yml`; a production deployment does not set it.

Stop the service with `Ctrl+C`; `docker compose down` removes the containers but
keeps the data, `docker compose down -v` removes the data as well.

The interactive API documentation (Swagger UI) is available at http://localhost:8000/api/docs/
and the OpenAPI schema at http://localhost:8000/api/schema/.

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

Tests run against a real MariaDB test database (created and removed automatically), so the
database container must be running:

```bash
docker compose up -d db
pytest
```

The unit tests in `catalog/tests/unit/` need no database (pytest-django would fail them if
they tried to use one) and run in a fraction of a second: `pytest catalog/tests/unit`.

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

Every push to `main` and every pull request runs the same checks on GitHub Actions
(`.github/workflows/ci.yml`): linting and formatting, a missing-migration check, OpenAPI schema
validation, the whole test suite against MariaDB 11.8, and the smoke test against a freshly
built and started service.

## API

All endpoints are under `/api/v1/` and exchange JSON. List endpoints are paginated with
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

Prices are in EUR and exchanged as decimal strings (`"1.99"`), so no client parses them as
floating point numbers and loses precision. SKUs are accepted in any letter case and stored
uppercase.

Errors use standard status codes: `400` for invalid input, `404` for missing resources and
`409` for conflicts, such as a duplicate name or deleting a category that is still in use.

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
compared in the same `UPDATE` statement that writes the change.

Versions protect one row at a time, but one rule spans two tables: an active product or
subcategory never belongs to a deleted category. Deleting a category and adding something to
it at the same moment could each pass their check and then both write. That's why both
operations briefly lock the category row (`SELECT ... FOR UPDATE`) and check after taking the
lock: one waits for the other and then sees its change, so either the deletion answers `409` or
the addition answers `400`. The lock covers a single row for a few milliseconds and never
blocks reads.

The category tree has the same problem: moving X under Y and Y under X at the same moment would
each pass the cycle check and create a loop. Moves are rare, so they simply run one at a time:
each move locks a single shared row (`CategoryTreeLock`) and repeats the cycle check under the
lock. Renames and other changes that keep the parent never take this lock.
