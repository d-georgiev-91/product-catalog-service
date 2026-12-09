from django.db.models import ProtectedError
from rest_framework import generics

from catalog.exceptions import Conflict
from catalog.models import Category
from catalog.serializers import CategorySerializer


class CategoryListCreateView(generics.ListCreateAPIView):
    # Stable ordering, so pagination never skips or repeats rows.
    queryset = Category.objects.order_by("id")
    serializer_class = CategorySerializer


class CategoryDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise Conflict(
                "The category still has subcategories or products. Move or delete them first."
            ) from None
