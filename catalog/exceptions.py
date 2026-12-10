import logging

from django.db import IntegrityError
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.views import exception_handler as drf_exception_handler

from catalog.base_models import StaleObjectError

logger = logging.getLogger(__name__)

# Client errors worth logging: each means a write was refused because of the
# current state of the data, not because the request itself was malformed.
# Ordinary validation errors (400) and missing resources (404) are not logged.
LOGGED_STATUSES = {
    status.HTTP_409_CONFLICT: ("conflict", logging.INFO),
    status.HTTP_412_PRECONDITION_FAILED: ("precondition_failed", logging.INFO),
    # A client that never sends If-Match is not following the protocol.
    status.HTTP_428_PRECONDITION_REQUIRED: ("precondition_required", logging.WARNING),
}


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state of the resource."
    default_code = "conflict"


class PayloadTooLarge(APIException):
    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_detail = "The request body is too large."
    default_code = "payload_too_large"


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
        # Rare, and a sign of real concurrent writes, so worth a warning.
        logger.warning(
            "Database constraint rejected a write",
            extra={"event": "constraint_violation", "error": str(exc)},
        )
        exc = Conflict()
    # A save() from a stale instance means someone else changed the resource.
    elif isinstance(exc, StaleObjectError):
        exc = PreconditionFailed()
    response = drf_exception_handler(exc, context)
    if response is not None and response.status_code in LOGGED_STATUSES:
        log_refused_request(response, context.get("request"))
    return response


def log_refused_request(response, request):
    event, level = LOGGED_STATUSES[response.status_code]
    fields = {"event": event, "status": response.status_code}
    if request is not None:
        fields.update(method=request.method, path=request.path)
    detail = response.data.get("detail") if isinstance(response.data, dict) else None
    logger.log(level, str(detail or event), extra=fields)
