"""
Parsing of the If-Match header. No database: pytest-django would fail any
test here that tried to use one.
"""

from types import SimpleNamespace

import pytest

from catalog.concurrency import OptimisticConcurrencyMixin, etag
from catalog.exceptions import PreconditionFailed, PreconditionRequired


def expected_version(headers):
    view = OptimisticConcurrencyMixin()
    view.request = SimpleNamespace(headers=headers)
    return view.expected_version()


def test_etag_is_the_version_in_quotes():
    assert etag(3) == '"3"'


@pytest.mark.parametrize("version", [1, 7, 1234567])
def test_every_etag_we_send_is_accepted_back(version):
    assert expected_version({"If-Match": etag(version)}) == version


def test_surrounding_whitespace_is_ignored():
    assert expected_version({"If-Match": '  "3"  '}) == 3


def test_missing_header_requires_one():
    with pytest.raises(PreconditionRequired):
        expected_version({})


@pytest.mark.parametrize(
    "header",
    [
        "3",  # an entity tag must be quoted
        '"3',
        '3"',
        '""',
        '"abc"',
        '"-1"',
        '"+3"',
        '"1_0"',  # int() would read this as 10
        '"٣"',  # int() would read this Arabic-Indic digit as 3
        'W/"3"',  # weak tags never match in If-Match
        "*",
        '"3", "4"',
        "",
    ],
)
def test_anything_but_one_of_our_etags_fails_the_precondition(header):
    with pytest.raises(PreconditionFailed):
        expected_version({"If-Match": header})


def test_largest_possible_version_is_accepted():
    # Versions are stored as unsigned INTs.
    assert expected_version({"If-Match": '"4294967295"'}) == 4294967295


@pytest.mark.parametrize("digits", [11, 4301, 100_000])
def test_longer_versions_than_we_could_send_fail_the_precondition(digits):
    with pytest.raises(PreconditionFailed):
        expected_version({"If-Match": '"' + "9" * digits + '"'})
