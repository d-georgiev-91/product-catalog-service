"""Request bodies that must be rejected, not crash the server. No database."""

import io
import time

import pytest
from rest_framework.exceptions import ParseError

from catalog.parsers import MAX_JSON_DEPTH, SafeJSONParser, is_nested_too_deeply


def parse(body: str | bytes, encoding=None):
    content = body.encode() if isinstance(body, str) else body
    context = {"encoding": encoding} if encoding else {}
    return SafeJSONParser().parse(io.BytesIO(content), parser_context=context)


def nested(depth: int) -> str:
    return "[" * depth + "]" * depth


def test_ordinary_json_is_parsed():
    assert parse('{"name": "Мляко", "parent": [1]}') == {"name": "Мляко", "parent": [1]}


def test_json_at_the_depth_limit_is_parsed():
    assert parse(nested(MAX_JSON_DEPTH)) is not None


@pytest.mark.parametrize(
    "body",
    [
        nested(MAX_JSON_DEPTH + 1),
        nested(100_000),
        '{"a":' * 100_000 + "1" + "}" * 100_000,
    ],
    ids=["one level too deep", "arrays", "objects"],
)
def test_deeper_json_is_a_parse_error(body):
    # Rejected before parsing, so the result never depends on how much stack
    # the machine gives the parser; CI runs with a larger stack than most.
    with pytest.raises(ParseError, match=f"more than {MAX_JSON_DEPTH} levels"):
        parse(body)


@pytest.mark.parametrize(
    "text",
    [
        '{"title": "[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[["}',
        r'{"title": "\"[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[\""}',
    ],
    ids=["brackets in a string", "escaped quotes in a string"],
)
def test_brackets_inside_strings_do_not_count(text):
    assert not is_nested_too_deeply(text)


def test_depth_check_is_fast_on_the_largest_possible_body():
    # 2.5 MB, Django's limit for a request body.
    body = nested(1_250_000)

    started = time.perf_counter()
    assert is_nested_too_deeply(body)

    assert time.perf_counter() - started < 1


def test_invalid_json_is_still_a_parse_error():
    with pytest.raises(ParseError):
        parse("{")


def test_body_that_does_not_match_its_charset_is_a_parse_error():
    with pytest.raises(ParseError):
        parse(b'{"name": "\xff\xfe"}')


def test_compression_codec_as_charset_is_refused():
    with pytest.raises(ParseError, match="Unsupported charset"):
        parse(b"{}", encoding="bz2_codec")
