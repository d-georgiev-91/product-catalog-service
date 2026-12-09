"""Log formats, the logging setting and the events logged for refused requests. No database."""

import json
import logging
import sys
from decimal import Decimal

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.test import APIRequestFactory

from catalog.base_models import StaleObjectError
from catalog.exceptions import Conflict, PreconditionRequired, exception_handler
from config.logs import JsonFormatter, TextFormatter, logging_config


def make_record(message="Deleted Product 7", level=logging.INFO, exc_info=None, **extra):
    record = logging.LogRecord("catalog.test", level, __file__, 1, message, None, exc_info)
    record.__dict__.update(extra)
    return record


def as_json(record):
    return json.loads(JsonFormatter().format(record))


# JSON format


def test_json_has_the_standard_fields():
    entry = as_json(make_record())

    assert entry["level"] == "INFO"
    assert entry["logger"] == "catalog.test"
    assert entry["message"] == "Deleted Product 7"
    assert entry["time"].endswith("+00:00")


def test_json_puts_extra_fields_at_the_top_level():
    entry = as_json(make_record(event="deleted", model="Product", id=7))

    assert entry["event"] == "deleted"
    assert entry["model"] == "Product"
    assert entry["id"] == 7


def test_json_leaves_out_internal_record_attributes():
    entry = as_json(make_record(event="deleted"))

    assert set(entry) == {"time", "level", "logger", "message", "event"}


def test_json_is_a_single_line_even_with_a_traceback():
    try:
        raise ZeroDivisionError("division by zero")
    except ZeroDivisionError:
        record = make_record(level=logging.ERROR, exc_info=sys.exc_info())

    line = JsonFormatter().format(record)

    assert "\n" not in line
    assert "ZeroDivisionError" in json.loads(line)["exception"]


def test_json_keeps_cyrillic_readable():
    line = JsonFormatter().format(make_record(label="Кисело мляко"))

    assert "Кисело мляко" in line


def test_json_writes_values_it_cannot_represent_as_strings():
    entry = as_json(make_record(price=Decimal("1.20")))

    assert entry["price"] == "1.20"


def test_json_formats_message_arguments():
    record = logging.LogRecord("catalog", logging.INFO, "", 1, "Took %d ms", (12,), None)

    assert as_json(record)["message"] == "Took 12 ms"


# Text format


def test_text_appends_extra_fields_as_key_value_pairs():
    line = TextFormatter().format(make_record(event="deleted", id=7))

    assert line.endswith("INFO catalog.test: Deleted Product 7 event=deleted id=7")


def test_text_without_extra_fields_is_just_the_message():
    assert TextFormatter().format(make_record()).endswith("catalog.test: Deleted Product 7")


def test_text_keeps_the_fields_on_the_first_line_of_a_traceback():
    try:
        raise ZeroDivisionError
    except ZeroDivisionError:
        record = make_record(level=logging.ERROR, exc_info=sys.exc_info(), event="boom")

    first, _, rest = TextFormatter().format(record).partition("\n")

    assert first.endswith("event=boom")
    assert "ZeroDivisionError" in rest


# The LOGGING setting


@pytest.mark.parametrize(
    ("log_format", "formatter"), [("json", JsonFormatter), ("text", TextFormatter)]
)
def test_config_uses_the_chosen_format(log_format, formatter):
    config = logging_config(log_format, "INFO")

    assert config["formatters"]["default"]["()"] is formatter


def test_config_writes_to_stdout_at_the_chosen_level():
    config = logging_config("json", "WARNING")

    assert config["handlers"]["console"]["stream"] == "ext://sys.stdout"
    assert config["root"] == {"handlers": ["console"], "level": "WARNING"}


def test_config_keeps_only_server_errors_from_django_request():
    assert logging_config("json", "INFO")["loggers"]["django.request"]["level"] == "ERROR"


def test_config_sends_django_records_through_our_handler_once():
    loggers = logging_config("json", "INFO")["loggers"]

    assert loggers["django"]["handlers"] == []
    assert loggers["django"]["propagate"] is True
    # The development server's access log keeps its own handler only.
    assert loggers["django.server"]["propagate"] is False


def test_config_drops_requests_for_foreign_host_names():
    logger = logging_config("json", "INFO")["loggers"]["django.security.DisallowedHost"]

    assert logger == {"handlers": [], "propagate": False}


def test_unknown_format_is_a_configuration_error():
    with pytest.raises(ImproperlyConfigured, match="LOG_FORMAT"):
        logging_config("xml", "INFO")


# Events from the exception handler


@pytest.fixture
def catalog_logs(caplog):
    caplog.set_level(logging.INFO, logger="catalog")
    return caplog


def request_context(method="PATCH", path="/api/v1/products/7/"):
    return {"request": getattr(APIRequestFactory(), method.lower())(path)}


def test_conflict_is_logged_with_its_reason_and_the_request(catalog_logs):
    exception_handler(Conflict("SKU taken"), request_context())

    [record] = catalog_logs.records
    assert record.levelno == logging.INFO
    assert record.getMessage() == "SKU taken"
    assert (record.event, record.status) == ("conflict", 409)
    assert (record.method, record.path) == ("PATCH", "/api/v1/products/7/")


def test_stale_change_is_logged(catalog_logs):
    exception_handler(StaleObjectError(), request_context())

    [record] = catalog_logs.records
    assert (record.levelno, record.event, record.status) == (
        logging.INFO,
        "precondition_failed",
        412,
    )


def test_missing_if_match_is_logged_as_a_warning(catalog_logs):
    exception_handler(PreconditionRequired(), request_context(method="DELETE"))

    [record] = catalog_logs.records
    assert (record.levelno, record.event, record.method) == (
        logging.WARNING,
        "precondition_required",
        "DELETE",
    )


def test_constraint_violation_is_a_warning_followed_by_the_conflict(catalog_logs):
    exception_handler(IntegrityError("Duplicate entry 'SKU-1'"), request_context())

    violation, conflict = catalog_logs.records
    assert (violation.levelno, violation.event) == (logging.WARNING, "constraint_violation")
    assert "Duplicate entry" in violation.error
    assert conflict.event == "conflict"


def test_refused_request_is_logged_without_a_request_in_the_context(catalog_logs):
    exception_handler(Conflict(), {})

    [record] = catalog_logs.records
    assert record.event == "conflict"
    assert not hasattr(record, "path")


@pytest.mark.parametrize("exc", [ValidationError({"price": ["Invalid."]}), NotFound()])
def test_ordinary_client_errors_are_not_logged(catalog_logs, exc):
    exception_handler(exc, request_context())

    assert catalog_logs.records == []
