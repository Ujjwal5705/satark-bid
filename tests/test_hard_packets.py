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
    found = check({"due_date": ACCEPT}, first={"notice": {"DUE": printed}}, second={"notice": {"DUE": "01-06-2026"}},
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


# --- figures changed by hand, and figures that are printed twice

@pytest.mark.parametrize("page, hand, pen, doubted", [
    ("boq", "2,00,000", "YES | 2,00,000 | 1,80,000", ("subtotal", "gst_amount", "grand_total")),
    ("boq", "2,24,000", "YES | 2,24,000 | 2,14,000", BILL),
    ("bid_form", "Rs. 45,000, Rs. 2,24,000", "YES | 2,24,000 | 2,42,000", ("form_price", "emd_paid", "validity_offered")),
    ("bid_form", "Rs. 2,24,000 changed to Rs. 2,42,000", "YES | 2,24,000 | 2,42,000", ("form_price",))])
def test_a_pen_change_reaches_what_depends_on_it(page, hand, pen, doubted):
    _, status, _ = run(scans={page: {"hand": hand, "pen": pen}})
    assert {n for n, s in status.items() if s != ACCEPT} == set(doubted)


@pytest.mark.parametrize("first, second, name, status", [
    ({}, {"DUE_OLD": "06-07-2026"}, "due_date", REVIEW),
    ({"TURNOVER_OLD": None}, {"TURNOVER_OLD": "Rs. 90,00,000"}, "min_turnover", REVIEW),
    ({"EMD_OLD": "Rs. 40.000", "EMD_NEW": "Rs. 45,000"}, None, "emd_required", REVIEW),
    ({"EMD_OLD": "Rs. 50.000", "EMD_NEW": "Rs. 45,000"}, None, "emd_required", ACCEPT),
    (fields("EMD_OLD | 50,000\nEMD_NEW | 45,000\nEMD_NEW | 40,000"), None, "emd_required", REVIEW)])
def test_the_old_value_of_a_corrigendum_must_fit_the_notice(first, second, name, status):
    check({name: status}, kinds=FIVE, first={"corrigendum": first}, second=None if second is None else {"corrigendum": second})


SUMMARY = {"TENDER_NO": GOOD["boq"]["TENDER_NO"], "SUBTOTAL": "2,00,000", "TOTAL": "2,24,000"}


@pytest.mark.parametrize("bill_tax, summary_tax, status", [
    (GOOD["boq"]["TAX"], [["GST", "18%", "36,000"]], REVIEW), (HALVES, HALVES, ACCEPT), (GOOD["boq"]["TAX"], GOOD["boq"]["TAX"], ACCEPT)])
def test_a_summary_page_repeats_the_bill(bill_tax, summary_tax, status):
    pages = {2: {**GOOD["boq"], "TAX": bill_tax}, 3: {**SUMMARY, "TAX": summary_tax}}
    check({"gst_amount": status, "grand_total": ACCEPT}, kinds=("notice", "bid_form", "boq", "boq", "certificate"), by_page=pages)


def test_a_second_page_with_other_figures_is_not_ignored():
    years = {"VENDOR": "Tapti Traders LLP", "YEAR1": "Rs. 3,00,000", "YEAR2": "Rs. 3,30,000", "YEAR3": "Rs. 3,60,000"}
    check({"avg_turnover": REVIEW}, kinds=("notice", "bid_form", "boq", "certificate", "certificate"),
          by_page={3: GOOD["certificate"], 4: years})
    words = {"TENDER_NO": GOOD["boq"]["TENDER_NO"], "WORDS": "Rupees Two Lakh Forty Two Thousand Only"}
    check({"form_price": REVIEW}, kinds=("notice", "bid_form", "bid_form", "boq", "certificate"),
          by_page={1: GOOD["bid_form"], 2: words})


@pytest.mark.parametrize("kind, name, text, status", [
    ("bid_form", "form_price", "PRICE | Rs. 2,24,000\nPRICE | Rs. 2,42,000", REVIEW),
    ("notice", "due_date", "DUE | 06-07-2026\nDUE | 13-07-2026", REVIEW),
    ("notice", "due_date", "DUE | 06-07-2026\nDUE | 06-07-2026", ACCEPT)])
def test_two_lines_for_one_item(kind, name, text, status):
    check({name: status}, first={kind: fields(text)})


@pytest.mark.parametrize("figures, need", [
    (("1.05 Crore", "1.10 Crore", "1.12 Crore", "2 Crore"), "Rs. 20,00,000"),
    (("Rs. 18.10 Lakh", "Rs. 19.00 Lakh", "Rs. 20.05 Lakh", "Rs. 20 Lakh"), "Rs. 20,00,000"),
    (("1.20 Crore", "1.21 Crore", "1.22 Crore", "1.3 Crore"), "Rs. 1.25 Crore"),
    (("1.60 Crore", "1.60 Crore", "1.60 Crore", "2 Crore"), "Rs. 1.70 Crore"),
    (("1.31 Crore", "1.31 Crore", "1.32 Crore", "1.32 Crore"), "Rs. 1.32 Crore")])
def test_an_average_that_is_more_than_rounded_goes_to_a_person(figures, need):
    found = check({"avg_turnover": REVIEW}, first={**certificate(*figures), "notice": {"TURNOVER": need}})
    assert verdict(found) == (None, REVIEW)


@pytest.mark.parametrize("figure, rows", [
    ("5", ["Eligibility (Rs. in Crore)", "Minimum average turnover 5", "Similar works of value (Rs. in Lakhs) 80 in last 5 years"]),
    ("5", ["Eligibility (Rs. in Crore)", "UNCLEAR", "Similar works of value (Rs. in Lakhs) 80 in last 5 years"]),
    ("50", ["Eligibility (Rs. in Lakhs)", "Minimum average turnover 50", "Machinery owned (Rs. in Crore) 50"])])
def test_another_row_with_the_same_digits_does_not_choose_the_unit(figure, rows):
    found = check({"min_turnover": REVIEW}, printed={"notice": rows + ["EMD Rs. 50,000"]},
                  first={"notice": {"TURNOVER": figure}, **certificate("1.00 Crore", "1.10 Crore", "1.20 Crore", "1.10 Crore")})
    assert verdict(found) == (None, REVIEW)


@pytest.mark.parametrize("unit", ["(Rs. in Thousands)", "(Rs. in '000)"])
@pytest.mark.parametrize("emd, status", [("1,250", REVIEW), ("Rs. 1,250", REVIEW), ("Rs. 0.50 Lakh", ACCEPT)])
def test_the_emd_of_a_notice_in_thousands(unit, emd, status):
    rows = ["All amounts " + unit, "Minimum average turnover 90,000", "EMD " + emd]
    found = check({"min_turnover": ACCEPT, "emd_required": status}, printed={"notice": rows},
                  first={"notice": {"TURNOVER": "90,000", "EMD": emd}, **certificate("9.00 Crore", "9.50 Crore", "10.00 Crore", "9.50 Crore")})
    assert verdict(found)[0] == ("YES" if status == ACCEPT else None)


@pytest.mark.parametrize("due, issued, rows, status", [
    ("6TH JULY 2026", "JUNE 1, 2026", ["DATED: JUNE 1, 2026", "LAST DATE: 6TH JULY 2026"], ACCEPT),
    ("6th July 2026", "1st June 2026", ["Dated 1st June 2026", "Last date 6 th July 2026"], ACCEPT),
    ("6th July 2026", "1st June 2026", ["Dated 1st June 2026, last date 6th of July 2026"], REVIEW),
    ("6th July 2026", "1st June 2026", ["Dated 1st June 2026, last date 6thJuly 2026"], REVIEW)])
def test_the_date_of_issue_does_not_win_because_the_due_date_is_printed_oddly(due, issued, rows, status):
    for one, two in ((due, issued), (issued, due)):
        found = check({"due_date": status}, first={"notice": {"DUE": one}}, second={"notice": {"DUE": two}}, printed={"notice": rows})
        assert status == REVIEW or found["due_date"].value == "2026-07-06"


def test_a_month_without_a_day_does_not_stop_the_close_up():
    rows = ["Work starts in August 2026", "Bidders may ask 2 days before", "Last date 6TH JULY 2026"]
    check({"due_date": ACCEPT}, first={"notice": {"DUE": "6TH JULY 2026"}}, second={"notice": {"DUE": "8TH JULY 2026"}}, printed={"notice": rows})


LAKHS = certificate("Rs. 30.00 Lakh", "Rs. 33.00 Lakh", "Rs. 36.00 Lakh", "Rs. 33.00 Lakh")
COST = "Estimated cost (Rs. in Lakhs) 45.00\n"


@pytest.mark.parametrize("first, text, kinds", [
    (LAKHS, {"certificate": "Annual turnover (Rs. in Lakhs)\n2023-24 Rs. 30.00 Lakh"}, FIVE[:1] + FIVE[2:]),
    ({}, {"notice": COST + "Minimum average turnover Rs. 20,00,000"}, FIVE[:1] + FIVE[2:]),
    ({"notice": {"TURNOVER": "Rs. 20 Lakh"}}, {"notice": COST + "Minimum average turnover Rs. 20 Lakh"}, FIVE[:1] + FIVE[2:]),
    ({}, {"corrigendum": COST + "Turnover Rs. 25,00,000"}, FIVE)])
def test_a_note_in_lakhs_does_not_touch_a_figure_that_is_clear(first, text, kinds):
    found = check({"min_turnover": ACCEPT, "avg_turnover": ACCEPT}, first=first, text=text, kinds=kinds)
    assert verdict(found) == ("YES", ACCEPT)


def test_a_turnover_with_its_own_unit_can_reject_a_bidder():
    found = check({"avg_turnover": ACCEPT}, first=certificate("Rs. 10.00 Lakh", "Rs. 11.00 Lakh", "Rs. 12.00 Lakh", "Rs. 11.00 Lakh"),
                  printed={"certificate": ["Turnover (Rs. in Lakhs)", "Average Rs. 11.00 Lakh"]})
    assert verdict(found) == ("NO", ACCEPT)


def test_a_note_in_thousands_counts_behind_a_note_in_lakhs():
    check({"avg_turnover": REVIEW}, first=certificate("3,00,000", "3,30,000", "3,60,000", "3,30,000"),
          text={"certificate": "Paid up capital (Rs. in Lakhs) 5.00\nTurnover (Rs. in Thousands)"})


@pytest.mark.parametrize("missed, full", [
    (["1", "LS", "NOT FOUND"], ["1", "LS", "50,000"]), (["100", "NOT FOUND", "NOT FOUND"], ["100", "500", "50,000"])])
def test_an_amount_that_only_the_second_read_finds(missed, full):
    pipe = GOOD["boq"]["ITEM"][0]
    kw = {"first": {"boq": {"ITEM": [pipe, missed]}}, "second": {"boq": {"ITEM": [pipe, full]}}}
    rows = ["100 1,500 1,50,000", " ".join(full), "Total 2,00,000", "GST 12% 24,000", "Grand total 2,24,000"]
    check(dict.fromkeys(BILL, ACCEPT), printed={"boq": rows}, **kw)
    check({"subtotal": REVIEW, "grand_total": REVIEW}, printed={"boq": [rows[0], "1 LS", *rows[2:]]}, **kw)


@pytest.mark.parametrize("row", [
    ["1", "450", "Rate only"], ["10", "450", "NIL"], ["10", "450", "-"], ["1", "LS", "Included"], ["1", "LS", "Included in item 2"],
    ["1", "Supply of cables"]])
def test_a_row_without_an_amount_by_design(row):
    items = GOOD["boq"]["ITEM"]
    check(dict.fromkeys(BILL, ACCEPT), first={"boq": {"ITEM": items + [row]}})
    # the other rows still have to add up
    check({"subtotal": REVIEW, "grand_total": REVIEW}, first={"boq": {"ITEM": items[:1] + [row]}})


@pytest.mark.parametrize("kind, key, name, text, status", [
    ("bid_form", "EMD_PAID", "emd_paid", "Rs. 50,000 vide DD No. 412233", ACCEPT),
    ("bid_form", "EMD_PAID", "emd_paid", "DD No. 412233 for Rs. 50,000", ACCEPT),
    ("bid_form", "EMD_PAID", "emd_paid", "Rs. 5,000 of Rs. 50,000", REVIEW),
    ("bid_form", "VALIDITY", "validity_offered", "90 calendar days", ACCEPT),
    ("bid_form", "VALIDITY", "validity_offered", "120 calendar days", ACCEPT),  # the row prints 90
    ("notice", "DUE", "due_date", "06-07-2026 3 PM", ACCEPT),
    ("notice", "DUE", "due_date", "up to 3:00 PM on 06-07-2026", ACCEPT),
    ("notice", "DUE", "due_date", "from 01-06-2026 to 06-07-2026", REVIEW)])
def test_a_second_read_that_adds_words(kind, key, name, text, status):
    rows = {"notice": ["Last date 06-07-2026 3 PM"], "bid_form": ["EMD Rs. 50,000 vide DD No. 412233", "Validity 90 calendar days"]}
    found = check({name: status}, second={kind: {key: text}}, printed=rows)
    assert found[name].value == {"emd_paid": 50000, "validity_offered": 90, "due_date": "2026-07-06"}[name]


def test_another_page_can_prove_what_the_second_read_missed():
    blank = {"VENDOR": "NOT FOUND", "PRICE": "NOT FOUND", "WORDS": "NOT FOUND"}
    check({"vendor": ACCEPT, "form_price": ACCEPT}, first={"bid_form": {"WORDS": "NOT FOUND"}}, second={"bid_form": blank})
    check({"vendor": REVIEW, "form_price": REVIEW}, kinds=("notice", "bid_form"),
          first={"bid_form": {"WORDS": "NOT FOUND"}}, second={"bid_form": blank})


WORDS = "Rupees Two Lakh Twenty Four Thousand Only"


@pytest.mark.parametrize("kind, name, one, two, other", [
    ("notice", "due_date", "DUE | 06-07-2026", "DUE | 3:00 PM", "DUE | 13-07-2026 up to 3 PM"),
    ("boq", "grand_total", "TOTAL | 2,24,000", "TOTAL in words | " + WORDS, "TOTAL in words | Rupees Two Lakh Forty Two Thousand Only"),
    ("bid_form", "form_price", "PRICE | 2,24,000", "PRICE | " + WORDS, "PRICE | Rs. 2,42,000 all inclusive"),
    ("bid_form", "validity_offered", "VALIDITY | 90 days", "VALIDITY | from the date of opening", "VALIDITY | 60 calendar days"),
    ("bid_form", "vendor", "VENDOR | Tapti Traders LLP", "VENDOR | Plot 4, MIDC, Nagpur", "VENDOR | Kaveri Infra LLP"),
    ("corrigendum", "due_date", "DUE_OLD | 06-07-2026\nDUE_NEW | 13-07-2026", "DUE_NEW | 3:00 PM", "DUE_NEW | 20-07-2026")])
def test_a_second_line_counts_only_if_it_names_another_value(kind, name, one, two, other):
    kinds = FIVE if kind == "corrigendum" else FIVE[:1] + FIVE[2:]
    check({name: ACCEPT}, kinds=kinds, first={kind: fields(one + "\n" + two)})
    check({name: REVIEW}, kinds=kinds, first={kind: fields(one + "\n" + other)})


@pytest.mark.parametrize("year, status", [("Rs. 30.00 Lakh (audited)", ACCEPT), ("2021-22", ACCEPT), ("Rs. 3.00 Lakh (audited)", REVIEW)])
def test_a_yearly_figure_on_a_second_page(year, status):
    check({"avg_turnover": status}, kinds=("notice", "bid_form", "boq", "certificate", "certificate"),
          by_page={3: GOOD["certificate"], 4: {"VENDOR": "Tapti Traders LLP", "YEAR1": year}})


@pytest.mark.parametrize("tax", [[], [["GST", "NOT FOUND", "NOT FOUND"]]])
def test_the_tax_may_stand_on_the_page_after_the_total(tax):
    pages = {2: {**GOOD["boq"], "TAX": tax}, 3: {"TENDER_NO": GOOD["boq"]["TENDER_NO"], "TAX": HALVES}}
    found = check(dict.fromkeys(BILL, ACCEPT), kinds=("notice", "bid_form", "boq", "boq", "certificate"), by_page=pages)
    assert found["gst_amount"].value == 24000


@pytest.mark.parametrize("first, rows, status", [
    ("Tapti Traders", ["This is to certify that M/s Tapti Traders LLP"], ACCEPT),
    ("Tapti Traders", ["This is to certify that M/s Tapti Traders", "LLP, Nagpur had"], ACCEPT),
    ("Tapti Tradors LLP", ["certify that the turnover of M/s Tapti", "Traders LLP, Nagpur is"], ACCEPT),
    ("Tapti Tradors LLP", ["certify that Tapti Traders LLP", "UNCLEAR"], ACCEPT),
    ("Tapti Traders", ["To Tapti Traders LLP", "certify that M/s Tapti Traders, Pune"], REVIEW),
    ("Tapti Trading LLP", ["certify that the turnover of M/s Tapti", "Trading LLP, Nagpur is", "Copy to Tapti Traders LLP"], REVIEW),
    ("Tapti Trading LLP", ["To Tapti Traders LLP", "UNCLEAR"], REVIEW)])
def test_a_slip_in_the_name_on_the_certificate(first, rows, status):
    check({"vendor": status, "avg_turnover": status}, first={"certificate": {"VENDOR": first}}, second={},
          printed={"certificate": rows + ["33,00,000"]})


@pytest.mark.parametrize("item, total, status", [
    ("100 | 500 | 50,000", "2,24,000", ACCEPT), ("1 | LS | NOT FOUND", "2,24,000", REVIEW), ("100 | 500 | 50,000", "2,42,000", REVIEW)])
def test_a_long_bill_whose_first_page_was_cut(item, total, status):
    first = parse_lines(f"ITEM | 100 | 1,500 | 1,50,000\nITEM | {item}\nITEM | 100 | 5", truncated=True)
    last = parse_lines(f"SUBTOTAL | 2,00,000\nGST | 12% | 24,000\nTOTAL | {total}")
    check({"grand_total": status, "form_price": status}, kinds=("notice", "bid_form", "boq", "boq", "certificate"), by_page={2: first, 3: last})


def test_cr_behind_a_full_figure_is_credit():
    check({"emd_paid": ACCEPT}, second={"bid_form": {"EMD_PAID": "Rs. 5,000"}}, printed={"bid_form": ["EMD Rs. 50,000 Cr. to A/c"]})
    check({"emd_paid": REVIEW}, second={"bid_form": {"EMD_PAID": "Rs. 5,000"}}, printed={"bid_form": ["Net worth Rs. 5.00 Cr."]})


# --- patterns that a simulation with random misreads found

FORM = ["Total quoted price Rs. 2,24,000", "EMD submitted Rs. 50,000"]


@pytest.mark.parametrize("first, second", [("Rs. 5,000", "Rs. 2,24,000"), ("Rs. 2,24,000", "Rs. 5,000"), ("Rs. 2,24,000", "Rs. 2,24,000")])
def test_the_figure_of_the_next_row_is_no_answer(first, second):
    found = check({"emd_paid": REVIEW, "form_price": ACCEPT}, first={"bid_form": {"EMD_PAID": first}},
                  second={"bid_form": {"EMD_PAID": second}}, printed={"bid_form": FORM})
    assert verdict(found) == (None, REVIEW)


def test_a_slip_in_one_read_is_still_settled_by_the_row():
    found = check({"emd_paid": ACCEPT, "form_price": ACCEPT}, first={"bid_form": {"EMD_PAID": "Rs. 5,000"}},
                  second={}, printed={"bid_form": FORM})
    assert found["emd_paid"].value == 50000


def test_a_figure_that_is_off_by_one_rupee_does_not_add_up():
    check({"avg_turnover": REVIEW}, first=certificate("Rs. 30,00,000", "Rs. 33,00,000", "Rs. 36,00,000", "Rs. 33,00,001"))
    check({"avg_turnover": ACCEPT}, first=certificate("Rs. 30,00,000", "Rs. 33,00,000", "Rs. 36,00,001", "Rs. 33,00,000"))
    check({"grand_total": REVIEW}, first={"boq": {"TOTAL": "2,24,001"}})


def test_validity_in_calendar_days():
    found = check({"validity_required": ACCEPT}, first={"notice": {"VALIDITY": "90 calendar days"}})
    assert found["validity_required"].value == 90


@pytest.mark.parametrize("unit_row, status", [("Turnover (Rs. in Lakhs)", ACCEPT), ("UNCLEAR", REVIEW)])
def test_an_unreadable_unit_is_not_taken_from_another_row(unit_row, status):
    rows = ["(Rs. in Lakhs)", unit_row, "Average 33.00"]
    check({"avg_turnover": status}, first=certificate("30.00", "33.00", "36.00", "33.00"), printed={"certificate": rows})


def test_a_validity_of_a_few_days_is_a_lost_digit():
    check({"validity_required": REVIEW}, first={"notice": {"VALIDITY": "9 days"}})


# --- patterns from the last review before the freeze

@pytest.mark.parametrize("head", ["NIT No. 101", "Dated 01-06-2026"])
def test_a_last_date_next_to_the_tender_number_is_not_replaced(head):
    rows = [head + " Last date for bids 06-07-2026", "Opening of bids 08-07-2026"]
    for one, two in (("06-07-2026", "08-07-2026"), ("08-07-2026", "06-07-2026")):
        check({"due_date": REVIEW}, first={"notice": {"DUE": one}}, second={"notice": {"DUE": two}}, printed={"notice": rows})


@pytest.mark.parametrize("kind, key, name, short, full", [
    ("notice", "EMD", "emd_required", "Rs. 25,00,000", "2% of Rs. 25,00,000"),
    ("bid_form", "EMD_PAID", "emd_paid", "Rs. 50,000", "Exempted (MSE), EMD of Rs. 50,000 not paid")])
def test_words_that_change_an_amount_go_to_a_person(kind, key, name, short, full):
    found = check({name: REVIEW}, first={kind: {key: short}}, second={kind: {key: full}}, printed={kind: [full]})
    assert verdict(found) == (None, REVIEW)


def test_a_very_large_turnover_in_lakhs_does_not_reject_the_bidder():
    rows = ["Turnover (Rs. in Lakhs)", "2023-24 1,20,000.00", "Average 1,25,000.00"]
    figures = certificate("1,20,000.00", "1,25,000.00", "1,30,000.00", "1,25,000.00")
    for text in (None, {"certificate": "\n".join(rows)}):
        found = check({"avg_turnover": REVIEW}, first=figures, printed={"certificate": rows}, text=text)
        assert verdict(found) == (None, REVIEW)


@pytest.mark.parametrize("kinds", [FIVE, FIVE[:1] + FIVE[2:]])
def test_the_turnover_is_no_emd_even_when_a_corrigendum_changes_it(kinds):
    found = check({"emd_required": REVIEW}, kinds=kinds, first={"notice": {"EMD": "Rs. 20,00,000"}},
                  printed={"notice": ["Minimum average turnover Rs. 20,00,000", "EMD Rs. 50,000"]})
    assert verdict(found) == (None, REVIEW)


def test_a_unit_we_cannot_read_is_not_taken_from_the_net_worth():
    rows = ["Net worth (Rs. in Crore) 1.20", "Turnover (Rs. Lakhs)", "Average 33.00"]
    check({"avg_turnover": REVIEW}, first=certificate("30.00", "33.00", "36.00", "33.00"), printed={"certificate": rows})


@pytest.mark.parametrize("cgst, status", [("5,001", ACCEPT), ("5,003", REVIEW)])
def test_two_halves_of_gst_are_rounded_on_their_own(cgst, status):
    bill = {"ITEM": [["20", "10,001", "2,00,020"]], "SUBTOTAL": "2,00,020", "TOTAL": "2,10,022",
            "TAX": [["CGST", "2.5%", cgst], ["SGST", "2.5%", "5,001"]]}
    form = {"PRICE": "Rs. 2,10,022", "WORDS": "Rupees Two Lakh Ten Thousand Twenty Two Only"}
    check({"gst_amount": status, "grand_total": status}, first={"boq": bill, "bid_form": form})
