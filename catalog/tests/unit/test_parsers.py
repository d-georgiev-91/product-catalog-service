"""Request bodies that must be rejected, not crash the server. No database."""

import io

import pytest
from rest_framework.exceptions import ParseError

from catalog.parsers import SafeJSONParser


def parse(body: str):
    return SafeJSONParser().parse(io.BytesIO(body.encode()))


def test_ordinary_json_is_parsed():
    assert parse('{"name": "Мляко", "parent": [1]}') == {"name": "Мляко", "parent": [1]}


@pytest.mark.parametrize(
    "body",
    ["[" * 100_000 + "]" * 100_000, '{"a":' * 100_000 + "1" + "}" * 100_000],
    ids=["arrays", "objects"],
)
def test_deeply_nested_json_is_a_parse_error(body):
    with pytest.raises(ParseError, match="nested too deeply"):
        parse(body)


def test_invalid_json_is_still_a_parse_error():
    with pytest.raises(ParseError):
        parse("{")
