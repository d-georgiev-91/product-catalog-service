from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from catalog.models import Category, Product


def benchmark(**options):
    out = StringIO()
    call_command("benchmark_search", stdout=out, **options)
    return out.getvalue()


def test_refuses_to_run_on_a_database_with_data(make_category):
    make_category()

    with pytest.raises(CommandError, match="empty"):
        benchmark(products=10, runs=1)


def test_refuses_to_run_when_only_deleted_rows_are_left(make_category, make_product):
    # Deleted rows are still real data, so the database is not a throwaway one.
    category = make_category()
    make_product(category)
    Product.objects.update(deleted_at=timezone.now())
    Category.objects.update(deleted_at=timezone.now())

    with pytest.raises(CommandError, match="empty"):
        benchmark(products=10, runs=1)


# ANALYZE TABLE commits implicitly, so this test cannot run inside the
# usual rolled-back transaction; the tables are emptied after it instead.
@pytest.mark.django_db(transaction=True)
def test_generates_the_catalog_and_reports_every_search():
    output = benchmark(products=300, runs=1)

    assert Product.objects.count() == 300
    assert Category.objects.count() == 1512
    assert "1512 categories, 300 products" in output
    for search in ["no filters, first page", "q: two words", "everything combined", "middle page"]:
        assert f"\n{search}: " in output
    # Every search reports how MariaDB read the products table.
    assert "count: catalog_product:" in output
    assert "rows : catalog_product:" in output
