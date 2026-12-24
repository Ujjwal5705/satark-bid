import io
import json
import re
import zipfile

import pytest
from PIL import Image

from evals import metrics, public
from satark.client import CacheMiss, ModelError, Reply
from satark.engine import Finding, THRESHOLD


def png():
    buf = io.BytesIO()
    Image.new("RGB", (200, 260), "white").save(buf, "PNG")
    return buf.getvalue()


def entity(n, label, text, box, links=()):
    return {"id": n, "label": label, "text": text, "box": box, "linking": [list(x) for x in links]}


FORM = [
    entity(0, "question", "Name:", [10, 10, 60, 20], [(0, 1), (9, 0)]),
    entity(1, "answer", "R. Miller", [80, 10, 150, 20], [(0, 1)]),
    entity(2, "question", "Fax", [10, 40, 40, 50]),
    entity(3, "question", "Date", [10, 70, 40, 80]),
    entity(4, "other", "02/04/91", [80, 70, 150, 80]),
    entity(5, "question", "Item", [10, 100, 40, 110], [(5, 6), (5, 7)]),
    entity(6, "answer", "one", [80, 100, 100, 110], [(5, 6)]),
    entity(7, "answer", "two", [110, 100, 130, 110], [(5, 7)]),
    entity(8, "question", "No", [10, 130, 40, 140]),
    entity(9, "header", "Contact", [10, 0, 60, 8], [(9, 0)]),
    entity(10, "question", "Phone", [10, 160, 40, 170]),
    entity(11, "question", "PHONE:", [10, 190, 40, 200]),
    entity(12, "question", "\u2610 Urgent", [10, 220, 60, 230]),
    entity(13, "question", "Approved by", [10, 250, 60, 260]),
    entity(14, "question", "Asst", [10, 280, 40, 290]),
    entity(15, "question", "Manager", [43, 280, 90, 290]),
    entity(16, "question", "Notes", [10, 310, 40, 320]),
    entity(17, "answer", "see letter", [10, 325, 90, 335]),
]


def test_receipt_annotations():
    parse = {"total": {"total_price": "Rp 58000.00", "cashprice": ["1", "2"], "changeprice": "-4,500"},
             "sub_total": [{"tax_price": "5"}]}
    gold = public.cord_gold(parse)
    assert [g and g["value"] for g in gold] == [58000, None, None, None, 4500]


def sums(*values):
    found = [Finding(str(n), value=v, evidence=["read"]) for n, v in enumerate(values)]
    public.receipt_sums(found)
    return ["arithmetic" in f.evidence for f in found], [bool(f.problems) for f in found]


def test_receipt_arithmetic():
    no = [False] * 5
    assert sums(45, 41, 4, 50, 5) == ([True] * 5, no)
    # tax is often inside the prices, so this is no contradiction. The subtotal may still be a copy of the total.
    assert sums(45, 41, 5, None, None) == (no, no)
    assert sums(45, 45, 4, None, None) == (no, [False, True, False, False, False])
    assert sums(45, None, None, 50, 6) == (no, [True, False, False, True, True])


def test_only_clear_questions_of_a_form_are_used():
    answerable, blank = public.form_questions(FORM)
    assert [(e["text"], a) for e, a in answerable] == [("Name:", "R. Miller")]
    assert [e["text"] for e in blank] == ["Fax", "Manager"]


def test_the_choice_is_limited_and_repeatable():
    form = [entity(n, "question", f"Field {n:02}", [10, 30 * n, 60, 30 * n + 10], [(n, 100 + n)] if n < 9 else [])
            for n in range(18)]
    form += [entity(100 + n, "answer", f"v{n}", [90, 30 * n, 120, 30 * n + 10], [(n, 100 + n)]) for n in range(9)]
    picked = public.choose(form, "a")
    kinds = [g["kind"] for _, g in picked]
    assert kinds.count("answer") == public.MOST_ANSWERS and kinds.count("missing") == public.MOST_BLANKS
    assert picked == public.choose(form, "a") != public.choose(form, "b")


@pytest.mark.parametrize("truth, said, ok", [
    ("R . Miller", "R. MILLER", True), ("$ 1 , 500", "$1,500", True), ("12 / 3 / 98", "12-3-98", True),
    ("Philadelphia", "Philadelphla", True), ("Smith", "Smyth", False), ("Lot 12B", "Lot 12A", False),
    ("1500", "1600", False), ("Philadelphia", "Philadelphia 2", False), ("X", None, False),
])
def test_matching_forms(truth, said, ok):
    assert public.right({"kind": "answer", "value": truth}, said) is ok


def test_matching_amounts_and_blanks():
    assert public.right({"kind": "answer", "value": 0}, 0)
    assert not public.right({"kind": "answer", "value": 45500}, "45,500 or so")
    assert not public.right({"kind": "missing", "value": None}, "anything")


class FakeClient:
    """Reads values from a dict and fails where the test says so."""
    model, calls, replayed = "fake", 0, 0

    def __init__(self, first, second=None, error=None):
        self.answers, self.error = [first, first if second is None else second], error

    def ask(self, prompt, images=(), max_tokens=512):
        if self.error:
            raise self.error
        items = re.findall(r"^(\d+)\. (.*)$", prompt, re.M)
        known = self.answers["once more" in prompt]
        return Reply("\n".join(f"{n} | {known.get(label, 'NOT FOUND')}" for n, label in items), 0, True)


def sample(name="p1", check=None):
    gold = [{"kind": "answer", "value": "Miller", "name": "answer"}, {"kind": "missing", "value": None, "name": "blank"},
            {"kind": "missing", "value": None, "name": "blank"}, None]
    return {"id": name, "fields": [("Name", "text"), ("Fax", "text"), ("Zip", "text"), ("City", "text")],
            "gold": gold, "check": check, "image": png}


def test_a_run_counts_silent_errors_for_both_systems(capsys, monkeypatch):
    # sharp enough, so that no close-up is needed on the white page
    monkeypatch.setattr("satark.general.BLUR_LIMIT", -1)
    first = {"Name": "Miller", "Fax": "555", "Zip": "19104", "City": "Rome"}
    client = FakeClient(first, {"Name": "MILLER", "Fax": "555", "City": "Rome"})
    empty = {**sample("p2"), "gold": [None] * 4}
    r = public.report(public.run([sample(), empty], client), client, "funsd", "dev")
    assert (r["pages_run"], r["pages_expected"], r["pages_not_gradable"]) == (1, 1, 1)
    assert r["plain"]["accepted"] == 3 and r["plain"]["silent_errors"] == 2
    assert r["satark"]["accepted"] == 2 and r["satark"]["silent_errors"] == 1
    assert r["satark"]["sent_to_person"] == round(1 / 3, 4)
    assert [x["field"] for x in r["silent_errors"]] == ["Fax"]
    assert r["accepted_without_annotation"] == 1 and r["threshold"] == THRESHOLD
    assert r["by_field"]["satark"]["blank"]["silent_errors"] == 1
    assert r["satark_pages"]["with_silent_error"] == 1
    json.dumps(r)
    public.show(r)
    assert "p1 Fax: said 555" in capsys.readouterr().out


def test_an_abstention_on_a_blank_is_counted():
    client = FakeClient({"Name": "Miller"})
    r = public.report(public.run([sample()], client), client, "funsd", "dev")
    assert r["satark"]["abstained_when_missing"] == r["plain"]["abstained_when_missing"] == 1


def receipt(first, second=None):
    asked = {"Total": 45500, "Cash": 50000, "Change": 4500}
    page = {"id": "r1", "fields": [(label, "amount") for label in asked], "check": None, "image": png,
            "gold": [{"kind": "answer", "value": v, "name": "total"} for v in asked.values()]}
    client = FakeClient(first, second)
    return public.report(public.run([page], client), client, "cord", "dev")


def test_plain_patram_is_not_blamed_for_our_parser(capsys):
    r = receipt({"Total": "The total is 45,500", "Cash": "50, 000", "Change": "4500 rupiah (4,500)"})
    assert (r["plain"]["accepted"], r["plain"]["silent_errors"], r["plain_unparsed_replies"]) == (3, 0, 0)
    assert r["satark"]["accepted"] == 0
    # a wrong amount stays wrong, and a reply with two amounts is counted
    r = receipt({"Total": "The total is 46,500", "Cash": "50,000 or 45,500", "Change": "Change 4,500"})
    assert (r["plain"]["silent_errors"], r["plain_unparsed_replies"]) == (2, 1)
    public.show(r)
    assert "not one clear amount, counted as errors: 1" in capsys.readouterr().out


def test_glued_cells_are_not_accepted(monkeypatch):
    monkeypatch.setattr("satark.general.BLUR_LIMIT", -1)
    r = receipt({"Total": "45 | 500", "Cash": "50,000", "Change": "4,500"})
    row = r["rows"][0]
    assert (row["status"], row["value"], r["satark"]["silent_errors"]) == ("REVIEW", None, 0)


def test_a_value_next_to_not_found_is_no_abstention(monkeypatch):
    monkeypatch.setattr("satark.general.BLUR_LIMIT", -1)
    client = FakeClient({"Name": "Miller", "Fax": "NOT FOUND\n2 | 555"}, {"Name": "Miller", "Fax": "NOT FOUND\n3 | 555"})
    r = public.report(public.run([sample()], client), client, "funsd", "dev")
    assert [x["status"] for x in r["rows"][:3]] == ["ACCEPT", "REVIEW", "ABSTAIN"]
    assert r["plain"]["silent_errors"] == 1 and r["plain"]["abstained_when_missing"] == 0.5


def test_a_moved_decimal_point_is_shown_in_the_report(capsys, monkeypatch):
    monkeypatch.setattr("satark.general.BLUR_LIMIT", -1)
    page = sample()
    page["gold"] = [{"kind": "answer", "value": "$ 12 . 50", "name": "answer"}, None, None, None]
    for said, differs in (("$1250", 1), ("$12.50", 0)):
        client = FakeClient({"Name": said})
        r = public.report(public.run([page], client), client, "funsd", "dev")
        assert r["satark"]["accepted"] == 1 and r["satark"]["silent_errors"] == 0
        assert len(r["marks_differ"]["plain"]) == len(r["marks_differ"]["satark"]) == differs
        json.dumps(r)
        public.show(r)
        assert ("p1 Name: said $1250, truth $ 12 . 50" in capsys.readouterr().out) == bool(differs)


def test_failed_pages_are_listed_and_the_run_stops():
    samples = [sample(f"p{n}") for n in range(5)]
    got = public.run(samples, FakeClient({}, error=ModelError("no reply")))
    assert [x["id"] for x in got["lost"]] == ["p0", "p1", "p2"] and got["expected"] == 5
    with pytest.raises(CacheMiss):
        public.run(samples, FakeClient({}, error=CacheMiss("never recorded")))


def test_forms_are_read_from_the_zip(tmp_path):
    path = tmp_path / "dataset.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("dataset/training_data/annotations/f1.json", json.dumps({"form": FORM}))
        z.writestr("dataset/training_data/images/f1.png", png())
        z.writestr("dataset/testing_data/annotations/f2.json", json.dumps({"form": FORM}))
        z.writestr("__MACOSX/dataset/training_data/annotations/._f1.json", "junk")
    got = public.read_funsd(path, "dev")
    assert [s["id"] for s in got] == ["funsd_dev_f1"]
    assert got[0]["fields"] == [("Name:", "text"), ("Fax", "text"), ("Manager", "text")]
    assert got[0]["image"]() == png()


def test_receipts_are_read_from_parquet(tmp_path):
    pa = pytest.importorskip("pyarrow")
    import pyarrow.parquet as pq

    truth = [json.dumps({"gt_parse": {"total": {"total_price": t}}}) for t in ("45.500", "9,000")]
    path = tmp_path / "x.parquet"
    pq.write_table(pa.table({"image": [{"bytes": png(), "path": None}] * 2, "ground_truth": truth}), path)
    got = public.read_cord(path, "dev")
    assert [s["gold"][0]["value"] for s in got] == [45500, 9000]
    assert got[1]["image"]() == png() and got[1]["gold"][1]["kind"] == "missing" and got[1]["gold"][2:] == [None] * 3


@pytest.mark.parametrize("name, place", [("cord", "naver-clova-ix/cord-v2"), ("funsd", "guillaumejaume.github.io/FUNSD")])
def test_a_missing_file_says_where_to_get_it(name, place, tmp_path, monkeypatch):
    monkeypatch.setattr(public, "CORD_FILES", {"test": tmp_path / "no.parquet"})
    monkeypatch.setattr(public, "FUNSD_FILE", tmp_path / "no.zip")
    with pytest.raises(SystemExit, match=place):
        public.read_set(name, "test")


@pytest.mark.parametrize("limit, name", [(1, "public_funsd_dev_partial.json"), (2, "public_funsd_dev.json")])
def test_a_partial_run_gets_its_own_file(limit, name, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(public, "read_set", lambda *a: [sample("a"), sample("b")])
    monkeypatch.setattr(public, "load_env", lambda: None)
    monkeypatch.setattr(public, "PatramClient", lambda offline: FakeClient({"Name": "Miller"}))
    public.main(["--set", "funsd", "--split", "dev", "--limit", str(limit)])
    assert [p.name for p in (tmp_path / "out/results").iterdir()] == [name]
    assert metrics.summarise(public.scored(json.loads((tmp_path / "out/results" / name).read_text())["rows"]))["answers"] == 3 * limit


def test_a_card_payment_proves_nothing_about_cash():
    def evidence(cash, change):
        found = [Finding(n, value=v) for n, v in zip("total sub tax cash change".split(), (45500, None, None, cash, change))]
        public.receipt_sums(found)
        return ["arithmetic" in f.evidence for f in found]
    assert evidence(50000, 4500) == [True, False, False, True, True]
    assert evidence(45500, 0) == [True, False, False, False, True]


def test_a_receipt_without_a_subtotal_counts_as_blank():
    gold = public.cord_gold({"total": {"total_price": "9,000"}, "sub_total": {"tax_price": "900"}})
    assert gold[1]["kind"] == "missing" and gold[2]["value"] == 900
    unclear = public.cord_gold({"total": {"total_price": "9,000"}, "sub_total": {"subtotal_price": ["1", "2"]}})
    assert unclear[1] is None


def test_plain_patram_may_name_the_tax_rate():
    assert public.plain_value("PB1 10% 4,136", "amount") == 4136
    assert public.plain_value("4,136 or 45,500", "amount") == "4,136 or 45,500"


def test_a_slip_in_the_letters_is_shown():
    gold = {"kind": "answer", "value": "Marlborough", "name": "answer"}
    assert public.right(gold, "Marlborovgh") and public.letters_differ(gold, "Marlborovgh")
    assert not public.letters_differ(gold, "MARLBOROUGH")
