import pytest

from satark.money import words_to_amount
from satark.schema import is_missing, near_code, normalise, same


@pytest.mark.parametrize("raw, kind, value", [
    ("Rs. 20,00,000 per annum", "money", 2000000),
    ("Rs. 50,000 (Rupees Fifty Thousand Only)", "money", 50000),
    ("Rs. 50,000 (Rupees Fifteen Thousand Only)", "money", None),
    ("97,500 AK", "money", None),
    ("90 days from the date of opening", "days", 90),
    ("90 (Ninety) days", "days", 90),
    ("90 (Sixty) days", "days", None),
    ("105 days AK", "days", None),
    ("06-07-2026 up to 3:00 PM", "date", "2026-07-06"),
    ("6th July 2026, 15:00 hrs", "date", "2026-07-06"),
    ("06.07.2026", "date", "2026-07-06"),
    ("Tender No: ABC / 12", "code", "ABC/12"),
])
def test_values(raw, kind, value):
    assert normalise(raw, kind) == value


def test_refusals_are_absent_but_names_are_not():
    for t in ("NOT FOUND", "Not visible on this page", "None.", "", "-", "The value is not mentioned"):
        assert is_missing(t)
    assert not is_missing("Nilgiri Traders") and not is_missing("Rs. 5,000")


def test_names():
    assert same("M/s Tapti Traders Pvt. Ltd.", "Tapti Traders Private Limited")
    assert same("Rao & Sons", "Rao and Sons")
    assert not same("ताप्ती ट्रेडर्स", "कावेरी ट्रेडर्स") and same("ताप्ती ट्रेडर्स", "ताप्ती  ट्रेडर्स")
    assert not same("...", "---")


def test_tender_numbers_may_lose_a_letter_but_never_a_digit():
    assert near_code("JVN/CIVIL/2026-27/124", "JVNL/CIVIL/2026-27/124")
    assert not near_code("JVNL/CIVIL/2026-27/125", "JVNL/CIVIL/2026-27/124")
    assert not near_code("JVNL/STORE/2026-27/124", "JVNL/CIVIL/2026-27/124")


def test_paise_in_words():
    assert float(words_to_amount("Rupees Five Hundred and Fifty Paise Only")) == 500.5
    assert float(words_to_amount("Rupees Five Hundred and Paise Fifty Only")) == 500.5
    assert words_to_amount("Five Hundred Twenty Five Paise") is None


def test_tender_numbers_in_any_script():
    from satark.schema import near_code, same_code
    ours = "नपा/भंडार/2026-27/101"
    assert same_code(ours, "नपा/भंडार/२०२६-२७/१०१")
    assert not near_code(ours, "नपा/भंडार/2026-27/102")
    assert not near_code(ours, "जलनिगम/भंडार/2026-27/101")
    assert not same_code("///", "---")


def test_a_lost_slash_is_a_slip_but_a_moved_one_is_another_tender():
    from satark.schema import near_code, same_code
    assert same_code("NPPD/STORE/2026-27/203", "NPPD/STORE/2026-27203")
    assert not near_code("PWD/1/12/2026-27", "PWD/11/2/2026-27")
