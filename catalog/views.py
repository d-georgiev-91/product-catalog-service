import logging
import time

from django.conf import settings
from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.utils import extend_schema
from rest_framework import generics, serializers
from rest_framework.parsers import MultiPartParser

from catalog.concurrency import ETagMixin, OptimisticConcurrencyMixin
from catalog.exceptions import Conflict, PayloadTooLarge
from catalog.models import Category, CategoryTreeLock, Image, Product
from catalog.search import DatabaseProductSearch, ProductSearch
from catalog.serializers import (
    CYCLE_MESSAGE,
    DEPTH_MESSAGE,
    CategorySerializer,
    ImageSerializer,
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


class ImageUploadView(generics.CreateAPIView):
    queryset = Image.objects.all()
    serializer_class = ImageSerializer
    parser_classes = [MultiPartParser]

    def create(self, request, *args, **kwargs):
        # Refuse an oversized upload before reading it: Django would otherwise
        # stream the whole body to a temporary file first. A little headroom
        # for the multipart framing around the file.
        if int(request.META.get("CONTENT_LENGTH") or 0) > settings.IMAGE_MAX_BYTES + 64 * 1024:
            raise PayloadTooLarge()
        return super().create(request, *args, **kwargs)


class ImageDetailView(generics.RetrieveAPIView):
    queryset = Image.objects.all()
    serializer_class = ImageSerializer


# A plain Django view, so it answers in JSON itself where DRF would. It only
# reads, so Django's CSRF check (meant for cookie-authenticated writes) has
# nothing to protect and would answer every write with an HTML 403.
@csrf_exempt
def image_file(request, pk):
    """The image itself. In production a CDN would serve these from storage."""
    if request.method not in ("GET", "HEAD"):
        response = JsonResponse({"detail": f'Method "{request.method}" not allowed.'}, status=405)
        response["Allow"] = "GET, HEAD"
        return response
    image = get_object_or_404(Image, pk=pk)
    try:
        file = image.file.open("rb")
    except FileNotFoundError:
        # The database and the stored files disagree (a lost volume, a restore
        # from different points in time): data loss someone has to look at,
        # but for the client simply an image that is not there.
        logger.error(
            "Image file is missing from storage",
            extra={"event": "image_file_missing", "image_id": image.pk, "file": image.file.name},
        )
        raise Http404 from None
    response = FileResponse(file, content_type=image.content_type)
    # An image never changes (a new picture is a new id), so browsers and
    # CDNs may keep it for a year without asking again.
    response["Cache-Control"] = "public, max-age=31536000, immutable"
    return response
