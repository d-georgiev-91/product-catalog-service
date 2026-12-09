from django.db.models import ProtectedError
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
        try:
            super().perform_destroy(instance)
        except ProtectedError:
            raise Conflict(
                "The category still has subcategories or products. Move or delete them first."
            ) from None
