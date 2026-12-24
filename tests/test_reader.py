from types import SimpleNamespace

import pytest

from satark.reader import CUT, Reader, parse_lines, unread


def test_echoed_prompt_words_are_understood():
    got = parse_lines("Line DUE | 14-08-2026\nAVERAGE average turnover as printed | Rs. 34,57,000\n"
                      "YEAR1 turnover of first year | Rs. 35,64,000\n**VENDOR** | Tapti Engineering LLP\nEMD: Rs. 500")
    assert got["DUE"] == "14-08-2026" and got["AVERAGE"] == "Rs. 34,57,000"
    assert got["YEAR1"] == "Rs. 35,64,000" and got["VENDOR"] == "Tapti Engineering LLP" and got["EMD"] == "Rs. 500"


def test_printed_labels_are_not_mistaken_for_our_names():
    assert "TOTAL" not in parse_lines("Total before tax | 71,15,100")
    assert parse_lines("TOTAL | 79,68,912\nTOTAL | 5")["TOTAL"] == "79,68,912"


def test_bill_rows_and_taxes_keep_their_columns():
    got = parse_lines("ITEM | qty | rate | amount\nITEM | 320 | 9,865 | 31,56,800\nITEM | 5 | 2 | 10\n"
                      "CGST | 6% | 100\nSGST | 6% | 100\nnoise")
    assert len(got["ITEM"]) == 2 and got["TAX"] == [["CGST", "6%", "100"], ["SGST", "6%", "100"]]


def test_a_cut_reply_loses_its_last_line():
    got = parse_lines("SUBTOTAL | 71,15,100\nTOTAL | 79,68", truncated=True)
    assert got["SUBTOTAL"] and "TOTAL" not in got and got["CUT"]


def test_rows_that_start_with_the_item_name():
    got = parse_lines("ITEM | qty | rate | amount\nRoad restoration | 220 | 1,050 | 2,31,000\n"
                      "Notice board 4x6 ft | 180 | 2,515 | 4,52,700\nTotal | 2 | 3 | 4")
    assert got["ITEM"] == [["220", "1,050", "2,31,000"], ["180", "2,515", "4,52,700"]]


def replies(text, truncated=False):
    ask = lambda *a: SimpleNamespace(text=text, truncated=truncated)
    page = SimpleNamespace(zoom=None, rows=lambda: [(0, 0, 9, 9)], row_shot=lambda box: None)
    return Reader(SimpleNamespace(ask=ask)), page


@pytest.mark.parametrize("text, changed", [
    ("NO", False), ("No.", False), ("**NO**", False), ("NO | NO | NO", False),
    ("No, none of the printed figures has been crossed out.", False), ("NO | 50,000 | 45,000", True),
    ("No, but one is struck out", True), ("YES | Rs. 5,000 | 6,000", True),
    ("", True), ("Not readable", True), ("The figure 5,000 is crossed out", True)])
def test_only_a_clear_no_means_no_pen_change(text, changed):
    reader, page = replies(text)
    assert bool(reader.pen(page)) is changed


def test_a_cut_or_tagged_row_counts_as_unread():
    for text, cut in (("Rs. 50,0", True), ("<illegible_partial>Rs. 50,000</illegible_partial>", False)):
        reader, page = replies(text, cut)
        assert reader.rows(page) == [((0, 0, 9, 9), "UNCLEAR")]


def test_rows_past_the_limit_count_as_unread():
    reader, page = replies("Rs. 50,000")
    page.rows = lambda: [(0, n, 9, n + 1) for n in range(30)]
    texts = [text for _, text in reader.rows(page, most=24)]
    assert "UNCLEAR" not in [text for _, text in reader.rows(page)]
    assert len(texts) == 30 and texts[23] == "Rs. 50,000" and set(texts[24:]) == {"UNCLEAR"}


@pytest.mark.parametrize("text, lost", [
    ("", True), ("UNCLEAR", True), ("<unclear>", True), ("[Illegible]", True), ("The text is not legible", True),
    ("I cannot read this text.", True), ("EMD submitted: Rs. UNCLEAR", True), ("Nil", False), ("Earnest money deposit submitted along with bid Rs. [illegible]", True),
    ("EMD submitted by the bidder Rs. ?0,000", True), ("The text in this image is too blurry to make out.", True),
    ("Is the bidder registered under GST? Yes", False), ("Rs. 50,000", False),
    ("Note: illegible or unsigned forms will be rejected.", False)])
def test_what_counts_as_an_unread_row(text, lost):
    assert unread(text) is lost


@pytest.mark.parametrize("text, answer", [
    ("NONE", False), ("NO.", False), ("", None), ("NOTE: Minimum turnover is revised to Rs. 40,00,000",) * 2,
    ("Now the last date for bids is 20-07-2026",) * 2, ("None of the terms change except the EMD",) * 2])
def test_only_a_bare_no_means_the_page_changes_nothing(text, answer):
    reader, page = replies(text)
    page.image = None
    assert reader.changes(page) == answer and (answer is not False or reader.changes(page) is False)


def test_a_cut_pen_reply_says_so():
    reader, page = replies("YES | Rs. 50,000 | Rs. 45,000", truncated=True)
    assert reader.pen(page).endswith(CUT)
