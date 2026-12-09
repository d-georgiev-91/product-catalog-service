"""
Optimistic concurrency with ETags.

Every response for a single resource carries its version as an ETag. Clients
send it back in If-Match when they change or delete the resource, and the
change is applied only if nobody else has changed the resource in between.
"""

import logging
import re

from django.db.models import F
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema

from catalog.exceptions import PreconditionFailed, PreconditionRequired

logger = logging.getLogger(__name__)

IF_MATCH = OpenApiParameter(
    name="If-Match",
    location=OpenApiParameter.HEADER,
    required=True,
    description='ETag of the resource as last seen by the client, e.g. "3".',
)

UNSAFE_METHODS = ("PUT", "PATCH", "DELETE")

# Exactly the ETags we send: one quoted string of ASCII digits. int() alone
# would also accept "+3", "1_0" or non-Latin digits. Versions are unsigned
# INTs, so never longer than 10 digits; the bound also keeps int() away from
# huge inputs, which it refuses with an error past 4,300 digits.
ETAG_PATTERN = re.compile(r'"([0-9]{1,10})"')


def etag(version: int) -> str:
    return f'"{version}"'


class ETagMixin:
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        data = getattr(response, "data", None)
        if response.status_code in (200, 201) and isinstance(data, dict) and "version" in data:
            response["ETag"] = etag(data["version"])
        return response


class OptimisticConcurrencyMixin(ETagMixin):
    def expected_version(self) -> int:
        header = self.request.headers.get("If-Match")
        if header is None:
            raise PreconditionRequired()
        match = ETAG_PATTERN.fullmatch(header.strip())
        if match is None:
            # A value that is not one of our ETags can never match.
            raise PreconditionFailed()
        return int(match.group(1))

    def get_object(self):
        instance = super().get_object()
        # Fail fast, before validating a request made against outdated data.
        if self.request.method in UNSAFE_METHODS and self.expected_version() != instance.version:
            raise PreconditionFailed()
        return instance

    def perform_update(self, serializer):
        # The version check and the write are one conditional UPDATE, so a
        # concurrent change between get_object() and here is still detected,
        # without locking the row.
        instance = serializer.instance
        updated = (
            type(instance)
            .objects.filter(pk=instance.pk, version=self.expected_version())
            .update(
                **serializer.validated_data,
                version=F("version") + 1,
                updated_at=timezone.now(),
            )
        )
        if not updated:
            raise PreconditionFailed()
        instance.refresh_from_db()

    def perform_destroy(self, instance):
        # Deletion is soft: the row is kept and hidden by setting deleted_at,
        # with the same version check as an update.
        now = timezone.now()
        deleted = (
            type(instance)
            .objects.filter(pk=instance.pk, version=self.expected_version())
            .update(deleted_at=now, updated_at=now, version=F("version") + 1)
        )
        if not deleted:
            raise PreconditionFailed()
        # Deletion can't be undone through the API, so we keep a trace of what
        # was deleted (the row itself stays in the database).
        logger.info(
            "Deleted %s %s",
            type(instance).__name__,
            instance.pk,
            extra={
                "event": "deleted",
                "model": type(instance).__name__,
                "id": instance.pk,
                "label": str(instance),
            },
        )

    # Documents the header in the API schema; generic views are described
    # through their HTTP method handlers.
    @extend_schema(parameters=[IF_MATCH])
    def put(self, request, *args, **kwargs):
        return super().put(request, *args, **kwargs)

    @extend_schema(parameters=[IF_MATCH])
    def patch(self, request, *args, **kwargs):
        return super().patch(request, *args, **kwargs)

    @extend_schema(parameters=[IF_MATCH])
    def delete(self, request, *args, **kwargs):
        return super().delete(request, *args, **kwargs)
