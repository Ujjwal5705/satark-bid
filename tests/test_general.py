import pytest
from PIL import Image

from evals import public
from satark.client import ModelError, Reply
from satark.engine import ABSTAIN, ACCEPT, BLUR_LIMIT, REVIEW, THRESHOLD, WEIGHTS
from satark.general import MOST_ROWS, READ, General, amount, amounts_in, no_answer, parse_numbered
from satark.pdf import Page, Shot

FIELDS = [("Total", "amount"), ("Name:", "text"), ("Tax", "amount")]


class FakeReader:
    """Answers per item. The second reply is numbered in the reversed order."""

    def __init__(self, first, second=None, printed=()):
        self.replies = [first, (first if second is None else second)[::-1]]
        self.printed, self.prompts, self.images, self.closeups = printed, [], [], 0
        self.client = self

    def ask(self, prompt, images=(), max_tokens=512):
        values = self.replies[len(self.prompts)]
        self.prompts.append(prompt)
        self.images.append(images[0].key)
        return Reply("\n".join(f"{n} | {v}" for n, v in enumerate(values, 1)), 0, True)

    def rows(self, page, most):
        self.closeups += 1
        return [((0, n, 10, n + 1), t) for n, t in enumerate(self.printed)]


def run(first, second=None, printed=(), sharp=200, check=None, boxes=None, fields=FIELDS):
    blank = Image.new("RGB", (10, 10), "white")
    page = Page(0, Shot(blank, "normal"), Shot(blank, "zoom"), sharpness=sharp)
    page.rows = lambda: boxes or [(0, n, 10, n + 1) for n in range(len(printed))]
    reader = FakeReader(first, second, printed)
    found = General(reader).run(page, fields, check)
    return found, [f.decide()[0] for f in found], reader


GOOD = ["45,500", "Budi Santoso", "4.136"]


def test_two_equal_reads_are_accepted_without_a_close_up():
    found, status, reader = run(GOOD)
    assert status == [ACCEPT] * 3
    assert [f.value for f in found] == [45500, "Budi Santoso", 4136]
    assert reader.closeups == 0 and reader.images == ["normal", "zoom"]
    assert found[0].score == WEIGHTS["read"] + WEIGHTS["second look"] >= THRESHOLD


def test_second_look_reverses_the_list_and_uses_other_words():
    _, _, reader = run(GOOD)
    one, two = reader.prompts
    assert "1. Total\n2. Name:\n3. Tax" in one and "1. Tax\n2. Name:\n3. Total" in two
    assert "NOT FOUND" in one and "NOT FOUND" in two
    assert one.splitlines()[0] != two.splitlines()[0]


def test_absent_twice_abstains_and_absent_once_goes_to_a_person():
    found, status, _ = run(["NOT FOUND", "Budi", "____"], ["NOT FOUND", "NOT FOUND", "NOT FOUND"],
                           printed=["Budi 45,500"])
    assert status == [ABSTAIN, REVIEW, ABSTAIN]
    assert found[1].value == "Budi"
    found, status, _ = run(["NOT FOUND"] * 3, GOOD, printed=GOOD)
    assert status == [REVIEW] * 3 and found[0].value == 45500


@pytest.mark.parametrize("printed, status, value", [
    (["TOTAL 45,500"], ACCEPT, 45500),
    (["TOTAL 46,500"], ACCEPT, 46500),
    (["TOTAL 45,500", "CASH 46,500"], REVIEW, 45500),
    (["TOTAL 145,500"], REVIEW, 45500),
    ([], REVIEW, 45500),
])
def test_close_up_settles_only_when_one_value_is_seen(printed, status, value):
    found, got, reader = run(GOOD, ["46,500"] + GOOD[1:], printed)
    assert (got[0], found[0].value) == (status, value)
    assert got[1:] == [ACCEPT, ACCEPT] and reader.closeups == 1


def test_close_up_does_not_judge_what_it_cannot_see_well():
    # '0' could come from any row, so finding only the other value proves nothing
    assert run(["0"] + GOOD[1:], ["50,000"] + GOOD[1:], ["CASH 50,000"])[1][0] == REVIEW
    # the longer value may wrap over two rows
    assert run([GOOD[0], "Jalan Merdeka 10 Bandung", GOOD[2]], [GOOD[0], "Jalan Merdeka 10", GOOD[2]],
               ["Jalan Merdeka 10", "Bandung"])[1][1] == REVIEW
    # rows beyond the limit are never read, and a huge strip is not a close-up
    other = ["46,500"] + GOOD[1:]
    many = [(0, 0, 10, 1)] * (MOST_ROWS + 1)
    assert run(GOOD, other, ["TOTAL 46,500"], boxes=many)[1][0] == REVIEW
    assert run(GOOD, other, ["TOTAL 46,500"], boxes=[(0, 0, 10, 1), (0, 1, 10, 9)])[1][0] == REVIEW


def test_a_blurred_page_needs_the_close_up():
    printed = ["TOTAL 45,500", "Budi Santoso"]
    found, status, reader = run(GOOD, printed=printed, sharp=BLUR_LIMIT - 1)
    assert status == [ACCEPT, ACCEPT, REVIEW]
    assert found[0].box == (0, 0, 10, 1) and reader.closeups == 1
    # a value settled on a blurred page has too little behind it
    assert run(GOOD, ["46,500"] + GOOD[1:], printed, sharp=BLUR_LIMIT - 1)[1][0] == REVIEW


def test_unreadable_figures_go_to_a_person():
    found, status, _ = run(["45,5O0"] + GOOD[1:], GOOD)
    assert status[0] == REVIEW and "45,5O0" in found[0].problems[0]


def test_the_caller_can_check_the_arithmetic():
    def fine(found):
        found[0].support("arithmetic")

    def wrong(found):
        found[2].doubt("does not add up")

    # arithmetic spares the close-up on a blurred page
    assert run(GOOD, sharp=0, check=fine)[1] == [ACCEPT, REVIEW, REVIEW]
    assert run(GOOD, check=wrong)[1] == [ACCEPT, ACCEPT, REVIEW]


def test_errors_and_bad_calls_are_not_hidden():
    class Dead(FakeReader):
        def ask(self, *args):
            raise ModelError("no reply")

    page = Page(0, *[Shot(Image.new("RGB", (4, 4)), "x")] * 2)
    with pytest.raises(ModelError):
        General(Dead(GOOD)).run(page, FIELDS)
    with pytest.raises(ValueError):
        General(Dead(GOOD)).run(page, [("Date", "date")])
    assert General(Dead(GOOD)).run(page, []) == []


LABELS = [("Total", "amount"), ("NAME:", "text"), ("Zip | Code", "text"), ("4.5 mm {x}", "text")]


def texts(reply, **options):
    return [text for text, _ in parse_numbered(reply, LABELS, **options)]


def test_numbered_replies():
    got = texts("Here it is\n**1** | Total | 45,500\n2 | NAME: Budi\nSantoso\n| 3 | 40111 |\n\nThanks")
    assert got == ["45,500", "Budi Santoso", "40111", None]
    assert texts("1. 45,500\n2: Budi")[:2] == ["45,500", "Budi"]
    assert texts("1. Total | 45,500\n4. 4.5 mm {x} | yes\n9 | no") == ["45,500", None, None, "yes"]
    # a repeated label is no value and a cut line is dropped
    assert texts("2 | NAME:")[1] == "" and texts("2 | NAME:\nBudi")[1] == "Budi"
    assert texts("1 | 45,500\n2 | Bu", truncated=True)[:2] == ["45,500", None]
    assert READ.format(items="1. 4.5 mm {x}").count("{x}") == 1


def test_a_label_before_a_value_is_dropped():
    assert texts("1 | Total 45,500\n2 | name: Budi")[:2] == ["45,500", "Budi"]
    # in a text the same word may be part of the value
    assert parse_numbered("1 | Company Seven", [("Company", "text")]) == [("Company Seven", False)]


@pytest.mark.parametrize("reply, text, torn", [
    ("1 | 2 | 500", "2 / 500", True),
    ("1 | 45\n500", "45 / 500", True),
    ("1 | 45,500\n1 | 46,500", "45,500 / 46,500", True),
    ("1 | NOT FOUND\n1 | 45,500", "45,500", True),
    ("1 | 45,500\n1 | NOT FOUND", "45,500", True),
    ("1 | NOT FOUND\n45,500", "45,500", True),
    ("1 | NOT FOUND | 45,500", "45,500", True),
    ("1 | 45,500\n1 | 45,500", "45,500", False),
    ("1 | $ | 45,500", "45,500", False),
    ("1 | NOT FOUND\nThe page is dark", "NOT FOUND", False),
])
def test_cells_and_repeated_items_never_pass_as_one_answer(reply, text, torn):
    assert parse_numbered(reply, LABELS)[0] == (text, torn)


@pytest.mark.parametrize("said, value", [("2 | 500", None), ("45\n500", None), ("NOT FOUND\n1 | 45,500", 45500)])
def test_a_torn_answer_goes_to_a_person_even_if_repeated(said, value):
    found, status, reader = run([said], fields=[("Total", "amount")])
    assert (status, found[0].value) == ([REVIEW], value)
    assert reader.closeups == 0
    assert run(["NOT FOUND\n1 | Budi"], fields=[("Name", "text")])[1] == [REVIEW]


@pytest.mark.parametrize("one, two, rows", [
    ("154 000", "154", ["TOTAL 154 000"]),
    ("1 250 000", "250", ["TOTAL 1 250 000"]),
    # 2 pieces at 500 look like 2 500, so 500 is not proven absent
    ("500", "600", ["2 500", "CASH 600"]),
])
def test_a_space_may_mark_thousands_in_a_row(one, two, rows):
    for a, b in ((one, two), (two, one)):
        assert run([a], [b], rows, fields=[("Total", "amount")])[1] == [REVIEW]


def test_an_amount_with_a_space_can_be_settled():
    found, status, _ = run(["154 000"], ["164 000"], ["TOTAL 154 000"], fields=[("Total", "amount")])
    assert status == [ACCEPT] and found[0].value == 154000


@pytest.mark.parametrize("row, status", [
    ("UNCLEAR", REVIEW), ("", REVIEW), ("TOTAL unclear", REVIEW), ("- - - - -", ACCEPT), ("Thank you", ACCEPT)])
def test_a_row_that_was_not_read_proves_nothing(row, status):
    found, got, _ = run(["45,500"], ["46,500"], [row, "CASH 46,500"], fields=[("Total", "amount")])
    assert got == [status]


def test_a_value_that_wraps_over_two_rows_is_not_absent():
    rows = ["Jalan Merdeka", "10 Bandung", "Budi Santoso"]
    assert run(["Jalan Merdeka 10 Bandung"], ["Budi Santoso"], rows, fields=[("Address", "text")])[1] == [REVIEW]


@pytest.mark.parametrize("one, two, status", [
    ("$1250", "$12.50", REVIEW), ("35", "3.5", REVIEW), ("12", "1/2", REVIEW), ("150", "-150", REVIEW),
    ("150", "\u2212 150", REVIEW), ("$.50", "$50", REVIEW), ("1,500", "1.500", REVIEW),
    ("1,500", "1500", ACCEPT), ("$ 12 . 50", "$12.50", ACCEPT), ("April 5, 1998", "April 5 1998", ACCEPT),
    ("R. Miller", "R Miller", ACCEPT), ("555-1234", "555 1234", ACCEPT),
    ("5%", "5", REVIEW), ("< 10", "10", REVIEW), ("> 10", "< 10", REVIEW), ("50+", "50", REVIEW), ("5 %", "5%", ACCEPT)])
def test_marks_that_change_a_number_are_a_difference(one, two, status):
    assert run([one], [two], ["COST " + one], fields=[("Cost", "text")])[1] == [status]


@pytest.mark.parametrize("value, row, status", [
    ("$12.50", "COST $12.50", ACCEPT), ("$12.50", "COST $1250", REVIEW), ("500", "COST 1,500", REVIEW),
    ("500", "No. 500", ACCEPT), ("150", "COST -150", REVIEW),
    ("100 %", "Purity 100 %", ACCEPT), ("100%", "Purity 100 %", ACCEPT), ("100", "Purity 100 %", REVIEW),
    ("< 100", "Coliform < 100", ACCEPT), ("<100", "Coliform<100", ACCEPT), ("100", "Coliform < 100", REVIEW),
    ("150 +", "Seats 150 +", ACCEPT), ("100", "COST 100 + 5", ACCEPT), ("100", "COST -> 100", ACCEPT)])
def test_a_close_up_with_other_marks_is_no_support(value, row, status):
    assert run([value], printed=[row], sharp=0, fields=[("Cost", "text")])[1] == [status]


@pytest.mark.parametrize("text, values", [
    ("TOTAL 154 000", [154000]), ("2 x 45,500 = 91,000", [2, 45500, 91000]), ("100 450,500", [100, 450500]),
    ("Rp.35.000 1975", [35000, 1975]), ("12.5 20,00,000", []), ("", [])])
def test_amounts_inside_a_text(text, values):
    assert amounts_in(text) == values


@pytest.mark.parametrize("text, value", [
    ("45,500", 45500), ("23.000", 23000), ("2,352,460", 2352460), ("Rp 58000.00", 58000), ("Rp. 35.000", 35000),
    ("Rp39.600", 39600), ("154 000", 154000), ("1.234,56", 1234.56), ("-4,500", 4500), (":9,000", 9000),
    ("5.000,-", 5000), ("0", 0), ("0.00", 0), ("10%", None), ("1,234.567", None), ("12.5", None), ("2 x 500", None),
    ("20,00,000", None), ("", None), (None, None),
])
def test_amounts(text, value):
    assert amount(text) == value


def test_a_reply_without_letters_or_digits_is_no_answer():
    assert no_answer("\u2610") and no_answer("____") and no_answer("NOT FOUND") and no_answer(None)
    assert not no_answer("X") and not no_answer("0")


def test_two_versions_of_a_text_always_go_to_a_person():
    # seen on a FUNSD training form, the page says 'Target date OK' and more
    found, status, reader = run(["Target date OK P&A 28 Mar 84"], ["Target Life OK"], ["Target Life OK"],
                                fields=[("Comments", "text")])
    assert status == [REVIEW] and reader.closeups == 0


def test_one_figure_does_not_answer_two_questions_on_a_receipt():
    fields = [(label, "amount") for label in public.CORD_FIELDS.values()]

    def status(*values):
        return run([v or "NOT FOUND" for v in values], fields=fields, check=public.receipt_sums)[1]

    # total, subtotal, tax, cash, change. Only the answer that may be a copy is doubted.
    assert status("28,000", "28,000", None, None, None) == [ACCEPT, REVIEW, ABSTAIN, ABSTAIN, ABSTAIN]
    assert status("28,000", "28,000", None, "30,000", "2,000") == [ACCEPT, REVIEW, ABSTAIN, ACCEPT, ACCEPT]
    assert status("23,000", None, "50,000", "50,000", "27,000") == [ACCEPT, ABSTAIN, REVIEW, ACCEPT, ACCEPT]
    # without a change line it may as well be a card payment
    assert status("28,000", None, None, "28,000", None) == [ACCEPT, ABSTAIN, ABSTAIN, REVIEW, ABSTAIN]
    assert status("28,000", None, "0", "28,000", "0") == [ACCEPT, ABSTAIN, ACCEPT, ACCEPT, ACCEPT]
    assert status("28,000", "28,000", "0", "28,000", "0") == [ACCEPT] * 5
