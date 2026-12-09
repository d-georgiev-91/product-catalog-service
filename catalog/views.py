import logging
import time

from django.conf import settings
from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import generics, serializers

from catalog.concurrency import ETagMixin, OptimisticConcurrencyMixin
from catalog.exceptions import Conflict
from catalog.models import Category, CategoryTreeLock, Product
from catalog.search import DatabaseProductSearch, ProductSearch
from catalog.serializers import (
    CYCLE_MESSAGE,
    DEPTH_MESSAGE,
    CategorySerializer,
    ProductSearchParamsSerializer,
    ProductSerializer,
)

logger = logging.getLogger(__name__)


def lock_category(pk):
    """Locks the category row until the surrounding transaction ends.

    Returns None when the category has been deleted in the meantime.

    Versions protect a single row, but "an active product or subcategory never
    belongs to a deleted category" spans two tables: deleting a category and
    adding something to it would each check the other's table and then write
    their own row. Both sides take this lock first, so one of them waits for
    the other to commit and then sees its change. A locking read always sees
    the latest committed data.
    """
    return Category.objects.select_for_update().filter(pk=pk).first()


def lock_still_active_category(category, field):
    if category is not None and lock_category(category.pk) is None:
        # The same answer as when the category was already deleted at validation.
        raise serializers.ValidationError(
            {field: [f'Invalid pk "{category.pk}" - object does not exist.']}
        )


class CategoryListCreateView(ETagMixin, generics.ListCreateAPIView):
    # Stable ordering, so pagination never skips or repeats rows.
    queryset = Category.objects.order_by("id")
    serializer_class = CategorySerializer

    def perform_create(self, serializer):
        parent = serializer.validated_data.get("parent")
        with transaction.atomic():
            if parent is not None:
                # A move committed since validation may have pushed the parent
                # deeper; changes to the tree shape run one at a time.
                CategoryTreeLock.acquire()
                if Category().would_be_too_deep(parent):
                    raise serializers.ValidationError({"parent": [DEPTH_MESSAGE]})
            lock_still_active_category(parent, "parent")
            super().perform_create(serializer)


class CategoryDetailView(OptimisticConcurrencyMixin, generics.RetrieveUpdateDestroyAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

    def perform_update(self, serializer):
        category = serializer.instance
        parent = serializer.validated_data.get("parent", category.parent)
        with transaction.atomic():
            if parent != category.parent:
                CategoryTreeLock.acquire()
                # Another move may have committed since validation.
                if category.would_create_cycle(parent):
                    raise serializers.ValidationError({"parent": [CYCLE_MESSAGE]})
                if category.would_be_too_deep(parent):
                    raise serializers.ValidationError({"parent": [DEPTH_MESSAGE]})
            lock_still_active_category(serializer.validated_data.get("parent"), "parent")
            super().perform_update(serializer)

    def perform_destroy(self, instance):
        with transaction.atomic():
            # Locked before the check, so a product or subcategory being added
            # right now either waits for the deletion or is seen by the check.
            lock_category(instance.pk)
            # Deliberate policy: products and subcategories are never left
            # behind or moved implicitly. Related managers only count active
            # rows, so deleted products do not block the category.
            if instance.children.exists() or instance.products.exists():
                raise Conflict(
                    "The category still has subcategories or products. Move or delete them first."
                )
            super().perform_destroy(instance)


class ProductListCreateView(ETagMixin, generics.ListCreateAPIView):
    # select_related loads the categories in the same query, instead of one
    # extra query per product for category_name.
    queryset = Product.objects.select_related("category").order_by("id")
    serializer_class = ProductSerializer

    def perform_create(self, serializer):
        with transaction.atomic():
            lock_still_active_category(serializer.validated_data["category"], "category")
            super().perform_create(serializer)


class ProductDetailView(OptimisticConcurrencyMixin, generics.RetrieveUpdateDestroyAPIView):
    queryset = Product.objects.select_related("category")
    serializer_class = ProductSerializer

    def perform_update(self, serializer):
        with transaction.atomic():
            lock_still_active_category(serializer.validated_data.get("category"), "category")
            super().perform_update(serializer)


class ProductSearchView(generics.ListAPIView):
    serializer_class = ProductSerializer
    # The only dependency on how search works; replaceable by another backend.
    product_search: ProductSearch = DatabaseProductSearch()

    @extend_schema(parameters=[ProductSearchParamsSerializer])
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def list(self, request, *args, **kwargs):
        started = time.perf_counter()
        response = super().list(request, *args, **kwargs)
        duration_ms = round((time.perf_counter() - started) * 1000)
        # The database search uses LIKE '%word%', which can't use an index.
        # Slow searches are the first sign that it no longer scales.
        if duration_ms >= settings.SLOW_SEARCH_MS:
            logger.warning(
                "Slow search took %d ms",
                duration_ms,
                extra={
                    "event": "slow_search",
                    "duration_ms": duration_ms,
                    "params": request.query_params.dict(),
                    "count": response.data.get("count"),
                },
            )
        return response

    def get_queryset(self):
        params = ProductSearchParamsSerializer(data=self.request.query_params)
        params.is_valid(raise_exception=True)
        return self.product_search.search(params.to_criteria())
