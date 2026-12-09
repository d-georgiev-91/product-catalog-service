from rest_framework import generics

from catalog.concurrency import ETagMixin, OptimisticConcurrencyMixin
from catalog.exceptions import Conflict
from catalog.models import Category
from catalog.serializers import CategorySerializer


class CategoryListCreateView(ETagMixin, generics.ListCreateAPIView):
    # Stable ordering, so pagination never skips or repeats rows.
    queryset = Category.objects.order_by("id")
    serializer_class = CategorySerializer


class CategoryDetailView(OptimisticConcurrencyMixin, generics.RetrieveUpdateDestroyAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

    def perform_destroy(self, instance):
        # Deliberate policy: products and subcategories are never left behind
        # or moved implicitly. Related managers only count active rows, so
        # deleted products do not block the category.
        if instance.children.exists() or instance.products.exists():
            raise Conflict(
                "The category still has subcategories or products. Move or delete them first."
            )
        super().perform_destroy(instance)
