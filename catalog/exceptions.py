from django.db import IntegrityError
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.views import exception_handler as drf_exception_handler

from catalog.base_models import StaleObjectError


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state of the resource."
    default_code = "conflict"


class PreconditionFailed(APIException):
    status_code = status.HTTP_412_PRECONDITION_FAILED
    default_detail = (
        "The resource was modified by someone else. Fetch the latest version and try again."
    )
    default_code = "precondition_failed"


class PreconditionRequired(APIException):
    status_code = status.HTTP_428_PRECONDITION_REQUIRED
    default_detail = 'The If-Match header is required, e.g. If-Match: "3".'
    default_code = "precondition_required"


def exception_handler(exc, context):
    # Validation checks for duplicates before saving, but two concurrent requests
    # can still both pass them. The database constraint then rejects the second
    # one, which is a conflict for the client and not a server error.
    if isinstance(exc, IntegrityError):
        exc = Conflict()
    # A save() from a stale instance means someone else changed the resource.
    elif isinstance(exc, StaleObjectError):
        exc = PreconditionFailed()
    return drf_exception_handler(exc, context)
