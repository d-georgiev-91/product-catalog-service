"""How exceptions become HTTP responses. No database."""

from django.db import IntegrityError
from rest_framework.exceptions import ValidationError

from catalog.base_models import StaleObjectError
from catalog.exceptions import Conflict, PreconditionFailed, exception_handler


def test_integrity_error_becomes_409():
    assert exception_handler(IntegrityError("duplicate"), {}).status_code == 409


def test_stale_save_becomes_412():
    assert exception_handler(StaleObjectError(), {}).status_code == 412


def test_api_exceptions_keep_their_status_and_message():
    response = exception_handler(Conflict("SKU taken"), {})

    assert response.status_code == 409
    assert response.data == {"detail": "SKU taken"}


def test_validation_errors_stay_400_with_field_messages():
    response = exception_handler(ValidationError({"price": ["Invalid."]}), {})

    assert response.status_code == 400
    assert response.data == {"price": ["Invalid."]}


def test_precondition_failed_tells_the_client_what_to_do():
    response = exception_handler(PreconditionFailed(), {})

    assert "Fetch the latest version" in response.data["detail"]


def test_unexpected_errors_are_left_to_django():
    # None means "not handled": Django answers 500 and reports the error.
    assert exception_handler(ZeroDivisionError(), {}) is None
