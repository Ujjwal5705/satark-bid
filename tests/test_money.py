from decimal import Decimal

import pytest

from satark.money import amount_to_words, format_indian, parse_amount, readings, words_to_amount


@pytest.mark.parametrize("text, value", [
    ("Rs. 14,50,000", 1450000),
    ("₹14,50,000/-", 1450000),
    ("1,450,000", 1450000),
    ("INR 1450000 only", 1450000),
    ("14.5 lakh", 1450000),
    ("Rs. 2 Crore", 20000000),
    ("7,392.50", Decimal("7392.50")),
    ("1.055", None),
    ("12.345", None),
    ("12.345 crore", 123450000),
    ("0.500", Decimal("0.5")),
    ("4,32.500", 432500),
    ("Rs. 6.33.000", 633000),
    ("6.33,000.50", Decimal("633000.50")),
    ("270.50", Decimal("270.50")),
    ("1.055 lakh", 105500),
])
def test_reads_common_formats(text, value):
    assert parse_amount(text) == value


@pytest.mark.parametrize("text", ["", None, "14,50,00", "1,2,3", "14 50 000", "12 apples", "not found"])
def test_refuses_unclear_amounts(text):
    assert parse_amount(text) is None


@pytest.mark.parametrize("n", [1, 19, 40, 101, 1450000, 145000, 99999999, 12345678901])
def test_words_round_trip(n):
    assert words_to_amount(f"Rupees {amount_to_words(n)} Only") == n


def test_words_reject_noise_and_bad_order():
    assert words_to_amount("Fourteen Lakh smudge Thousand") is None
    assert words_to_amount("Two Thousand Three Lakh") is None


def test_indian_grouping():
    assert format_indian(1450000) == "14,50,000"
    assert format_indian(999) == "999"
    assert format_indian(Decimal("123456.50")) == "1,23,456.50"


def test_a_dot_before_three_digits_has_two_meanings():
    assert readings("Rs. 50.000") == [50, 50000] and readings("6.33.000") == [633000]
    assert readings("06.07.2026") == [] and readings(None) == []
