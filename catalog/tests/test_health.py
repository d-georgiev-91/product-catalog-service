"""The health check that Docker (and a load balancer) asks before sending traffic."""

import logging

import pytest
from django.db import OperationalError, connection
from django.test import Client
from django.urls import reverse


def test_healthy_when_the_database_answers(api_client, db):
    response = api_client.get(reverse("health"))

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response["Cache-Control"] == "no-store"


class LostConnectionCursor:
    """An open connection whose server went away: the query itself fails."""

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def execute(self, sql):
        raise OperationalError(2013, "Lost connection to server during query")


def test_unavailable_when_the_database_does_not_answer(api_client, monkeypatch, caplog):
    monkeypatch.setattr(connection, "cursor", LostConnectionCursor)
    caplog.set_level(logging.WARNING, logger="config")

    response = api_client.get(reverse("health"))

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert response["Cache-Control"] == "no-store"
    [record] = [r for r in caplog.records if getattr(r, "event", None) == "health_check_failed"]
    assert "Lost connection" in record.error


def test_healthy_check_is_not_logged(api_client, db, caplog):
    caplog.set_level(logging.DEBUG, logger="config")

    api_client.get(reverse("health"))

    assert not [r for r in caplog.records if r.name.startswith("config")]


@pytest.mark.parametrize("method", ["post", "put", "delete"])
def test_only_reading_is_allowed(db, method):
    response = getattr(Client(enforce_csrf_checks=True), method)(reverse("health"))

    assert response.status_code == 405
    assert set(response.json()) == {"detail"}


def test_not_part_of_the_documented_api(api_client, db):
    paths = api_client.get(reverse("schema"), {"format": "json"}).json()["paths"]

    assert "/api/health/" not in paths


def test_unreachable_database_fails_within_seconds():
    # Otherwise a request waits until gunicorn kills the worker (30 s), and a
    # health check every few seconds would soon hold every worker.
    params = connection.get_connection_params()

    assert params["connect_timeout"] == 3
