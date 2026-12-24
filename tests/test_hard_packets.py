"""Packets that once got a wrong value accepted, and correct ones that must stay accepted.

Every case changes a few replies of the good packet in test_engine.
"""

import pytest

from satark.engine import ACCEPT, REVIEW, verdict
from satark.reader import parse_lines
from tests.test_engine import FIVE, GOOD, certificate, run

BILL = ("subtotal", "gst_amount", "grand_total", "form_price")
HALVES = [["CGST", "6%", "12,000"], ["SGST", "6%", "12,000"]]
NO_TAX = {"PRICE": "2,00,000", "WORDS": "Rupees Two Lakh Only"}


def fields(text):
    """Reply lines as the engine gets them, without the empty lists."""
    return {k: v for k, v in parse_lines(text).items() if k not in ("ITEM", "TAX") or v}


def check(expected, **kw):
    found, status, _ = run(**kw)
    assert {n: status[n] for n in expected} == expected
    return found


# --- the close-up shows a figure, but not whose figure it is

@pytest.mark.parametrize("kind, key, name, value, rows", [
    ("bid_form", "EMD_PAID", "emd_paid", "Rs. 2,24,000", ["Total quoted price Rs. 2,24,000", "EMD submitted ________"]),
    ("notice", "VALIDITY", "validity_required", "180 days", ["Work to be completed in 180 days"])])
def test_a_value_that_the_second_read_does_not_find_goes_to_a_person(kind, key, name, value, rows):
    found = check({name: REVIEW}, first={kind: {key: value}}, second={kind: {key: "NOT FOUND"}}, printed={kind: rows})
    assert verdict(found) == (None, REVIEW)


def test_a_change_that_only_one_read_sees_goes_to_a_person():
    check({"emd_required": REVIEW}, kinds=FIVE, first={"corrigendum": {"EMD_NEW": "Rs. 25,00,000"}}, second={},
          printed={"corrigendum": ["Turnover Rs. 20,00,000 changed to Rs. 25,00,000"]})


@pytest.mark.parametrize("printed", ["6th July 2026", "July 6, 2026", "6 July 2026"])
def test_a_date_in_words_is_not_replaced_by_the_date_of_the_notice(printed):
    rows = ["Tender No NPPD/ELEC/2026-27/101 Date 01-06-2026", "Last date for submission " + printed]
    found = check({"due_date": REVIEW}, first={"notice": {"DUE": printed}}, second={"notice": {"DUE": "01-06-2026"}},
                  printed={"notice": rows})
    assert found["due_date"].value == "2026-07-06"


def test_an_amount_with_the_word_lakh_is_not_replaced_by_a_fee():
    rows = ["Tender fee Rs. 5,000, processing Rs. 50,000", "EMD Rs. 1.25 Lakh", "Turnover Rs. 20,00,000"]
    found = check({"emd_required": REVIEW}, first={"notice": {"EMD": "Rs. 1.25 Lakh"}},
                  second={"notice": {"EMD": "Rs. 50,000"}}, printed={"notice": rows})
    assert found["emd_required"].value == 125000


def test_words_in_dates_and_amounts_can_support_a_blurred_page():
    rows = ["Tender No NPPD/ELEC/2026-27/101 Date 01-06-2026", "Last date 6th July 2026", "EMD Rs. 1.25 Lakh"]
    check({"due_date": ACCEPT, "emd_required": ACCEPT}, sharp=40, printed={"notice": rows},
          first={"notice": {"DUE": "6th July 2026", "EMD": "Rs. 1.25 Lakh"}})


@pytest.mark.parametrize("first, second, rows", [
    ("Tapti Trading LLP", "Tapti Traders LLP", ["This is to certify that Tapti Trading LLP", "33,00,000"]),
    ("NOT FOUND", "Kaveri Infra LLP", None), ("NOT FOUND", "NOT FOUND", None)])
def test_a_certificate_must_belong_to_the_bidder(first, second, rows):
    found = check({"avg_turnover": REVIEW}, first={"certificate": {"VENDOR": first}}, second={"certificate": {"VENDOR": second}},
                  printed={"certificate": rows} if rows else None)
    assert verdict(found) == (None, REVIEW)


@pytest.mark.parametrize("first, rows", [("Tapti Tradors LLP", ["certify that Tapti Traders LLP", "33,00,000"]), ("NOT FOUND", None)])
def test_a_misread_or_missed_name_on_the_certificate_is_repaired(first, rows):
    check({"vendor": ACCEPT, "avg_turnover": ACCEPT}, first={"certificate": {"VENDOR": first}}, second={},
          printed={"certificate": rows} if rows else None)


# --- lakhs, crores and thousands

def test_a_page_with_two_units():
    rows = ["Net worth (Rs. in Crore) 1.20", "Turnover (Rs. in Lakhs)", "2023-24 10.00", "Average 11.00"]
    check({"avg_turnover": REVIEW}, first=certificate("10.00", "11.00", "12.00", "11.00"), printed={"certificate": rows})
    rows = ["Estimated cost (Rs. in Crore) 1.50", "Minimum average turnover (Rs. in Lakhs) 45.00", "EMD 50,000"]
    found = check({"min_turnover": ACCEPT}, first={"notice": {"TURNOVER": "45.00"}}, printed={"notice": rows})
    assert found["min_turnover"].value == 4500000


@pytest.mark.parametrize("unit", ["(Rs. in Thousands)", "(Rs. in '000)", "(Amount in Rs. '000)"])
def test_a_turnover_in_thousands_does_not_reject_a_bidder(unit):
    found = check({"avg_turnover": REVIEW}, first=certificate("3,00,000", "3,30,000", "3,60,000", "3,30,000"),
                  printed={"certificate": ["Turnover " + unit, "2023-24 3,00,000", "Average 3,30,000"]})
    assert verdict(found) == (None, REVIEW)


@pytest.mark.parametrize("figures, status", [
    (("Rs. 30.00 Lakh", "Rs. 33.00 Lakh", "Rs. 37.00 Lakh", "Rs. 33.33 Lakh"), ACCEPT),
    (("1.25 Crore", "1.40 Crore", "1.30 Crore", "1.32 Crore"), ACCEPT),
    (("Rs. 30.00 Lakh", "Rs. 33.00 Lakh", "Rs. 37.00 Lakh", "Rs. 33.83 Lakh"), REVIEW)])
def test_a_rounded_average_is_no_arithmetic_error(figures, status):
    check({"avg_turnover": status}, first=certificate(*figures))


def test_the_unit_of_the_turnover_is_not_the_unit_of_the_emd():
    rows = ["Minimum average turnover (Rs. in Lakhs) 20.00", "EMD Rs. 50,000"]
    found = check({"min_turnover": ACCEPT, "emd_required": ACCEPT}, first={"notice": {"TURNOVER": "20.00"}}, printed={"notice": rows})
    assert (found["min_turnover"].value, found["emd_required"].value) == (2000000, 50000)
    check({"emd_required": REVIEW}, first={"notice": {"TURNOVER": "20.00", "EMD": "0.50"}},
          printed={"notice": ["(Rs. in Lakhs)", "Minimum average turnover 20.00", "EMD 0.50"]})


# --- the bill of quantities

def test_a_line_with_no_igst_does_not_excuse_a_total_without_gst():
    tax = HALVES + [["IGST", "0%", "0.00"]]
    check(dict.fromkeys(BILL, ACCEPT), first={"boq": {"TAX": tax}})
    check({"grand_total": REVIEW, "form_price": REVIEW}, first={"boq": {"TAX": tax, "TOTAL": "2,00,000"}, "bid_form": NO_TAX})


@pytest.mark.parametrize("tax", [
    [["GST", "12%", "24,000"]] + HALVES,
    [["CGST", "0%", "0"], ["SGST", "0%", "0"], ["IGST", "12%", "24,000"]]])
def test_a_tax_that_is_printed_twice_or_partly_zero(tax):
    check(dict.fromkeys(BILL, ACCEPT), first={"boq": {"TAX": tax}})


def test_gst_and_its_halves_must_agree():
    check({"gst_amount": REVIEW, "grand_total": REVIEW}, first={"boq": {"TAX": [["GST", "18%", "36,000"]] + HALVES}})


@pytest.mark.parametrize("items, status", [
    ([["100", "1,500", "NOT FOUND"], ["100", "2,500", "2,50,000"]], REVIEW),
    ([["100", "1,800", "NOT FOUND"], ["100", "500", "50,000"]], REVIEW),
    ([["100", "1,500", "1,50,000"], ["LS", "NOT FOUND"]], REVIEW),
    ([["100", "1,500", "NOT FOUND"], ["100", "500", "50,000"]], ACCEPT)])
def test_an_item_without_an_amount(items, status):
    check({"subtotal": status, "grand_total": status, "form_price": status}, first={"boq": {"ITEM": items}})


def test_the_rate_in_the_label_of_the_tax_line_is_used():
    wrong = fields("SUBTOTAL | 2,00,000\nGST @ 12% | 36,000\nTOTAL | 2,36,000")
    check({"gst_amount": REVIEW, "grand_total": REVIEW},
          first={"boq": wrong, "bid_form": {"PRICE": "2,36,000", "WORDS": "Rupees Two Lakh Thirty Six Thousand Only"}})
    check(dict.fromkeys(BILL, ACCEPT), first={"boq": fields("SUBTOTAL | 2,00,000\nGST @ 12% | 24,000\nTOTAL | 2,24,000")})
