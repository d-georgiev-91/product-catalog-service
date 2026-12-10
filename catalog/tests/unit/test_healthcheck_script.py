"""Docker's health check script (docker/healthcheck.py). No database, no server."""

import importlib.util
import io
import urllib.error
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "docker" / "healthcheck.py"
spec = importlib.util.spec_from_file_location("healthcheck", SCRIPT)
healthcheck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(healthcheck)


@pytest.mark.parametrize(
    ("allowed_hosts", "expected"),
    [
        ("localhost,127.0.0.1", "localhost"),
        ("catalog.example.com", "catalog.example.com"),
        (" catalog.example.com , localhost", "catalog.example.com"),
        (".example.com", "example.com"),
        ("*", "localhost"),
        ("", "localhost"),
    ],
)
def test_asks_for_a_host_name_django_allows(allowed_hosts, expected):
    assert healthcheck.host_header(allowed_hosts) == expected


class FakeResponse(io.BytesIO):
    status = 200


def test_ready_service_exits_0(monkeypatch):
    sent = {}

    def urlopen(request, timeout):
        sent.update(host=request.get_header("Host"), url=request.full_url, timeout=timeout)
        return FakeResponse(b'{"status": "ok"}')

    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", "catalog.example.com")

    assert healthcheck.main() == 0
    assert sent == {
        "host": "catalog.example.com",
        "url": "http://127.0.0.1:8000/api/health/",
        "timeout": 5,
    }


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.HTTPError(healthcheck.URL, 503, "Service Unavailable", {}, None),
        urllib.error.URLError(ConnectionRefusedError()),
        TimeoutError(),
    ],
    ids=["unavailable", "not listening yet", "too slow"],
)
def test_service_that_is_not_ready_exits_1(monkeypatch, failure):
    def urlopen(request, timeout):
        raise failure

    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", urlopen)

    assert healthcheck.main() == 1
