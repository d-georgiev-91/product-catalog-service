"""
Product search.

The API depends only on ProductSearch, so the database implementation can be
replaced by a search engine (Elasticsearch, Algolia) without touching the view
or its tests of the HTTP contract.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from django.db import connection
from django.db.models import Q

from catalog.models import Category, Product, normalize_sku


class Ordering(StrEnum):
    """How results are sorted; a minus sign means descending."""

    TITLE = "title"
    TITLE_DESC = "-title"
    PRICE = "price"
    PRICE_DESC = "-price"


@dataclass(frozen=True)
class SearchCriteria:
    """What to search for; every criterion is optional and they are combined with AND."""

    query: str = ""
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    category_id: int | None = None
    include_subcategories: bool = True
    ordering: Ordering = Ordering.TITLE


class ProductSearch(ABC):
    @abstractmethod
    def search(self, criteria: SearchCriteria):
        """Returns the matching products in a stable order.

        The result supports len()/count() and slicing, which is all the
        paginator needs; a search engine implementation would fetch one page
        of hits per slice instead of returning a QuerySet.
        """


class DatabaseProductSearch(ProductSearch):
    # Every order ends with the id, so it is total: equal titles or prices
    # never swap places between page requests. Equal prices are listed by
    # title, which is what a shopper would expect to see.
    # Each order matches an index read in one direction, so the first page
    # is read from the index instead of sorting the whole table: "title" and
    # "-title" use the title index (which ends with the id) forwards and
    # backwards; "price" and "-price" have an index each, because equal
    # prices are listed by title A-Z in both directions.
    ORDER_BY = {
        Ordering.TITLE: ("title", "id"),
        Ordering.TITLE_DESC: ("-title", "-id"),
        Ordering.PRICE: ("price", "title", "id"),
        Ordering.PRICE_DESC: ("-price", "title", "id"),
    }

    def search(self, criteria: SearchCriteria):
        products = Product.objects.select_related("category")

        if criteria.query:
            products = products.filter(self._matches_query(criteria.query))
        if criteria.min_price is not None:
            products = products.filter(price__gte=criteria.min_price)
        if criteria.max_price is not None:
            products = products.filter(price__lte=criteria.max_price)
        if criteria.category_id is not None:
            if criteria.include_subcategories:
                category_ids = self._subtree_ids(criteria.category_id)
            else:
                category_ids = [criteria.category_id]
            products = products.filter(category_id__in=category_ids)

        return products.order_by(*self.ORDER_BY[criteria.ordering])

    @staticmethod
    def _matches_query(query: str) -> Q:
        # Every word must appear somewhere in the title, in any order, so
        # "мляко кисело" finds "Кисело мляко 2%". The column collation makes
        # LIKE case-insensitive, also for Cyrillic. The whole query may also
        # be a product code, so one search box finds products by name or SKU.
        in_title = Q()
        for word in query.split():
            in_title &= Q(title__icontains=word)
        return in_title | Q(sku=normalize_sku(query))

    @staticmethod
    def _subtree_ids(category_id: int) -> list[int]:
        # The category and all its descendants in one query. The depth limit
        # keeps this far below MariaDB's 1000 iterations, past which the
        # recursion would stop silently and miss the deepest categories.
        # UNION (not UNION ALL) drops rows already found, so even a cycle in
        # broken data ends the recursion instead of running forever.
        table = connection.ops.quote_name(Category._meta.db_table)
        sql = f"""
            WITH RECURSIVE subtree (id) AS (
                SELECT id FROM {table} WHERE id = %s AND deleted_at IS NULL
                UNION
                SELECT child.id FROM {table} AS child
                JOIN subtree ON child.parent_id = subtree.id
                WHERE child.deleted_at IS NULL
            )
            SELECT id FROM subtree
        """
        with connection.cursor() as cursor:
            cursor.execute(sql, [category_id])
            return [row[0] for row in cursor.fetchall()]
