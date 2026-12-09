from rest_framework import generics

from catalog.concurrency import ETagMixin, OptimisticConcurrencyMixin
from catalog.exceptions import Conflict
from catalog.models import Category, Product
from catalog.serializers import CategorySerializer, ProductSerializer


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


class ProductListCreateView(ETagMixin, generics.ListCreateAPIView):
    # select_related loads the categories in the same query, instead of one
    # extra query per product for category_name.
    queryset = Product.objects.select_related("category").order_by("id")
    serializer_class = ProductSerializer


class ProductDetailView(OptimisticConcurrencyMixin, generics.RetrieveUpdateDestroyAPIView):
    queryset = Product.objects.select_related("category")
    serializer_class = ProductSerializer
