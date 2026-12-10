"""
Structured logging.

In production every log record is written to stdout as one JSON object per
line, which Docker and log collectors (Loki, ELK, CloudWatch) parse without
any configuration. In development the same records are printed as readable
text. Fields passed with extra={...} become top-level keys, so events can be
filtered by name and value (e.g. event=conflict, model=Product).
"""

import json
import logging
from datetime import UTC, datetime

from django.core.exceptions import ImproperlyConfigured

# Attributes every LogRecord has. Anything else on a record came from extra={...}.
STANDARD_ATTRIBUTES = frozenset(
    vars(logging.LogRecord("", logging.INFO, "", 0, "", None, None))
) | {"message", "asctime"}


def extra_fields(record: logging.LogRecord) -> dict:
    return {key: value for key, value in vars(record).items() if key not in STANDARD_ATTRIBUTES}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            **extra_fields(record),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        # default=str keeps logging from failing on values JSON can't represent
        # (Decimal, UUID, datetime); ensure_ascii=False keeps Cyrillic readable.
        return json.dumps(entry, ensure_ascii=False, default=str)


def single_line(text: str) -> str:
    """Escapes line breaks, so a value from a request cannot start a fake log line."""
    return text.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")


class TextFormatter(logging.Formatter):
    def __init__(self):
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")

    def formatMessage(self, record: logging.LogRecord) -> str:
        # The message can contain request data too, e.g. the path in Django's
        # "Internal Server Error: /path" (where %0A in a URL is a line break).
        return single_line(super().formatMessage(record))

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        fields = " ".join(
            f"{key}={single_line(str(value))}" for key, value in extra_fields(record).items()
        )
        if not fields:
            return line
        # The traceback, if any, stays on the lines after the fields.
        first, newline, rest = line.partition("\n")
        return f"{first} {fields}{newline}{rest}"


FORMATTERS = {"json": JsonFormatter, "text": TextFormatter}


def logging_config(log_format: str, level: str) -> dict:
    """The LOGGING setting: everything goes to stdout in the chosen format."""
    if log_format not in FORMATTERS:
        raise ImproperlyConfigured(
            f"LOG_FORMAT must be one of {sorted(FORMATTERS)}, not {log_format!r}."
        )
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {"()": FORMATTERS[log_format]},
            # Django's own format for the development server's access log.
            "django.server": {
                "()": "django.utils.log.ServerFormatter",
                "format": "[{server_time}] {message}",
                "style": "{",
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "formatter": "default",
            },
            "django.server": {"class": "logging.StreamHandler", "formatter": "django.server"},
        },
        "root": {"handlers": ["console"], "level": level},
        "loggers": {
            # Django attaches its own console handler to this logger. Removing
            # it (handlers: []) sends its records to ours, in the same format,
            # instead of printing them twice.
            "django": {"handlers": [], "level": "INFO", "propagate": True},
            # Reconfiguring "django" resets its children, so the access log of
            # runserver (not used in production) gets its handler back here.
            "django.server": {"handlers": ["django.server"], "level": "INFO", "propagate": False},
            # Django logs every 4xx here as a warning. Our own code logs the
            # client errors that matter, so only server errors (with their
            # traceback) are kept.
            "django.request": {"level": "ERROR"},
            # Requests for a host name we do not serve are answered with 400.
            # Scanners send them all the time; logged as errors they would
            # bury the real ones.
            "django.security.DisallowedHost": {"handlers": [], "propagate": False},
        },
    }
