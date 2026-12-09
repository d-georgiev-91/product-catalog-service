"""Custom serializer fields. No database."""

import unicodedata

import pytest
from rest_framework.exceptions import ValidationError

from catalog.models import Category, sku_validator
from catalog.serializers import IdField, NormalizedCharField, SkuField

COMPOSED = "йогурт"
DECOMPOSED = unicodedata.normalize("NFD", COMPOSED)


def test_decomposed_text_becomes_composed():
    assert NormalizedCharField().to_internal_value(DECOMPOSED) == COMPOSED


def test_composed_text_is_unchanged():
    assert NormalizedCharField().to_internal_value(COMPOSED) == COMPOSED


@pytest.mark.parametrize(
    "decomposed, composed",
    [("é", "é"), ("ё", "ё"), ("й", "й")],
    ids=["latin-e-acute", "cyrillic-yo", "cyrillic-short-i"],
)
def test_combining_marks_are_merged_into_one_letter(decomposed, composed):
    assert NormalizedCharField().to_internal_value(decomposed) == composed


def test_normalized_text_is_still_trimmed():
    assert NormalizedCharField().to_internal_value(f"  {DECOMPOSED}  ") == COMPOSED


def test_normalization_keeps_length_limits_meaningful():
    # Validators run on the normalized value: 6 letters, although 7 code
    # points arrived.
    field = NormalizedCharField(max_length=6)

    assert field.run_validation(DECOMPOSED) == COMPOSED


@pytest.mark.parametrize("value", ["milk-1", "Milk-1", "MILK-1", "  milk-1 "])
def test_sku_is_uppercased_and_trimmed(value):
    assert SkuField().to_internal_value(value) == "MILK-1"


def test_sku_format_is_checked_after_uppercasing():
    from catalog.models import sku_validator

    field = SkuField(validators=[sku_validator])

    assert field.run_validation("yog-003") == "YOG-003"
    with pytest.raises(ValidationError):
        field.run_validation("yog 003")


@pytest.mark.parametrize("value", [1.9, 1.5, "1.5", True, "1e2x", "", [1], {"id": 1}])
def test_id_must_be_a_whole_number(value):
    # Rejected before any database lookup, which this test could not make.
    with pytest.raises(ValidationError, match="valid integer"):
        IdField(queryset=Category.objects.all()).to_internal_value(value)


@pytest.mark.parametrize("value", ["straße-1", "mılk-1", "ﬁx-1", "ｍｉｌｋ-1"])
def test_non_ascii_sku_is_rejected_not_rewritten(value):
    # str.upper() would turn these into STRASSE-1, MILK-1, FIX-1: a different
    # code than the client sent. Left as they are, the format check fails.
    with pytest.raises(ValidationError):
        SkuField(validators=[sku_validator]).run_validation(value)
