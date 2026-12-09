"""
Measures the search endpoint on a generated catalog of realistic size.

Fills an empty database with a category tree and products, then times
typical searches through the real endpoint and shows how MariaDB executed
each query (which index, how many rows read). Meant for a throwaway database,
see the README; it refuses to run on a database that has ever had products.
"""

import json
import random
import statistics
import time
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.test import Client
from django.test.utils import override_settings
from django.urls import reverse

from catalog.models import Category, Product
from catalog.pagination import DefaultPagination

NOUNS = (
    "мляко кисело сирене кашкавал масло йогурт айран извара хляб питка кифла кафе чай сок "
    "вода бира вино ориз боб леща брашно захар олио паста шоколад бисквити вафла ябълки "
    "банани домати краставици картофи пиле свинско кайма шунка салам риба яйца мед кетчуп"
).split()
ADJECTIVES = (
    "прясно краве овче козе пълнозърнест бял черен био домашен класически лек пушен "
    "сушен замразен печен сладък натурален български гръцки млечен тъмен ягодов"
).split()
SIZES = ["200 г", "400 г", "500 г", "1 кг", "500 мл", "1 л", "2 л"]


class Command(BaseCommand):
    help = "Generate a large catalog in an empty database and measure search on it."

    def add_arguments(self, parser):
        parser.add_argument("--products", type=int, default=50_000)
        parser.add_argument("--runs", type=int, default=15, help="Timed runs per search.")

    def handle(self, *args, **options):
        if Product.all_objects.exists() or Category.all_objects.exists():
            raise CommandError("Run this on an empty, throwaway database only.")

        rng = random.Random(42)  # the same catalog on every run
        with transaction.atomic():
            leaves = self.create_categories()
            self.create_products(options["products"], leaves, rng)
        # Fresh statistics: right after a bulk load the optimizer may still
        # think the tables are empty and choose a much slower plan.
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE TABLE catalog_category, catalog_product")
            cursor.fetchall()
        self.stdout.write(
            f"{Category.objects.count()} categories, {Product.objects.count()} products\n"
        )

        for name, params in self.searches(options["products"]).items():
            self.measure(name, params, options["runs"])

    def create_categories(self):
        """A tree five levels deep; products go into the lowest levels, as in a real shop."""
        leaves = []
        for a in range(12):
            department = Category.objects.create(name=f"Department {a}")
            for b in range(5):
                group = Category.objects.create(name=f"Group {a}.{b}", parent=department)
                for c in range(4):
                    kind = Category.objects.create(name=f"Kind {a}.{b}.{c}", parent=group)
                    leaves.append(kind)
                    for d in range(3):
                        sub = Category.objects.create(name=f"Sub {a}.{b}.{c}.{d}", parent=kind)
                        leaves.append(sub)
                        if d == 0:
                            for e in range(2):
                                leaves.append(
                                    Category.objects.create(
                                        name=f"Leaf {a}.{b}.{c}.{e}", parent=sub
                                    )
                                )
        return leaves

    def create_products(self, count, leaves, rng):
        def title():
            words = [rng.choice(ADJECTIVES), rng.choice(NOUNS)]
            if rng.random() < 0.5:
                words.append(rng.choice(NOUNS))
            words += [f"Brand{rng.randint(1, 300)}", rng.choice(SIZES)]
            return " ".join(words).capitalize()

        products = (
            Product(
                title=title(),
                description="Product description.",
                image=f"https://cdn.example.com/images/{n}/400",
                sku=f"BENCH-{n:06d}",
                price=Decimal(rng.randint(10, 10_000)) / 100,
                category=rng.choice(leaves),
            )
            for n in range(count)
        )
        Product.objects.bulk_create(products, batch_size=2_000)

    def searches(self, product_count):
        department = Category.objects.get(name="Department 3").pk
        leaf = Category.objects.get(name="Sub 3.2.1.1").pk
        return {
            "no filters, first page": {},
            "q: one common word": {"q": "мляко"},
            "q: two words": {"q": "кисело мляко"},
            "q: no match": {"q": "несъществуващо"},
            "q: exact SKU": {"q": "BENCH-000123"},
            "price 10-12": {"min_price": "10", "max_price": "12"},
            "ordering: -title": {"ordering": "-title"},
            "ordering: -price": {"ordering": "-price"},
            "category with subcategories": {"category": department},
            "category without subcategories": {"category": leaf, "include_subcategories": "false"},
            "everything combined": {
                "q": "мляко",
                "category": department,
                "min_price": "1",
                "max_price": "50",
                "ordering": "price",
            },
            # Deep pages are slower: OFFSET reads and discards every row before them.
            "middle page": {"page": max(1, product_count // DefaultPagination.page_size // 2)},
        }

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def measure(self, name, params, runs):
        client, url = Client(), reverse("product-search")
        response = client.get(url, params)  # warm-up
        if response.status_code != 200:
            raise CommandError(f"{name}: HTTP {response.status_code} {response.content!r}")

        timings = []
        for _ in range(runs):
            started = time.perf_counter()
            client.get(url, params)
            timings.append((time.perf_counter() - started) * 1000)

        queries = []

        def record(execute, sql, sql_params, many, context):
            queries.append((sql, sql_params))
            return execute(sql, sql_params, many, context)

        with connection.execute_wrapper(record):
            client.get(url, params)

        self.stdout.write(
            f"\n{name}: {statistics.median(timings):.1f} ms, "
            f"{response.json()['count']} found, {len(queries)} queries"
        )
        for sql, sql_params in queries:
            if "catalog_product" in sql:
                self.stdout.write(f"  {self.plan(sql, sql_params)}")

    def plan(self, sql, params):
        """How MariaDB ran the query: per table the access method, index and rows read."""
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE FORMAT=JSON " + sql, params)
            plan = cursor.fetchone()[0]
        steps = []

        def walk(node):
            if isinstance(node, dict):
                if "table_name" in node and "access_type" in node:
                    rows = (node.get("r_rows") or 0) * (node.get("r_loops") or 1)
                    index = f" ({node['key']})" if node.get("key") else ""
                    steps.append(
                        f"{node['table_name']}: {node['access_type']}{index}, read {rows:.0f}"
                    )
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(json.loads(plan))
        kind = "count" if "COUNT(" in sql else "rows "
        return f"{kind}: " + "; ".join(steps) + (" + sort" if "filesort" in plan else "")
