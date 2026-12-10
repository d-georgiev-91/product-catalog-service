"""The nginx proxy's settings that must agree with the service's own."""

import re
from pathlib import Path

from django.conf import settings

CONFIG = Path(__file__).resolve().parents[3] / "docker" / "nginx" / "default.conf"
UNITS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}


def client_max_body_size() -> int:
    number, unit = re.search(
        r"^\s*client_max_body_size (\d+)([kmg]?);", CONFIG.read_text(), re.M
    ).groups()
    return int(number) * UNITS[unit]


def test_proxy_lets_through_every_upload_the_service_accepts():
    # The service refuses requests above the image limit plus room for the
    # form around the file; a lower proxy limit would refuse valid images.
    assert client_max_body_size() >= settings.IMAGE_MAX_BYTES + 64 * 1024


def test_proxy_refuses_what_the_service_would_refuse_anyway():
    # Far above the limit, it would only let oversized bodies through to
    # gunicorn for nothing.
    assert client_max_body_size() <= 2 * settings.IMAGE_MAX_BYTES
