from django.db import IntegrityError
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.views import exception_handler as drf_exception_handler


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state of the resource."
    default_code = "conflict"


def exception_handler(exc, context):
    # Validation checks for duplicates before saving, but two concurrent requests
    # can still both pass them. The database constraint then rejects the second
    # one, which is a conflict for the client and not a server error.
    if isinstance(exc, IntegrityError):
        exc = Conflict()
    return drf_exception_handler(exc, context)
